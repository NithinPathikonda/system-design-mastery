# Distributed Rate Limiter

## In one minute
Limit how many requests a user, key or IP address may make in a period, **across all servers**. Counters live in a shared fast store, and check-and-update must be **atomic**, or parallel requests slip past the limit.

## How it works
| Algorithm | Idea | Weakness |
|---|---|---|
| Fixed window | Count per minute | Up to twice the limit around the boundary |
| Sliding log | Store each request time | Exact, but memory grows with the limit |
| Sliding counter | Current count + weighted previous count | A close estimate; little memory |
| Token bucket | Tokens refill steadily, each request takes one | Allows bursts up to the bucket size, often wanted |
| Leaky bucket | Requests leave at a steady rate | Smooth output, but adds waiting |

**Sliding counter example**: limit 100 per minute, 80 in the previous minute, 30 so far, 15 s into this one. Estimate = 30 + 80 × (45 ÷ 60) = 90, so allow.

**Token bucket in Redis.** The whole script runs atomically, and Redis's own clock avoids differences between servers.
```lua
-- KEYS[1]=bucket  ARGV: capacity, refill per second, cost
local capacity, rate, cost = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
local saved = redis.call('HMGET', KEYS[1], 'tokens', 'at')
local tokens = tonumber(saved[1]) or capacity
local at = tonumber(saved[2]) or now
tokens = math.min(capacity, tokens + math.max(0, now - at) * rate)
local allowed = 0
if tokens >= cost then tokens = tokens - cost; allowed = 1 end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'at', string.format('%.6f', now))
redis.call('EXPIRE', KEYS[1], math.ceil(capacity / rate) + 1)
return allowed
```
**Reply when limited**: status `429` with a `Retry-After` header.

Code version for one process: [Rate limiter](../../../lld/04_machine_coding/03_rate_limiter/README.md).

## Use cases
| Case | Setup | Why |
|---|---|---|
| Public API plans | Token bucket per API key | Customers may burst, but pay for a rate |
| Login attempts | Low limit per account **and** per IP | One attacker uses many addresses |
| SMS codes | Limit per phone number per day | Each message costs money |
| Calling a partner with a fixed quota | Shared limiter on outgoing calls | Your servers share one allowance |

## When not to use it
- **As the only DDoS defence**: traffic already reached you. Use the CDN or network edge as well.
- **To protect one overloaded service**: a limit on work in progress adapts better than a fixed rate.
- **For exact billing**: count from durable records.

## Trade-offs
| Where the count lives | Gain | Cost |
|---|---|---|
| Central store | Accurate | A network call per request |
| Local memory, limit ÷ servers | Very fast | Wrong when traffic is uneven |
| Local, synced every moment | Fast, nearly right | Can go over the limit briefly |

**If the store is down**: *fail open* (allow) for normal APIs; *fail closed* (refuse) or a strict local limit for logins and paid actions.

## What goes wrong
- **Read then write** in two steps: parallel requests see the same count. Fix: an atomic script.
- **Many users behind one office IP** are blocked. Fix: limit by account when logged in.
- **One huge customer makes a hot key**. Fix: give each server a small batch of tokens to spend.
- **Clients retry at once** after `429`. Fix: `Retry-After`, plus random delay in the client.

## Interview questions
1. **Token bucket or sliding window?** Token bucket if bursts are fine. Sliding window if you must hold a limit over any minute.
2. **Why Lua and not `GET` then `SET`?** Two servers could both read "1 left" and both allow. A script runs as one step.
3. **How do you limit across regions?** Give each region a share and adjust it in the background. A global check on each request adds a cross-region trip.
4. **Memory for 10M users?** *At about 100 bytes each* that is 1 GB. Idle buckets expire on their own.
5. **How do you support several limits, such as per second and per day?** Check all in one script, and take tokens only if every limit allows it. In Redis Cluster all those keys must share a hash tag, such as `rl:{user1}:sec` and `rl:{user1}:day`, or the script fails with `CROSSSLOT`.
6. **Where do you place it?** At the gateway for general limits; inside the service for rules that need business knowledge.
