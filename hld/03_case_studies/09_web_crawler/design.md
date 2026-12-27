# System Design: Web Crawler

## The idea
- **Hard part**: downloading 1,000 pages per second while asking each single site for only about one page per second.
- **Picture it**: a team that goes from door to door with a survey. Every house has a card that says when somebody may ring again. With 1,000 houses, everybody always has a door to go to. With one house, a bigger team does not help.
- **Key idea**: a *frontier* with two levels. *Priority queues* decide what matters, and *per-host queues* with a `next_allowed_at` time decide when. A *Bloom filter* remembers which URLs were seen.
- **Why the simple way fails**: one simple queue. A page with *10,000 links* to its own site puts all of them next to each other. Either we hit that site with thousands of requests at once, or, at one per second, the queue is stuck for 10,000 seconds, almost 3 hours.
- **Remember**: "The hard part is not downloading, it is scheduling: one queue per host, and always enough different hosts."

---

## 1. Requirements & Scope
- **Functional**: start from seed URLs, download pages, extract links, store content, and revisit pages that change.
- **Non-functional**: polite to every site; no repeated work; survives crashes; handles hostile pages; grows horizontally.
- **Out of scope**: ranking and the search index ([see search](../../02_building_blocks/07_search_index/README.md)), running JavaScript (*static HTML only*).

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Pages | *1B per month* ÷ 2.6M s | ~385/s, *~1,000/s peak* |
| Bandwidth | 385/s × *100 KB* | ~40 MB/s (~300 Mb/s) |
| Content | 1B × 100 KB | ~100 TB/month before compression |
| Seen URLs | *10B* in a Bloom filter at 1% error | ~12 GB |

**Reading the numbers**: the download rate is modest. The difficulty is **politeness and scheduling**: with one request per second per site, 1,000 pages/s needs at least 1,000 different sites in progress.

---

## 3. API Contracts & Data Schema
```text
frontier item: {url, host, priority, next_allowed_at, depth}
urls(url_hash PK, url, status, last_crawled_at, next_crawl_at, content_hash, etag)
hosts(host PK, robots_rules, robots_fetched_at, crawl_delay_s)
pages: compressed content in object storage, keyed by content hash
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Seeds --> F[URL frontier: per-host queues]
    F --> Fe[Fetchers]
    Fe --> DNS[DNS cache]
    Fe --> Rob[(robots.txt cache)]
    Fe --> Store[(Content store)]
    Store --> P[Parser]
    P --> Norm[Normalise URLs] --> Seen{Seen before?}
    Seen -->|no| F
    P --> Dup[Content duplicate check]
```

### Key flow
```mermaid
sequenceDiagram
    participant F as URL frontier (per-host)
    participant Fe as Fetcher
    participant Rob as DNS + robots.txt cache
    participant Web as Target host
    participant P as Content store + Parser
    F->>Fe: lease next ready URL (respects per-host crawl delay)
    Fe->>Rob: resolve IP + check robots.txt
    alt disallowed by robots.txt
        Rob-->>Fe: disallowed
        Fe-->>F: mark skipped (do not fetch)
    else allowed
        Fe->>Web: HTTP GET (timeout, User-Agent)
        alt 200 OK
            Web-->>Fe: HTML body
            Fe->>P: store content + parse + normalise outlinks
            P->>F: enqueue unseen URLs (seen-set check)
        else 429 / 5xx / timeout
            Web--xFe: slow / error / timeout
            Fe-->>F: backoff host + lower priority (retry later)
        else fetcher crashes mid-fetch
            Note over F: item lease expires and another fetcher retries
        end
    end
```

**Say while drawing:** Per-host queues in the frontier enforce politeness so one slow or hostile domain never stalls the rest of the fetcher fleet.

---

## 5. SDE-III Deep Dives & Bottlenecks
### The frontier
Two levels. **Priority queues** decide *what matters* (page importance, how often it changes). **Per-host queues** decide *when*: each host has a `next_allowed_at`, and a scheduler picks hosts that are ready. Partition by host, so one worker group owns a site's rate limit.

### Politeness
Follow `robots.txt` (RFC 9309), cache it for a limited time, identify your crawler with a contact address, limit requests per host and per IP address (many hosts can share one server), and slow down on `429` or `503`.

### Not repeating work
- **URLs**: normalise first (lower-case host, remove `#fragment`, resolve relative paths, drop tracking parameters carefully). A Bloom filter answers "seen?" quickly. A false "yes" skips a page, so keep the exact store if that matters.
- **Content**: an exact hash finds identical copies; SimHash finds near-copies.

### Traps and hostile input
Endless calendars or session ids create infinite URLs. Limit depth, URL length and pages per host. Set timeouts and a maximum size. **Block private and internal addresses**, including after redirects and DNS resolution, or the crawler can be used to reach your own network (SSRF). Parse in an isolated process.

### Recrawling
Send `If-None-Match` or `If-Modified-Since`; a `304` saves the download. Visit often-changing pages more often, and back off for ones that never change.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Fetcher crashes | The frontier item's lease expires and it is retried |
| Slow site | Timeout; lower its priority so it cannot fill all workers |
| Frontier lost | Persist queues and checkpoint |
| Permanent errors | Stop after a few tries and record why |

---

## 6. Interview Checklist
- [ ] Per-host politeness and robots rules
- [ ] URL and content de-duplication
- [ ] Trap and SSRF protection
- [ ] Priority and recrawl policy
- [ ] Resumes after failure
