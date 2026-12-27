# System Design: News Feed (Twitter / Instagram Home Timeline)

## The idea
- **Hard part**: showing a feed in under 200 ms when some authors have 200 followers and others have 50 million.
- **Picture it**: a village postman. A normal letter is copied into the mailbox of each friend, so reading is quick. For news from the mayor, one poster on the square is enough. In the evening you empty your mailbox and look at the poster.
- **Key idea**: *hybrid fan-out*. Posts from normal accounts are pushed into each follower's ready-made timeline. Posts from very big accounts are stored once and merged in when somebody reads.
- **Why the simple way fails**: pushing everything: one post to 50 million followers takes all of our 350,000 writes per second for 143 seconds, but it should be visible in 5. Pulling everything: 35,000 feed loads per second from *200 followed accounts* each is 7 million lookups per second.
- **Remember**: "Push for normal accounts, pull for the very big ones, and merge the two when the feed is read."

---

## 1. Requirements & Scope
- **Functional**: publish posts (text + media references), follow/unfollow users, fetch a paginated home feed (chronological or ranked) of posts from followed accounts, delete posts.
- **Non-functional**: feed read P99 < 200 ms; new post visible to followers within *5 seconds* (eventual consistency); 99.95% read availability; no duplicate posts on publish retry.
- **Out of scope**: direct messaging, ad auctions, live video streaming, content moderation pipeline.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Feed reads | *100M DAU × 10 loads/day* = 1B/day ÷ 86,400 | ~11,600/s avg, ~35,000/s peak (*3×*) |
| Post writes | *50M posts/day* ÷ 86,400 | ~580/s avg, ~1,740/s peak (*3×*) |
| Push fan-out writes | 580/s × *200 avg followers* (non-celebrities) | ~116,000/s avg, ~350,000/s peak |
| Timeline cache RAM | *100M active users × 500 post IDs × ~90 B* per sorted-set entry, assumed | ~4.5 TB (400 GB if only the 8 B IDs counted) |
| Post metadata storage | 50M/day × *1 KB/post* | 50 GB/day (~18.25 TB/year) |

**Reading the numbers**: reads outnumber writes ~20:1, and naive push fan-out for a single account with *50M followers* would take `50M ÷ 350k/s ≈ 143 seconds` of entire cluster write capacity. A hybrid push/pull architecture is mandatory.

---

## 3. API Contracts & Data Schema
- `POST /v1/posts` `{text, media_keys[]}` + `Idempotency-Key` → `201 {post_id, created_at}`
- `DELETE /v1/posts/{post_id}` → `204`
- `POST /v1/users/{id}/follow` / `DELETE /v1/users/{id}/follow`
- `GET /v1/feed?cursor=<opaque_token>&limit=20` → `{items[], next_cursor}`

```sql
posts(post_id BIGINT PK, author_id BIGINT, idem_key TEXT, text TEXT, media_keys JSONB,
      deleted_at TIMESTAMPTZ, created_at TIMESTAMPTZ, UNIQUE (author_id, idem_key))
follows(follower_id BIGINT, followee_id BIGINT, created_at TIMESTAMPTZ,
        PRIMARY KEY (follower_id, followee_id))
-- Reverse index for fan-out lookup:
CREATE INDEX idx_follows_followee ON follows (followee_id, follower_id);
outbox(event_id BIGINT PK, payload JSONB, published_at TIMESTAMPTZ)
```
In Redis (sharded by `user_id`): `timeline:{user_id}` sorted set storing `(score=created_at_ms, member=post_id)` capped at the latest *500* IDs. The score is a timestamp because sorted-set scores are doubles, exact only up to 2^53, and 64-bit Snowflake IDs are larger, plus `post:{post_id}` cache for hydrated post payloads.

---

## 4. High-Level System Architecture
```mermaid
graph TD
    U[User] --> GW[API Gateway]
    GW --> PostSvc[Post Service]
    GW --> FeedSvc[Feed Service]
    PostSvc --> PostDB[(Posts + Outbox DB)]
    PostDB --> Relay[Outbox Relay] --> Q[Kafka: post.created]
    Q --> Fanout[Fan-out Workers]
    Fanout --> Graph[(Follow Graph DB)]
    Fanout --> Cache[(Redis Timelines)]
    FeedSvc --> Cache
    FeedSvc --> CelebCache[(Celebrity Outbox Cache)]
    FeedSvc --> Hydrate[(Post Cache / DB)]
    FeedSvc --> Ranker[Ranking Service]
    Ranker --> GW
```

### Key flow
```mermaid
sequenceDiagram
    actor U as User
    participant Feed as Feed Service
    participant Cache as Redis Timelines + Celebrity Cache
    participant Hyd as Post Cache + Posts / Follow DB
    participant Rank as Ranking Service
    U->>Feed: GET /v1/feed?cursor=...
    par hybrid fan-in
        Feed->>Cache: ZRANGE timeline:{user_id} from the cursor, BYSCORE REV
        Feed->>Cache: read followed celebrity outboxes
    end
    alt timeline cache miss or shard down
        Cache--xFeed: miss / error
        Feed->>Hyd: bounded pull (latest 100 posts), then warm the cache
    else cache hit
        Cache-->>Feed: merged candidate post_ids
    end
    Feed->>Hyd: batch hydrate post bodies + author info
    Hyd-->>Feed: posts, with deleted ones dropped
    Feed->>Rank: score candidates (50 ms timeout)
    alt ranker slow or down
        Rank--xFeed: timeout / error
        Feed-->>U: fallback to chronological order
    else ranked
        Rank-->>Feed: ranked posts
        Feed-->>U: feed page + next_cursor
    end
```

**Say while drawing:** Ordinary authors fan out on write into Redis timelines while celebrities are pulled and merged at read time; a ranker timeout degrades gracefully to chronological order.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Hybrid fan-out (push + pull)
Classify authors by follower count (e.g., *threshold = 100,000 followers*):
- **Normal accounts (push / fan-out-on-write)**: when a post commits to `Posts` + `Outbox`, Kafka workers fetch followers in batches from `Follow Graph DB` and insert `post_id` into each active follower's `timeline:{user_id}` in Redis (skipping users inactive for *> 30 days*, who rebuild on login).
- **Celebrity accounts (pull / fan-out-on-read)**: do NOT push to millions of follower caches. Write `post_id` only to `celeb_posts:{author_id}`. At read time, `Feed Service` fetches the user's pre-materialized `timeline:{user_id}` plus recent posts from the few celebrities they follow, k-way merges them, and passes the top ~200 candidates to `Ranker`.

### Idempotent publishing and transactional outbox
Writing `posts` and pushing to Kafka separately risks lost fan-out on crash. Insert the post and an `outbox` event in one database transaction, with `UNIQUE (author_id, idem_key)` so client retries return the original `post_id` without creating duplicate posts or duplicate fan-out events.

### Cursor pagination vs. OFFSET
`OFFSET 20` breaks on a live feed: if 5 new posts arrive while the user reads page 1, page 2 repeats 5 posts. Use **keyset / cursor pagination** (for chronological feeds a cursor holding `(created_at_ms, post_id)`, described below; opaque signed cursor carrying `(session_snapshot_id, offset)` or seen-ID Bloom filter for ranked feeds).

The timeline set is scored by `created_at_ms`, so the next page runs `ZRANGE timeline:{user_id} <cursor_ms> -inf BYSCORE REV LIMIT 0 <n>`. The cursor time is included, then entries with that same time and `post_id >= cursor_post_id` are skipped, fetching further if needed. This keeps posts that share a millisecond. Redis orders equal scores by member text, so store IDs zero-padded to a fixed width.

### Deletes, unfollows, and cache hydration
Store only `post_id` (8 bytes) in `timeline:{user_id}`, never full post JSON. On read, batch-hydrate `post:{post_id}` from Redis/DB:
- Deleted posts have `deleted_at IS NOT NULL` (or a tombstone in `post:{post_id}`) and are dropped during hydration immediately without scanning millions of follower timelines.
- Unfollows either remove that author's IDs lazily during hydration (checking a cached set of followed/muted authors) or trigger an async trim of `timeline:{user_id}`.

### Ranking and hot-key protection
For ranked feeds, retrieve ~200–500 recent candidate IDs (from push cache + celebrity pull), score with a lightweight ML ranker using cached engagement features, and fall back to reverse-chronological order if `Ranker` exceeds its *50 ms* budget. Replicate hot celebrity keys (`celeb_posts:{author_id}`) across multiple cache replicas or local in-process caches on `Feed Service` (short TTL *2–5 s*) to prevent single-shard Redis hotspots.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Redis timeline cache miss or shard crash | Rebuild `timeline:{user_id}` on demand via bounded pull from `Follow Graph DB` + `Posts DB` (latest 100 posts), then warm cache |
| Fan-out worker backlog / Kafka lag | Prioritize recently active users; shed inactive-user fan-out; celebrity pull path remains unaffected |
| Ranker service slow or down | Timeout at *50 ms* and fall back to chronological order |
| Outbox relay restarts and republishes event | `ZADD` on `timeline:{user_id}` with `post_id` is idempotent, so replayed fan-out events produce no duplicates |
| Post DB primary fails over | Promote synchronous/quorum replica; read traffic continues from cache replicas |

---

## 6. Interview Checklist
- [ ] Read/write ratio and celebrity fan-out arithmetic shown
- [ ] Hybrid push + pull threshold and merge path explained
- [ ] Transactional outbox + `UNIQUE (author_id, idem_key)` prevents lost fan-out and duplicate posts
- [ ] Keyset/cursor pagination vs. broken `OFFSET`
- [ ] Store IDs only in timelines so edits, deletes, and unfollows stay consistent
- [ ] Graceful degradation on Ranker timeout or Redis loss
