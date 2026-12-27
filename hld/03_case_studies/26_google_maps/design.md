# System Design: Maps and Navigation (Google Maps)

## The idea
- **Hard part**: finding a route between 200M junctions in under 500 ms, while traffic changes every minute.
- **Picture it**: a parcel company with big stations at the borders of its regions. You look at small streets only near the start and the end. Between stations, the times are already known. If one bridge is blocked, only that region needs new times.
- **Key idea**: divide the map into *regions* once, which is slow. The travel times between their borders can then be updated quickly and often (*customizable route planning*). The road map needs about 23 GB and stays in memory. The map itself is sent in small *vector tiles* from a *CDN*.
- **Why the simple way fails**: start at one point and search in all directions (Dijkstra). On a long trip this can visit a large part of the 200M junctions, and there are 11,600 routes per second at the peak. Without a CDN, all 58,000 tile requests per second reach us instead of about 2,900.
- **Remember**: "Prepare the regions once, update the times often, and let the CDN serve the tiles."

---

## 1. Requirements & Scope
- **Functional**: show a map that can be moved and zoomed; find routes between two points by car, with alternatives; predict the arrival time (ETA); guide the driver and reroute when needed; use live traffic; work on a downloaded area without a connection.
- **Non-functional**: route P99 *< 500 ms*; map tiles P99 *< 200 ms*; traffic no older than *2 minutes*; 99.99% availability for tiles and routes; a driver's location history stays private.
- **Out of scope**: finding nearby places (see [proximity service](../17_proximity_service/design.md)), public transport, satellite images, street photos.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Tile requests | *100M users/day × 50 tiles* = 5B/day ÷ 86,400 | ~58,000/s avg |
| Tile requests reaching us | 58,000/s × *5% not in the CDN* | ~2,900/s avg |
| Route requests | *200M/day* ÷ 86,400 | ~2,300/s avg, ~11,600/s peak (*5×*) |
| Location batches | *10M drivers at peak*, one batch each *15 s* | ~667,000 batches/s |
| Location data at peak | 667,000 × *15 points × 20 B* = 300 B per batch | ~200 MB/s |
| Road graph | *200M junctions × 16 B* + *500M directed roads × 40 B* = 3.2 + 20 GB | ~23 GB |
| Tiles at zoom 14 | 4^14 = 268M tiles × *30% not empty* × *20 KB* | ~1.6 TB |

**Reading the numbers**: the graph fits in the memory of one server, so routing is a **computing** problem, not a storage problem. The heaviest input is location batches, and losing a few is harmless. Tiles are a CDN problem.

---

## 3. API Contracts & Data Schema
- `GET /v1/tiles/{map_version}/{z}/{x}/{y}` → vector tile (cached for a long time, because the version is in the URL)
- `POST /v1/routes` `{origin, destination, depart_at, avoid[]}` → `200 {routes: [{route_id, polyline, distance_m, eta_s, steps[]}], graph_version, traffic_version}`, or `404` when no road connects them
- `POST /v1/locations` `{session_id, batch_no, points: [{lat, lon, time, speed, accuracy_m}]}` → `202`
- `GET /v1/areas/{area_id}/package?map_version=…` → offline tiles and road graph

```sql
-- Source of truth for map edits. Servers load a built, read-only copy of the graph.
road_segments (
    segment_id     BIGINT PRIMARY KEY,      -- one direction of one road piece
    from_node      BIGINT NOT NULL,
    to_node        BIGINT NOT NULL,
    length_m       INT NOT NULL CHECK (length_m > 0),
    road_class     SMALLINT NOT NULL,       -- motorway ... local street
    free_flow_kmh  SMALLINT NOT NULL CHECK (free_flow_kmh > 0),
    geometry       GEOGRAPHY(LINESTRING, 4326) NOT NULL
);

turn_rules (                                -- "no left turn" is about two segments, not one
    from_segment   BIGINT NOT NULL,
    to_segment     BIGINT NOT NULL,
    allowed        BOOLEAN NOT NULL,
    PRIMARY KEY (from_segment, to_segment)
);

usual_speeds (                              -- learned from past weeks
    segment_id     BIGINT NOT NULL,
    week_slot      SMALLINT NOT NULL,       -- 15-minute slot, 0..671 (7 x 24 x 4)
    speed_kmh      REAL NOT NULL,
    PRIMARY KEY (segment_id, week_slot)
);
-- Live speeds: memory of the routing servers, filled from Kafka:
--   segment_id -> (speed_kmh, confidence, measured_at)
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    App[Phone app] -->|tiles| CDN[CDN] --> Tiles[(Object storage: tiles per map version)]
    App -->|routes| GW[API Gateway] --> R[Routing servers: graph in memory]
    App -->|location batches| Ingest[Location intake] --> K[Kafka: raw locations]
    K --> MM[Map matching: points to roads]
    MM --> TS[Traffic job: speed per road each minute]
    TS --> K2[Kafka: live speeds] --> R
    MM --> Hist[(History without user ids)]
    Hist --> Learn[Nightly job: usual speeds and ETA model]
    Learn --> R
    Edits[(Map edits DB)] --> Build[Map build and checks] --> Tiles
    Build -->|new graph version| R
```

### Key flow
```mermaid
sequenceDiagram
    actor D as Driver's phone
    participant R as Routing server
    participant I as Location intake
    participant K as Kafka
    participant T as Traffic job
    D->>R: POST /v1/routes (origin, destination)
    R->>R: snap both points to roads, search with live + usual speeds
    alt no road connects them
        R-->>D: 404 no route
    else route found
        R-->>D: 200 routes with steps and eta_s
        loop every 15 s while driving
            D->>I: POST /v1/locations (session_id, batch_no, points)
            I->>K: store batch
            I-->>D: 202
            K->>T: match points to roads, update speeds
            T->>R: new live speeds
        end
        alt driver leaves the route and has a connection
            D->>R: POST /v1/routes from the current position
            R-->>D: 200 new route
        else no connection
            D->>D: route on the downloaded road graph with usual speeds
        end
    end
```

**Say while drawing:** The phone checks its own position against the route, so guidance continues in a tunnel. Every driver's points become speeds per road within about two minutes, and those speeds only change the costs in the graph, not its structure.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Finding a route fast enough
| Method | How it works | Limit |
| :--- | :--- | :--- |
| Dijkstra | Explores by cost in all directions | Correct, but may visit much of a country for a long trip |
| A* | Explores towards the target first | Better, but still slow over long distances |
| Classic contraction hierarchies | Adds shortcuts over unimportant junctions in advance | Very fast queries, but preparation depends on the costs, so live traffic is awkward (a later *customizable* version fixes this) |
| Partition based (customizable route planning) | Splits the map into nested areas and prepares costs between their borders | Slightly slower queries, but new costs are quick to apply |

We choose the **partition-based** method, because it separates three steps:
1. **Prepare the areas** from the road structure. Slow, but needed only when roads change.
2. **Apply costs**. Recalculate border-to-border costs inside each area, in parallel. Only areas with changed speeds need it.
3. **Query**. Search in detail near the start and end, and use the border costs in between.

A* is correct only if its guess is never too high. For time, use straight-line distance ÷ the highest possible speed. Turn rules mean that the search must work on *road pieces and turns*, not just junctions.

### From GPS points to live traffic
- **Map matching**: a point can be 10 m or more off, so the nearest road may be the parallel one. Use the whole sequence: a hidden Markov model picks the roads that are both near the points and possible to drive in that time.
- **Speed per road**: take one-minute windows by the time the point was recorded, and use the **median** of drivers. One parked car then does not look like a jam. A stopped group at a red light is normal, so measure the time to pass the whole piece.
- **Little data**: blend by confidence. *Example*: 2 drivers at 20 km/h where the usual speed is 60. With a weight of *5 drivers* for the usual speed: (2 × 20 + 5 × 60) ÷ 7 = 48.6 km/h.
- **Old data**: when live speeds pass their time limit, go back to the usual speed for that time of the week.
- **Repeats**: ignore a `(session_id, batch_no)` already seen in the window.

### Predicting the arrival time
Adding up today's speeds is wrong for a long trip, because you reach the last road an hour from now. Use live speeds for the first part, then move gradually to the **usual speed at the time you will be there**. Then a model corrects the sum for things that roads alone do not show, such as signals, weather and events.

Measure the error against real trips, by city and trip length. Look at late arrivals separately, because arriving late hurts more than arriving early. If the model fails, return the plain sum.

### Map tiles and versions
- Zoom level `z` has 4^z tiles. Send **vector tiles** (shapes and labels), which the phone draws. They are smaller than images, stay sharp, and allow night mode with the same data.
- The map version is part of the URL, so tiles never change and the CDN can keep them. A new map is a new version, released to a small share of users first.
- **Do not mix versions.** Segment ids differ between maps, so a route answer names its `graph_version`, and the traffic job keeps both versions fed until the old one is retired.
- Create tiles for deep zoom levels only when first asked for, as most of them are empty land or sea.

### Rerouting, fairness and privacy
- The phone decides that it left the route only after several points agree. One bad GPS point must not trigger a reroute.
- **A better route appears**: suggest it only if it saves enough time. Constant switching is dangerous and annoying.
- **Everyone gets the same shortcut**: sending all drivers there creates a new jam. Update speeds often, spread similar drivers over near-equal routes, and lower the rank of small residential streets.
- **Privacy**: use a random session id that changes, cut off the start and end of trips, publish a speed only when enough different drivers contributed, and delete raw points after a short time.
- **Fake traffic**: one person with many phones can fake a jam. Weigh by trusted devices and compare with other signals.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Phone loses its connection | It keeps the route and guides from GPS. Off the route, it uses the downloaded graph |
| Traffic job stops | Live speeds expire, and routing uses usual speeds. Tell the user that live traffic is missing |
| A routing server restarts | It joins only after the graph and speeds are loaded. Others carry the load |
| Location intake is overloaded | Drop or sample batches. Traffic is a little less exact, but routes still work |
| A bad map edit closes a motorway | Test routes run on each new version before release. Go back to the previous version |
| A CDN region fails | Another CDN or region serves tiles. The phone shows its cached ones |

---

## 6. Interview Checklist
- [ ] Shows that the graph (~23 GB) fits in memory, so routing is about computing
- [ ] Explains why plain Dijkstra is too slow and what is prepared in advance
- [ ] Separates road structure from changing costs, so traffic updates are cheap
- [ ] Map matching, median speeds, and a fallback when live data is thin or old
- [ ] ETA uses the speed expected when the driver gets there, not the speed now
- [ ] Versioned tiles on a CDN, guidance without a connection, and location privacy
