# System Design: Real-Time Gaming Leaderboard

## The idea
- **Hard part**: returning any player's exact rank among 50M players in under 50 ms without double-counting retried match scores or losing data if RAM fails.
- **Picture it**: a golf tournament board with movable name tiles kept in rank order. After a round, a clerk moves only that tile to its new total instead of re-sorting 50M names, while the official scorecard stays in the club ledger.
- **Key idea**: *PostgreSQL as source of truth* plus a *Redis Sorted Set (`ZSET`)* serving index. Scores commit once via a unique `(season_id, match_id, user_id)` key and outbox, then write absolute 53-bit tie-broken totals with `ZADD ... GT`.
- **Why the simple way fails**: counting higher SQL scores across 50M rows at 5,800 peak reads/s scans up to 290 billion rows/s, blowing the 50 ms budget. Using `ZINCRBY` on Kafka replay double-adds points.
- **Remember**: "Commit scores once in SQL, serve `O(log N)` ranks from a ~4 GB Redis ZSET, and write absolute scores via `ZADD`."

---

## 1. Requirements & Scope
- **Functional**: update a player's score when a match ends; fetch top-*100* players (with avatar/display name); fetch a player's exact global rank and *±4* surrounding neighbors; support monthly/seasonal resets and friends-only leaderboards.
- **Non-functional**: rank/top-K read P99 < 50 ms; score update reflected within *1 second*; zero duplicate points on retried match results; fast rebuild if cache fails.
- **Out of scope**: anti-cheat telemetry, matchmaking, ELO/Glicko rating math internals.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Score writes | *10M DAU × 5 matches/day* = 50M/day ÷ 86,400 | ~580/s avg, ~2,900/s peak (*5×* tournament) |
| Leaderboard reads | *10M DAU × 10 views/day* = 100M/day ÷ 86,400 | ~1,160/s avg, ~5,800/s peak (*5×*) |
| Active Redis ZSET RAM | *50M seasonal players × ~80 B* (member + double + skiplist overhead) | ~4 GB RAM |
| Match event log | 50M/day × *250 B/event* | 12.5 GB/day (~4.6 TB/year) |

**Reading the numbers**: 50M seasonal entries occupy only ~4 GB of RAM and peak traffic is ~2,900 writes/s + ~5,800 reads/s. A **single Redis Sorted Set primary with read replicas** comfortably handles this entire workload—do not over-shard prematurely, and know how to shard if scale grows 10×.

---

## 3. API Contracts & Data Schema
- `POST /v1/seasons/{season_id}/scores` `{user_id, delta_points, match_id}` + `Idempotency-Key` → `200 {new_score}` (rank is read separately, since Redis is updated asynchronously)
- `GET /v1/seasons/{season_id}/leaderboard/top?limit=100` → `{entries[{rank, user_id, display_name, score}]}`
- `GET /v1/seasons/{season_id}/leaderboard/around/{user_id}?radius=4` → `{entries[]}`

```sql
-- Authoritative durable store (PostgreSQL) — source of truth for rebuilds & idempotency
score_events(season_id TEXT, match_id UUID, user_id BIGINT, delta_points INT,
             created_at TIMESTAMPTZ, PRIMARY KEY (season_id, match_id, user_id))
player_scores(season_id TEXT, user_id BIGINT, total_score BIGINT, last_scored_at TIMESTAMPTZ,
              PRIMARY KEY (season_id, user_id))
outbox(event_id BIGINT PK, payload JSONB, published_at TIMESTAMPTZ)
user_profiles(user_id BIGINT PK, display_name TEXT, avatar_url TEXT)
```
In Redis:
- `lb:{season_id}`: Sorted Set (`ZSET`), member = `user_id`, score = packed IEEE-754 double (see tie-breaking below).
- `profile:{user_id}`: Hash / JSON cache for hydrating display names and avatars.

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Game[Game Match Server] -->|signed result| ScoreAPI[Score Service]
    ScoreAPI --> DB[(Scores + Outbox DB)]
    DB --> Relay[Outbox Relay] --> Q[Kafka: score.updated]
    Q --> Updater[Leaderboard Updater]
    Updater --> RedisP[(Redis Primary: ZSET)]
    RedisP -->|Replication| RedisR[(Redis Read Replicas)]
    Player[Player Client] --> ReadAPI[Leaderboard Read API]
    ReadAPI --> RedisR
    ReadAPI --> ProfCache[(Profile Cache / DB)]
    ReadAPI --> TopCache[(In-Process Top-100 Cache: 2s TTL)]
```

### Key flow
```mermaid
sequenceDiagram
    participant Game as Game Server
    participant Score as Score Service
    participant DB as Scores + Outbox DB
    participant Upd as Leaderboard Updater
    participant Redis as Redis Primary ZSET

    Game->>Score: POST /v1/seasons/{season_id}/scores (match_id, user_id, delta_points)
    Score->>DB: Tx: INSERT score_events ON CONFLICT DO NOTHING
    alt New match event (1 row inserted)
        Note over DB: Increment player_scores.total_score + append outbox in same tx
        DB-->>Score: Committed (new_total_score)
        Score-->>Game: 200 (new_score)
        DB-->>Upd: Outbox relay -> Kafka score.updated
        Note over Upd: Pack score and time into 53 bits: (total_score << 26) | (MAX_SEASON_SECS - elapsed_secs)
        Upd->>Redis: ZADD lb:{season} GT composite user_id
        Redis-->>Upd: Updated (out-of-order / replay safely ignored)
    else Retry after no answer (0 rows inserted)
        DB-->>Score: Conflict ignored (no double-add)
        Score-->>Game: 200 (current score)
    end
```

**Say while drawing:** PostgreSQL is the durable source of truth: the unique `(season_id, match_id, user_id)` constraint deduplicates game server retries, and the outbox makes sure every committed score eventually reaches Redis. The updater writes an absolute packed score with `ZADD ... GT` instead of `ZINCRBY` so Kafka replays or out-of-order messages can never double-add or regress a player's points.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Redis Sorted Sets (`O(log N)`) and exact 53-bit tie-breaking
Redis implements Sorted Sets using a **hash table** (`member -> score`, `O(1)` lookup) paired with a **skip list** (`(score, member)` ordered, `O(log N)` insert, delete, and rank via span counts):
- `ZADD lb:{season} <score> <user_id>`: `O(log N)` idempotent absolute-score update (always write the authoritative `total_score`, NEVER `ZINCRBY` on Kafka replay, so replayed events cannot double-add!).
- `ZREVRANGE lb:{season} 0 99 WITHSCORES`: `O(log N + 100)` top-100 fetch.
- `ZREVRANK lb:{season} <user_id>`: `O(log N)` exact 0-based global rank, followed by `ZREVRANGE lb:{season} max(0, rank-4) rank+4` for neighbors (clamp the start: a negative index counts from the end). From Redis 6.2 the preferred form is `ZRANGE ... REV`. Returned scores are packed, so unpack them with `>> 26`.

**Tie-breaking without float corruption**: Redis ZSET scores are IEEE-754 64-bit doubles, which represent integers **exactly only up to `2^53 − 1` (`9,007,199,254,740,991`)**. To rank whoever reached a score *earlier* higher, pack `score` and inverted seconds-since-season-start into <= 53 bits:
- *Example*: `27 bits` for score (up to 134M points) + `26 bits` for `(MAX_SEASON_SECS − elapsed_secs)` (covers >2 years at 1-second resolution) = `53 bits` exact: `composite = (total_score << 26) | (MAX_SEASON_SECS - elapsed_secs)`.

### Idempotent score ingestion & authoritative durability
Redis is an in-memory serving index, not the durable ledger of match points.
- `Score Service` runs a single ACID transaction on PostgreSQL: `INSERT INTO score_events ... ON CONFLICT (season_id, match_id, user_id) DO NOTHING`. Only if 1 row was inserted does it increment `player_scores.total_score` and append `{season_id, user_id, new_total_score, last_scored_at}` to `outbox`.
- `Leaderboard Updater` issues `ZADD` (not `ZINCRBY`) using `GT` (only update if greater, when scores are monotonic) or version-checked absolute `total_score`, making Kafka redelivery 100% idempotent.

### Scaling beyond one Redis shard (500M+ players)
If player count exceeds a single Redis node's memory or write throughput (>100k/s):
- **Hash-sharded scatter-gather**: shard users across `K` Redis nodes by `hash(user_id) % K`. Top-100 fetches top-100 from each shard and k-way merges (`O(K)`). Exact rank requires asking all `K` shards `ZCOUNT (my_score, +inf)` and summing — acceptable for small `K` (e.g., *8–16 shards*).
- **Range-partitioned buckets (fixed score ranges)**: split by score ranges (e.g., `0–999`, `1000–1999`, ...), keeping a small summary count of players per bucket. Exact rank is `sum(counts of higher buckets) + ZREVRANK(own_bucket)`. Needs dynamic rebalancing if players cluster in one score range.

### Friends leaderboard & hot top-100 caching
- **Top-100 cache**: Assume most reads request the same top-100 page. Cache the hydrated top-100 response in memory inside `Leaderboard Read API` for *1–2 seconds* to shield Redis replicas completely during tournament spikes.
- **Friends leaderboard**: a player typically has *< 500 friends*. Fetch friend IDs from the Social Graph service, pipeline `ZMSCORE lb:{season} f1 f2 ...` on Redis, and sort those ≤500 entries in app memory in `< 2 ms`.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Redis primary crashes | Promote replica via Sentinel/Cluster; replay Kafka `score.updated` from last checkpointed offset to fill async replication gap |
| Entire Redis cluster wiped | Rebuild `lb:{season}` in parallel from `player_scores` table (`50M rows` streamed via pipelined `ZADD` batches of 1,000 takes ~2–3 minutes); serve stale cached top-100 during rebuild |
| Game server retries same match result | `PRIMARY KEY (season_id, match_id, user_id)` ignores duplicate insert; player's score is incremented strictly once |
| Out-of-order Kafka event arrives late | Updater compares `new_total_score` (using `ZADD ... GT` for monotonic seasonal points, or Lua version check for non-monotonic ELO) so stale scores cannot regress newer scores |

---

## 6. Interview Checklist
- [ ] Write/read QPS and ~4 GB Redis ZSET memory arithmetic shown (no unnecessary premature sharding)
- [ ] Redis ZSET complexity (`ZADD`, `ZREVRANK`, `ZREVRANGE`) and exact 53-bit IEEE-754 tie-breaking explained
- [ ] Idempotent `score_events` + transactional outbox + absolute `ZADD` (not `ZINCRBY`) prevents double-counting
- [ ] Hash-sharded vs. score-range-partitioned scaling trade-offs contrasted for 500M+ players
- [ ] Durable DB rebuild plan and short-TTL top-100 caching for read bursts
