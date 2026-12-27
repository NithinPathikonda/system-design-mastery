# System Design: URL Shortener (TinyURL / Bitly)

## The idea
- **Hard part**: giving every link a short code that nobody else has, and then answering 100 times more reads than writes very quickly.
- **Picture it**: speed dial on a phone. One short button stands for a long number. You set it rarely and press it all the time. Each shop gets its own block of buttons in advance, so two shops never give out the same one.
- **Key idea**: each server takes a *range* of numbers, scrambles each number so codes are hard to guess, and writes it in *Base62*. Redirects are answered from a cache, and clicks are counted later from events.
- **Why the simple way fails**: cutting a hash down to 7 characters is not unique. With 6 billion links in 3.5 trillion codes, about 1 new code in 590 is already taken. At 40 new links per second that is one clash every 15 seconds, and without a check it overwrites somebody's link.
- **Remember**: "Hand out number ranges so codes never clash, serve redirects from a cache, and never let click counting slow a redirect."

---

## 1. Requirements & Scope
- **Functional**: create a short link for a long URL; redirect; optional custom alias and expiry; click counts.
- **Non-functional**: redirect P99 < 100 ms in the server's region; 99.99% availability for redirects (creating links may be lower); a link, once returned, is never lost or reassigned.
- **Out of scope**: accounts and billing, link previews.

**Ask first**: must codes be unguessable? Do we need exact click analytics? Can a deleted code be reused? (Here: hard to guess, approximate counts, never reused.)

---

## 2. Scale & Back-of-the-Envelope Estimation
Inputs in *italics* are assumptions to confirm with the interviewer.

| Item | Calculation | Result |
| :--- | :--- | :--- |
| Writes | *100M/month* ÷ 2.6M s | ~40/s avg, ~120/s peak (×3) |
| Reads | *10B/month* ÷ 2.6M s | ~3,900/s avg, ~12,000/s peak |
| Storage | 100M × *500 B* | 50 GB/month, ~3 TB in 5 years |
| Records | 100M × 60 months | 6 billion |
| Code space | 62⁷ (7 Base62 characters) | ~3.5 trillion |
| Hot cache | *20M popular links* × 500 B | ~10 GB |

**Reading the numbers**: writes are tiny and reads are 100 times more frequent, so this is a caching and availability problem. 10 GB of hot data fits on one cache node; use several for safety. 7 characters leave over 500 times more codes than we need.

---

## 3. API Contracts & Data Schema
- `POST /v1/links` `{long_url, alias?, expires_at?}` + `Idempotency-Key` → `201 {code, short_url}`; `409` if the alias is taken
- `GET /{code}` → `302` with `Location`; `404` unknown; `410` expired or deleted
- `DELETE /v1/links/{code}` (owner only)
- `GET /v1/links/{code}/stats`

```sql
links(code VARCHAR(16) PK, long_url TEXT NOT NULL, owner_id, created_at, expires_at, deleted_at)
link_clicks_hourly(code, hour, clicks, PRIMARY KEY (code, hour))
```
The only hot query is lookup by `code`, so any key-value store or a sharded relational table works. Shard by `hash(code)`.

---

## 4. High-Level System Architecture
```mermaid
graph TD
    C[Client] --> LB[Load balancer]
    LB --> R[Redirect service]
    LB --> W[Create service]
    R --> Cache[(Cache)]
    Cache -.miss.-> DB[(Links store)]
    W --> IDs[ID range allocator]
    W --> DB
    R -->|click event| Q[Event log]
    Q --> Agg[Aggregator] --> Stats[(Click counts)]
```
Redirect and create are separate services, so a bug or load spike in creation cannot stop redirects.

### Key flow
```mermaid
sequenceDiagram
    actor U as User
    participant R as Redirect service
    participant C as Cache
    participant DB as Links store
    participant Q as Event log
    U->>R: GET /{code}
    R->>C: get(code)
    alt cache hit
        C-->>R: long_url, or a cached "not found"
    else cache miss or cache down
        C--xR: miss / error
        R->>DB: read by code, with a concurrency limit
        DB-->>R: link row or nothing
        R--)C: store the link (long TTL) or "not found" (a few seconds)
    end
    alt link is active
        R-->>U: 302 Found (Location: long_url)
        R--)Q: publish click event (drop it if the log is down)
    else unknown code
        R-->>U: 404
    else expired or deleted
        R-->>U: 410
    end
```

**Say while drawing:** Redirects stay up even when the cache or click-event log is down; `302` keeps clicks visible to us instead of letting browsers hide them.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Making codes
| Method | Problem |
| :--- | :--- |
| Hash the URL and truncate | Collisions, so every write needs a check and a retry |
| Random 7 characters | Simple and hard to guess; needs a unique constraint and a rare retry |
| Counter → Base62 | No collisions, but sequential codes can be listed by anyone |

Both of the last two work. A good answer: each server takes a **range** of numbers (say 1,000) from a small allocator, scrambles each number with a reversible keyed permutation over 0 to 62⁷−1, and encodes it in Base62. No collisions among generated codes, no central call per request, and neighbours do not look alike. Scrambling is not access control: a private link still needs a login. A crash wastes the rest of a range, which is harmless.

Custom aliases share the same key space, so always insert with "only if absent", and retry a generated code if an alias already took it.

### 301 or 302
`301` says the move is permanent: browsers may cache it, which saves load but hides later clicks and makes changing or removing the link unreliable. `302` sends each click to us. Use `302` here; choose `301` only when analytics and editing do not matter.

### Cache behaviour
Cache-aside with a long TTL, since a mapping rarely changes. On delete, remove the cache entry. Cache "not found" for a few seconds, so people scanning random codes do not reach the database. For one very popular code, keep a small in-process cache too.

### Counting clicks without slowing redirects
Publish an event and return at once. An aggregator adds counts per code per hour. If the event log is down, drop the event: a redirect matters more than a count. Say this trade-off out loud.

### Abuse
Short links hide the destination. Check new URLs against a malicious-URL list, rate limit creation per account and IP, accept only `http` and `https`, and allow takedown.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Cache down | Read from the database with a concurrency limit; scale read replicas |
| ID allocator down | Servers keep using their current range; keep ranges large enough to cover an outage |
| Region lost | Serve redirects from replicas elsewhere; new links may briefly be missing there |
| Create request retried | Idempotency key returns the same code |

---

## 6. Interview Checklist
- [ ] Chose a code method and explained collisions and guessability
- [ ] 301 versus 302 tied to analytics and deletion
- [ ] Redirect path survives cache and analytics failures
- [ ] Custom aliases cannot overwrite existing codes
- [ ] Mentioned abuse protection
