# Machine Coding: Distributed Rate Limiter
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15`

---

## 1. Functional Requirements (FR)
- Rate limit requests per client (by IP or User ID).
- Support Token Bucket, Sliding Window Log, and Leaky Bucket algorithms.
- Return 429 Too Many Requests when limit exceeded.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Zero race conditions under concurrent client calls.
- Low memory footprint and thread-safe sliding window cleanup.

---

## 3. Recommended Design Patterns
- Strategy: token bucket, sliding window log and leaky bucket share one interface
- Sharded locks: clients in different shards never wait for each other
- Injected clock, so tests do not sleep

---

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/03_rate_limiter/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **Which algorithm would you pick for a public API?**
   Usually a token bucket: it allows short bursts, keeps a steady average, and needs two numbers per client. Use the log when the limit must be exact, and a leaky bucket when the system behind you needs a smooth rate.
2. **How do you limit across 20 servers?**
   Keep the state in a shared store such as Redis and update it in one atomic step, for example a Lua script. To save round trips, each server can take a small batch of tokens, which makes the limit slightly less exact.
3. **Redis is down. Do you let requests through?**
   Decide per endpoint. For general traffic, fail open but keep a local limit as a safety net. For login attempts or paid calls, fail closed or use a strict local limit.
4. **Why use a monotonic clock?**
   Wall-clock time can jump when it is corrected. A jump back could block a client for a long time, and a jump forward would hand out free tokens. A monotonic clock never goes back, but it only makes sense within one machine.
