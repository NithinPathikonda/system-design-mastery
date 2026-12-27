# System Design: Real-Time Live Video Comments (YouTube Live / Twitch Chat)

## The idea
- **Hard part**: delivering live chat to 1M viewers on one stream at 1,000 comments/s without melting links or flooding screens.
- **Picture it**: a live TV call-in show with a producer. A million viewers text at once; the producer puts host and paid texts straight on air, picks ten viewer texts/s, and sends one ticker to regional towers while senders still see their own text.
- **Key idea**: *two-tier fan-out with priority adaptive sampling*. HTTP POST gives authors instant local display; a Stream Aggregator packs comments into one 2 KB batch/s sent via regional brokers to edge SSE gateways (100k viewers each), while delete tombstones bypass sampling.
- **Why the simple way fails**: pushing all 1,000 comments/s (*200 B* each) to 1M viewers burns 200 GB/s (1.6 Tbps)—100× above the 16 Gbps sampled budget—and nobody can read 1,000 lines/s.
- **Remember**: "Sample normal chat to ~10/s, send 1-second SSE batches down a two-tier tree, and show authors their own post immediately."

---

## 1. Requirements & Scope
- **Functional**: viewers on a live video stream see incoming comments in near real time (*< 1–2 s* end-to-end delivery); authenticated users post comments (with read-your-own-write confirmation); creators and moderators enable slow mode, pin/highlight paid or VIP comments, delete comments, or ban users; support synchronized chat replay on recorded VODs.
- **Non-functional**: support *10M* concurrent viewers platform-wide and *1M* concurrent viewers on a single hot stream; graceful degradation under celebrity comment storms (*1,000+ writes/s* on one stream); tolerate edge gateway restarts without reconnect thundering herds; 99.95% chat availability (chat outages must never disrupt video playback).
- **Out of scope**: video ingest/transcoding/CDN delivery, payment processing for paid badges/Super Chats, direct 1:1 private messaging.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Concurrent viewers | *10M viewers* across *50,000 streams* (*1M* on hottest stream) | Extreme 1-to-1M single-key fan-out |
| Raw write throughput | *10,000 comments/s avg*, *50,000/s peak* (*1,000/s* on hot stream) | Manageable ingestion, explosive fan-out |
| Naive unsampled egress (hot stream) | *1,000 comments/s* × *200 B* × 1M viewers | 200 GB/s (1.6 Tbps) — unreadable and unsustainable |
| Sampled + batched egress (hot stream) | *10 comments/s* (*2 KB/s* batched) × 1M viewers | 2 GB/s (16 Gbps) — **100× bandwidth reduction** |
| Edge gateway nodes (hot stream) | 1M viewers ÷ *100,000 conns/node* (*1.6 Gbps*, *~2 GB* socket RAM) | 10 active nodes (*20* provisioned across regions) |
| Platform-wide edge gateways | 10M viewers ÷ *100,000 conns/node* | 100 active nodes (*~150* globally with headroom) |
| Daily durable comment storage | 10,000/s × 86,400 s × *300 B/comment* | 259.2 GB/day (~94.6 TB/year before cold archival) |

**Reading the numbers**: A single 1M-viewer event cannot broadcast every raw comment (`1.6 Tbps` egress, and humans cannot read 1,000 lines/second anyway). Combining a **hierarchical fan-out tree** with **priority-preserving adaptive sampling and 500 ms–1 s batching** cuts single-stream egress from 1.6 Tbps to 16 Gbps while keeping chat readable, smooth on mobile batteries, and well within 10–20 edge gateways.

---

## 3. API Contracts & Data Schema
- **Write Path (Stateless HTTPS over HTTP/2 or HTTP/3)**:
  - `POST /v1/streams/{stream_id}/comments` (`Idempotency-Key`) `{body, client_stream_offset_ms}` → `201 {comment_id, stream_offset_ms, created_at}` (or `429 {retry_after_ms}` under slow mode). The server rejects a `client_stream_offset_ms` far from the live clock, and never changes it. `comment_id` is calculated from `(stream_id, user_id, idem_key)`, for example as a UUID version 5, so a retry always gets the same ID and the same row
  - `DELETE /v1/streams/{stream_id}/comments/{comment_id}?offset_ms={o}` (moderator/creator) → `204` (`offset_ms` finds the time bucket and row)
- **Read / Push Path (Server-Sent Events over HTTP/2, with `Last-Event-ID` reconnect)**:
  - `GET /v1/streams/{stream_id}/comments/stream?last_seq_id={seq}` (`Accept: text/event-stream`)
  - Emits batched frames every *500 ms–1 s*:
    - `event: batch` `id: 98421` `data: {"comments": [...], "dropped_count": 412}`
    - `event: tombstone` `data: {"delete_comment_ids": [...], "ban_user_ids": [...]}`
- **VOD Replay API**:
  - `GET /v1/streams/{stream_id}/comments/replay?offset_ms=120000&window_ms=30000` → `200 {comments: [...]}`

```sql
-- Append-heavy VOD replay & audit store (Cassandra / ScyllaDB, partitioned by stream_id + 5-min bucket)
-- Partitioning by (stream_id, time_bucket) prevents unbounded wide partitions on 12-hour mega-streams.
CREATE TABLE stream_comments (
    stream_id        BIGINT,
    time_bucket      INT,        -- floor(stream_offset_ms / 300000), 5-minute buckets
    stream_offset_ms BIGINT,
    comment_id       UUID,
    user_id          BIGINT,
    tier             TINYINT,    -- 0=normal, 1=member, 2=paid/pinned, 3=mod/creator
    body             TEXT,
    deleted          BOOLEAN,    -- the Replay Writer leaves this out: writing false (or null) could undo a delete
    PRIMARY KEY ((stream_id, time_bucket), stream_offset_ms, comment_id)
) WITH CLUSTERING ORDER BY (stream_offset_ms ASC, comment_id ASC);

-- Ephemeral hot-stream state in Redis:
-- idem:{user_id}:{idem_key}          -> comment_id, short TTL (a retry gets the first answer)
-- slow:{stream_id}:{user_id}         -> TTL = slow_mode_sec (atomic SET NX EX)
-- banned:{stream_id}                 -> SET / Bloom filter of banned user_ids
-- recent:{stream_id}                 -> capped Redis Stream / List of last 100 broadcast batches
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Author[Commenting Viewer] -->|HTTPS POST| WriteGW[Write API + Slow-Mode / Fast Filter]
    WriteGW -->|check slow mode & bans| Redis[(Redis: Slow Mode, Bans, Ring Buffer)]
    WriteGW -->|publish raw comment| Kafka[Kafka: raw-comments]
    Kafka --> Mod[Async ML Toxicity Moderation]
    Mod -->|delete / ban tombstones| Agg[Stream Aggregator & Sampler]
    Kafka --> Agg
    Kafka --> Saver[Replay Writer] --> Store[(Wide-Column Store: ScyllaDB / Cassandra)]
    Agg -->|1 batched frame per 500ms-1s| RegBroker[Regional Fan-Out Brokers]
    RegBroker -->|1 subscription per hot stream| Edge1[Edge SSE Gateway 1: 100k viewers]
    RegBroker -->|1 subscription per hot stream| Edge2[Edge SSE Gateway N: 100k viewers]
    Edge1 -->|SSE batches + tombstones| V1[Viewers 1..100k]
    Edge2 -->|SSE batches + tombstones| V2[Viewers 900k..1M]
```

### Key flow
```mermaid
sequenceDiagram
    participant A as Author
    participant W as Write Service
    participant R as Redis
    participant K as Kafka
    participant Agg as Stream Aggregator
    participant Edge as Edge SSE Gateway
    participant V as Viewers (100k)
    A->>W: POST /comments (body, idem_key, stream_offset_ms)
    W->>R: look up idem_key, then ban set, then SET slow:{stream}:{user} NX EX 5
    alt same idem_key seen before
        W-->>A: 201 with the first comment_id
    else banned or slow-mode cooldown active
        W-->>A: 403 Forbidden or 429 Retry-After
    else Kafka does not confirm
        W--xK: produce raw comment, no ack
        W->>R: remove the slow-mode key
        W-->>A: 503, retry with the same body and idem_key
    else allowed
        W->>K: produce raw comment
        K-->>W: ack
        W->>R: save idem_key with comment_id
        W-->>A: 201 comment_id (client renders own comment immediately)
        K->>Agg: consume raw comments, drop a repeated comment_id
        Agg->>Agg: prioritize creator/mod/paid, sample normal comments to ~10/s, batch every 1s
        Agg->>Edge: broadcast single 2 KB batch frame to subscribed edge gateways
        Edge->>V: write 2 KB SSE frame to all 100k connected sockets
    end
```

**Say while drawing:** Writes go over stateless HTTP POST so the author immediately sees their own comment even if the stream is heavily sampled. Downstream, a Stream Aggregator collapses 1,000 raw comments/s into one prioritized 2 KB batch per second and fans it out down a two-tier tree to edge SSE gateways, cutting single-stream egress by 100×.

---

## 5. SDE-III Deep Dives & Bottlenecks

### Hierarchical fan-out, adaptive sampling, and author read-your-own-write
Broadcasting every comment from the ingestion tier directly to *1,000,000* viewers creates an $O(W \times V)$ explosion in both CPU and egress.
- **Two-tier fan-out tree**: Each Edge SSE Gateway maintains *1* subscription per active `stream_id` to its Regional Fan-Out Broker (not 100,000 subscriptions!). On a 1M-viewer stream across 20 edge nodes, the Stream Aggregator emits just **1** batched frame per second to *3–5* regional brokers, which forward to *20* edge gateways, which write the pre-serialized UTF-8 bytes directly to each viewer's kernel socket buffer (`write` / `epoll` / `io_uring`) without re-encoding JSON per user.
- **Priority-preserving adaptive sampling**: When a stream exceeds a readable threshold (e.g., *> 15 comments/s*), the Stream Aggregator switches from "deliver all" to "top-chat sampling":
  - **Tier 3 (Creator & Moderators)** and **Tier 2 (Pinned / Paid / Super Chat)**: 100% pass-through, never dropped.
  - **Tier 1 (Channel Members / Verified)** and **Tier 0 (General Viewers)**: reservoir-sampled or token-bucket capped to fill the remaining budget (*~10–15 comments/s*), bundled into *1* frame every *500 ms–1 s*.
- **Read-your-own-write illusion**: Because `POST /comments` returns `201 {comment_id, ...}`, the author's app injects their own comment locally into their chat list immediately and deduplicates by `comment_id` if it also arrives in the SSE stream. The author always feels heard, even when only 1% of general messages fan out to 1M strangers.

### SSE over HTTP/2 vs. WebSockets
| Dimension | SSE over HTTP/2 + HTTP POST | WebSockets |
| :--- | :--- | :--- |
| **Directionality** | Server → Client push + stateless HTTP POST writes | Full-duplex persistent socket |
| **Proxy / CDN / LB compatibility** | Native HTTP; effortless HTTP/2 multiplexing with other API calls | Requires `Upgrade` handshake; trickier through some corporate proxies |
| **Auto-reconnect & cursor** | Built into browser `EventSource` (`Last-Event-ID` header) | Must build custom heartbeat + reconnect + cursor protocol |
| **Binary framing / bidirectional chat** | UTF-8 text frames only | Supports compact binary (Protobuf) and ultra-low-latency bidirectional frames |

- **Why SSE + HTTP POST is a strong default here**: Most live viewers only read (*over 99%*). Decoupling stateless `POST /comments` lets you rate-limit, authenticate, and autoscale writes independently from *10M* long-lived read connections, while edge SSE gateways remain dead-simple broadcast pipes. (If the product also streams high-frequency bidirectional game events or binary Protobuf payloads, WebSockets over the same edge-gateway architecture is a clean drop-in swap.)

### Multi-stage moderation, slow mode, and live tombstone deletes
Spam raids and toxic messages can ruin a live broadcast in seconds, yet running a heavy ML classifier synchronously on *50,000 comments/s* adds latency and fragility.
- **Fast synchronous gate (< 5 ms)**: On `POST /comments`, check the per-stream ban list (in-memory Bloom filter + Redis exact check), per-user slow-mode cooldown (`SET slow:{stream_id}:{user_id} 1 NX EX :sec`), duplicate-text burst detector, and a fast Aho-Corasick blocked-word matcher. Shadow-banned users receive `201` locally (so they don't immediately spin up new accounts) while their message is silently dropped from Kafka.
- **Async ML moderation & tombstone propagation**: All accepted comments stream to ML toxicity workers and human moderator dashboards. When a moderator or classifier flags a message or bans a user, the service writes `deleted = true` in the replay store and publishes a high-priority `tombstone` event (`delete_comment_ids` / `ban_user_ids`) straight to the Stream Aggregator, bypassing sampling. Edge gateways broadcast the tombstone within *< 1 s* so every viewer's client immediately wipes the offending message(s) from the DOM.

### Reconnect storms, ring-buffer catch-up, and video-delay sync
- **Preventing thundering herds on edge gateway restart**: If an edge node holding *100,000* viewers restarts, immediate client retries would hammer the reconnect VIP with 100k TLS handshakes in 1 second. Clients must reconnect using **full jitter** (random delay in `[0.5 s, 10 s]`) and pass `Last-Event-ID` (`last_seq_id`).
- **Bounded catch-up (skip stale backlog)**: Each stream keeps only the last *100* broadcast batches in a capped Redis ring buffer. If a reconnecting viewer is 3 seconds behind, they receive the missed 3 batches; if they were offline for 2 minutes, the edge gateway fast-forwards them to the latest *20* comments instead of flooding them with thousands of obsolete messages.
- **Video-player time alignment (no chat spoilers)**: Live HLS/DASH segments typically lag real-time capture by *3–15 seconds*, while SSE chat arrives in *< 1 s*. Every comment carries `stream_offset_ms` (relative to the live ingest clock). Clients can hold incoming comments in a small local buffer and reveal them when `player.current_stream_offset_ms >= comment.stream_offset_ms`—stopping chat from spoiling a live goal or boss fight before the viewer sees it, and using the exact same `stream_offset_ms` index to drive VOD chat replay later.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Edge SSE gateway crashes (100k viewers disconnected) | Clients reconnect to healthy edge nodes with randomized *0.5–10 s* jitter and `Last-Event-ID`, catching up from the Redis ring buffer; video playback continues uninterrupted |
| Celebrity moment spikes writes to *10×* normal (*10,000/s* on one stream) | Adaptive sampler holds outbound broadcast steady at *10–15 comments/s* (*2 KB/s* per viewer); write API activates automatic dynamic slow mode (e.g., *1 comment per 10 s* per user) to protect Kafka and storage |
| Async ML moderation pipeline lags or goes down | Fast synchronous blocked-word filter, slow mode, and human moderator tombstones continue operating; chat does not stall waiting on ML |
| Replay store (ScyllaDB/Cassandra) suffers regional write degradation | Live chat is not affected: the store is filled by a separate Kafka consumer. It falls behind, retries, and catches up later, as long as Kafka keeps the messages |
| Stream Aggregator node fails for a mega-stream | Kafka consumer group rebalances the stream's partition to a standby aggregator within *a few seconds*; clients miss at most a few batches while edge subscriptions stay open |
| Malicious spam botnet floods `POST /comments` | Per-account age/verification gates, dynamic slow mode, IP/device WAF rate limits, and shadow-banning drop spam before it ever reaches the fan-out tree |

---

## 6. Interview Checklist
- [ ] Unsampled (`1.6 Tbps`) vs. sampled + batched (`16 Gbps`) single-stream egress arithmetic proves the **100×** reduction
- [ ] Two-tier fan-out tree (Aggregator → Regional Brokers → Edge Gateways holding 100k conns each) eliminates $O(W \times V)$ bottlenecks
- [ ] Priority-preserving adaptive sampling + immediate author read-your-own-write keeps chat readable and responsive
- [ ] SSE over HTTP/2 + stateless HTTP POST vs. WebSockets trade-offs clearly compared
- [ ] Fast sync filters + async ML/mod tombstone propagation handle abuse without blocking live delivery
- [ ] Jittered reconnects, bounded ring-buffer catch-up, and `stream_offset_ms` video-sync / VOD replay covered
