# System Design: Proximity Service (Yelp / Nearby Places)

## 1. Requirements & Scope
- **Functional**: search businesses within a given `(lat, lon, radius_m)` (from *500 m* to *20 km*) with optional category/open-now filters, sorted by distance or rating; view business details; allow business owners to create, update, or delete listings.
- **Non-functional**: search P99 < 150 ms; 99.95% search availability; newly added or edited businesses appear in search within *5 minutes* (eventual consistency is acceptable for discovery).
- **Out of scope**: moving entities like rideshare drivers (covered in Uber), turn-by-turn routing, user reviews ingestion pipeline.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Search QPS | *100M DAU × 5 searches/day* = 500M/day ÷ 86,400 | ~5,800/s avg, ~17,400/s peak (*3×*) |
| Business write QPS | *100,000 updates/day* ÷ 86,400 | ~1.2 writes/s (read:write ≈ *5,000:1*) |
| Business DB size | *200M businesses × 2 KB/record* | 400 GB |
| Geospatial index size | 200M × *(8 B id + 16 B coords)* | 4.8 GB raw (~15–20 GB with index overhead) |
| Cell cache RAM | *10M hot Geohash cells × 1 KB* | ~10 GB RAM |

**Reading the numbers**: this workload is overwhelmingly read-heavy (*5,000:1*) with tiny geospatial index size (~20 GB). Every regional read replica or search node can keep the **entire global geospatial index in RAM**, eliminating cross-shard fan-out completely.

---

## 3. API Contracts & Data Schema
- `GET /v1/search/nearby?lat=37.77&lon=-122.41&radius_m=2000&category=coffee&limit=20` → `{businesses[{id, name, distance_m, rating}]}`
- `GET /v1/businesses/{id}` → `{id, name, address, lat, lon, hours, category, rating}`
- `POST /v1/businesses` / `PUT /v1/businesses/{id}` / `DELETE /v1/businesses/{id}`

```sql
-- Primary relational store (PostgreSQL + PostGIS) with regional read replicas
businesses(business_id BIGINT PK, owner_id BIGINT, name TEXT, category TEXT,
           lat DOUBLE PRECISION, lon DOUBLE PRECISION, location GEOGRAPHY(POINT, 4326),
           hours JSONB, rating SMALLINT, version INT, deleted BOOL, updated_at TIMESTAMPTZ)

-- Precomputed Geohash lookup table (or PostGIS GiST R-tree index on `location`)
geohash_index(geohash VARCHAR(7), business_id BIGINT, PRIMARY KEY (geohash, business_id))
-- Redis cache:
--   geo:{geohash_p3..p6} -> set/list of (business_id, lat, lon, category)
--   biz:{business_id}   -> serialized business summary JSON (TTL 1h, invalidated on update)
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    U[User App] --> LB[Geo-DNS + Load Balancer]
    LB --> LBS[Location Search Service]
    LB --> BizSvc[Business Management Service]
    LBS --> GeoCache[(Redis: Geohash Cell Cache)]
    LBS --> BizCache[(Redis: Business Details Cache)]
    LBS --> ReadRep[(Regional Read Replicas: Geo Index / PostGIS)]
    BizSvc --> PrimaryDB[(Primary Business DB + Outbox)]
    PrimaryDB -->|Async Replication| ReadRep
    PrimaryDB --> Relay[Outbox Relay] --> Q[Kafka: business.changed]
    Q --> CacheInv[Cache Invalidator / Index Updater]
    CacheInv --> GeoCache
    CacheInv --> BizCache
```

### Key flow
```mermaid
sequenceDiagram
    participant U as User App
    participant LBS as Location Search Service
    participant GeoCache as Redis Cell Cache
    participant BizCache as Redis Biz Cache
    participant ReadRep as PostGIS Read Replica

    U->>LBS: GET /v1/search/nearby(lat, lon, radius)
    Note over LBS: Pick Geohash precision for radius & latitude; compute center + 8 neighbor cells
    LBS->>GeoCache: MGET geo:{cell_1..cell_9}
    alt Cache hit
        GeoCache-->>LBS: Candidate (business_id, lat, lon, category) lists
        Note over LBS: Exact Haversine filter (<= radius), sort by distance (zoom out 1 prefix if < limit)
        LBS->>BizCache: MGET biz:{top_ids}
        BizCache-->>LBS: Business summaries
        LBS-->>U: 200 OK (sorted nearby businesses)
    else Redis miss or cluster failure
        GeoCache--xLBS: Miss / timeout
        LBS->>ReadRep: SELECT ... WHERE ST_DWithin(geom, point, radius)
        ReadRep-->>LBS: Exact nearby businesses
        LBS-->>U: 200 OK (fallback, ~40-60 ms P99)
    end
```

**Say while drawing:** "Because two businesses ten meters apart can sit on opposite sides of a Geohash border, I always fetch the user's cell plus all eight neighbors, then apply an exact Haversine filter in memory. If Redis is cold or down, the stateless search tier falls back directly to regional PostGIS read replicas."

---

## 5. SDE-III Deep Dives & Bottlenecks
### Choosing a spatial index (Geohash vs. Quadtree vs. H3 vs. PostGIS R-tree)
| Approach | Strengths | Weaknesses | Best fit |
| :--- | :--- | :--- | :--- |
| **Geohash** (Base32 prefix) | Simple string prefix stored in Redis or standard B-tree; great cache key | Boundary edge splits + latitude distortion near poles | Cacheable cell-keyed lookup |
| **Uber H3** (hexagons) | Uniform neighbor distance (6 equidistant neighbors, no corner distortion) | Slightly more library complexity | Equal-distance radius grids |
| **Quadtree** | Adapts cell depth automatically to dense cities vs. sparse deserts | In-memory tree rebuilds on writes; harder to distribute in SQL | Static read-only in-memory index |
| **PostGIS GiST (R-tree)** | Native exact `ST_DWithin` spherical queries + SQL filters in one DB | Harder to cache as discrete cell keys | Simplest DB-native solution |

For a *5,000:1* read-heavy service, **Geohash (or H3) cached in Redis backed by PostGIS read replicas** gives sub-10 ms cache hits for hot city cells while handling arbitrary filters cleanly on fallback.

### Selecting Geohash precision & solving boundary edge cases
A cell plus its neighbours is only guaranteed to cover the circle if the cell's **shorter side is at least the radius**. Approximate sizes at the equator:

| Precision | Cell size | Covers radius up to |
| :--- | :--- | :--- |
| 6 | 1.22 km × 0.61 km | 0.6 km |
| 5 | 4.89 km × 4.89 km | 4.8 km |
| 4 | 39.1 km × 19.5 km | 19 km |
| 3 | 156 km × 156 km | 150 km (use for *20 km*, or two rings at precision 4) |

East-west size shrinks away from the equator (about half at 60° latitude), so compute the size at the query's latitude and go coarser if needed.

**Critical boundary rule**: two places *10 meters* apart across a cell border can have completely different Geohash prefixes (e.g., `9q8yy` vs `9q8zn`). Always fetch the user's cell **plus all 8 adjacent neighbors** (9 cells total), compute the exact **Haversine** spherical distance for each candidate, filter `distance_m <= radius_m`, and sort!

### Handling urban density skew & sparse regions
- **Sparse areas** (e.g., rural highway): if the initial precision returns fewer than `limit` results, automatically widen by stripping 1 character from the Geohash prefix (zooming out one level) up to max *20 km*.
- **Dense downtown cores** (e.g., Manhattan): a single precision-5 cell may hold 20,000 businesses. Store precision-6 or precision-7 sub-cells (or adaptive Quadtree leaves capped at *500 businesses/leaf*) and cap/pre-rank cached entries by popularity/category so a single Redis key never exceeds a few hundred KB.

### Read scaling, caching, and safe updates
Because the entire geospatial index is only ~20 GB and updates are ~1.2/s:
- Deploy **stateless `Location Search Service`** + **Redis clusters + DB read replicas** in multiple geographic regions close to users.
- Business writes go to the single primary DB (with `Outbox`). Async Kafka consumers invalidate `biz:{id}` and update the affected Geohash cells (both the **old** Geohash and **new** Geohash if a business changed address, guarded by `version` so out-of-order events cannot restore stale coordinates).

### Failure modes
| Failure | Response |
| :--- | :--- |
| Redis Geohash cache cluster fails | `Location Search Service` falls back to regional PostGIS read replicas (`ST_DWithin`) with slightly higher P99 (*~40–60 ms*) |
| Primary DB region goes down | Regional read replicas and caches keep serving 100% of search traffic; business edits queue or fail temporarily until primary failover completes |
| Business moves address and cache update is dropped | Outbox relay guarantees at-least-once delivery; `version` check prevents stale overwrite; short TTL (*1 h*) bounds worst-case drift |
| Hot tourist area causes Redis hot-key contention | Replicate popular cell keys across local in-process LRU caches (*30 s TTL*) inside `Location Search Service` |

---

## 6. Interview Checklist
- [ ] Read:write ratio (*5,000:1*) and ~20 GB global geospatial index arithmetic shown
- [ ] Geohash vs. H3 vs. Quadtree vs. PostGIS R-tree trade-offs compared
- [ ] Precision-to-radius mapping and 9-cell (center + 8 neighbors) + exact Haversine filter explained
- [ ] Dense-city skew and sparse-area zoom-out handled
- [ ] Regional read replicas + cell caching + versioned outbox invalidation on address edits
