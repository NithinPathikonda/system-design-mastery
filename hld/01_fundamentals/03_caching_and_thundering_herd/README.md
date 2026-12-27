# Caching and Thundering Herd

## In one minute
A cache keeps copies of data somewhere faster or closer, to cut latency and protect the database. Reading is easy. The hard parts are **keeping copies fresh** and **surviving the moment when popular entries disappear**.

**Picture it**: a receptionist who keeps a card with the most wanted phone numbers, because the full directory is in the basement. The card is the cache and the directory is the database. If a number changes, the card is wrong until somebody corrects it.

**Where the picture stops**: One receptionist walks to the basement once. If a popular entry disappears from a real cache, thousands of requests can run to the database in the same moment, unless you let one go and make the others wait for its answer.

## How it works
| Pattern | Flow | Use when |
|---|---|---|
| Cache-aside | App checks the cache, on a miss reads the DB and fills the cache | The default for read-heavy data |
| Read-through | The cache loads from the DB itself | You want loading logic in one place |
| Write-through | Write cache and DB together before replying | Data is read soon after it is written |
| Write-behind | Write the cache, save to the DB later | Very frequent writes where losing a few is acceptable |

**On update with cache-aside, write the DB first, then delete the cache entry.** Deleting is safer than setting: two parallel updates could set the cache in the wrong order.

A small race remains. Reader A misses and reads the old value; a writer updates the DB and deletes the entry; A then stores the old value. Always set a **TTL** (expiry time) so mistakes heal, and use version checks if you need more.

**Hit ratio matters more than it looks.** At 99% hits the DB sees 1% of reads. At 95% it sees 5%, which is five times more load.

**Three failures with similar names**
| Name | Cause | Fix |
|---|---|---|
| Stampede (thundering herd) | One hot entry expires and everyone reloads it | One loader per key, serve the old value meanwhile, refresh early |
| Avalanche | Many entries expire together, or the cache dies | Random extra TTL, replicas, rate limit the DB |
| Penetration | Requests for things that do not exist | Cache "not found" briefly, or use a Bloom filter |

**Early refresh (XFetch)**: each reader refreshes a little early with a probability that rises near expiry: refresh if `now − delta × beta × ln(random()) ≥ expiry`, where `delta` is the time a reload takes, `beta` is usually 1 and `random()` is between 0 and 1. It needs no locks.

## Use cases
| Case | Setup | Why |
|---|---|---|
| Product page | Cache-aside, TTL of minutes, delete on update | Read far more than changed |
| Login sessions | Fast store with TTL | Expiry is natural. Decide what happens if it is lost |
| Images and scripts | CDN with a hash in the file name | The content never changes, so cache for a year |
| Expensive report | Refresh in the background | Users never wait for the slow query |

## When not to use it
- The database is already fast enough. A cache adds a second source of truth.
- Data must be exact at the moment of decision, such as the final balance check.
- Entries are rarely reused: the hit ratio will be low.

## Trade-offs
| Choice | Benefit | Cost |
|---|---|---|
| Long TTL | More hits | Older data |
| In-process cache | Fastest, no network | Each server has its own copy; hard to clear everywhere |
| Shared cache | One copy for all servers | A network trip and another system to run |
| LRU eviction | Simple, good for recent items | One large scan can push out useful items |
| LFU eviction | Keeps truly popular items | Slower to adapt when popularity changes |

## What goes wrong
- **Hot key** overloads one cache server. Fix: keep it in process memory for a few seconds, or store several copies.
- **Cold start** after a restart sends all traffic to the DB. Fix: warm up and let traffic in gradually.
- **Leaking private data** when the key omits the user or language. Fix: include everything that changes the answer.
- **The cache becomes required** because the DB cannot survive without it. Fix: test that case and shed load.

## Interview questions
1. **Delete or update the cache on write?** Delete. Updates can arrive out of order and leave an old value, while a delete only causes one extra read.
2. **A key with 50,000 reads/s expires. What happens?** Every request misses and hits the DB. Let one request reload while others get the old value or wait briefly.
3. **How do you choose a TTL?** Ask how old the data may be before someone is harmed, then add random time so entries do not expire together.
4. **The cache cluster dies. What now?** Limit concurrent DB queries, serve a reduced page, and refill gradually.
5. **When is write-behind acceptable?** For counters and similar data. Unsaved changes are lost if the cache fails, so never for payments.
6. **Why cache "not found"?** Repeated requests for missing ids otherwise reach the DB each time. Use a short TTL and clear it when the item is created.
