# Capacity Planning

## In one minute
[Estimation](../08_estimation/README.md) sizes a system that does not exist yet. **Capacity planning** keeps a *running* one ahead of its growth. You need four things: what limits it, how much one server can really do, how fast demand grows, and how long it takes to add more. Then you act **before** the limit, not at it.

## How it works
1. **Find the first limit.** CPU, memory, disk, network, database connections, a third-party quota: one of them runs out first. Adding anything else does not help.
2. **Measure one server** with a load test that looks like real traffic. Its capacity is the highest load that still meets the latency target, not the load at which it dies.
3. **Forecast demand** from history, plus known events such as a sale.
4. **Add room** for failures, sudden peaks and slow start-up.
5. **Set a trigger** early enough: time to the limit must be longer than the time needed to add capacity.

```mermaid
flowchart LR
    M[Measure load and limits] --> F[Forecast growth and events]
    F --> C{Enough room, even with one zone down?}
    C -->|yes| M
    C -->|no| D{Cheaper to use less or to add more?}
    D -->|use less| O[Cache, fix queries, delete old data]
    D -->|add more| A[Add servers, shards or quota]
    O --> T[Load test again]
    A --> T
    T --> M
```

### Why not run at 95%?
Waiting time explodes near the limit. In the simplest queue model (random arrivals, one worker), average time = `work time ÷ (1 − load)`:

| Load | Time for 10 ms of work |
|---|---|
| 50% | 20 ms |
| 80% | 50 ms |
| 90% | 100 ms |
| 95% | 200 ms |

Real systems with many workers do better than this table, but the shape is the same.

### Worked example
*Peak today is 6,000 requests/s. It grows 5% a month. One server handles 500/s within the latency target, and we plan for 60% load. We run in 3 zones and must survive losing one.*

| Step | Calculation | Result |
|---|---|---|
| Peak in 12 months | 6,000 × 1.05¹² = 6,000 × 1.796 | ~10,800/s |
| Planned load per server | 500 × 0.6 | 300/s |
| Servers needed | 10,800 ÷ 300 | 36 |
| Per zone, if only 2 zones are left | 36 ÷ 2 | 18 |
| Total in 3 zones | 18 × 3 | **54** |
| Database connections | 54 × *pool of 20* | 1,080 |

The last row matters: the servers may be fine while the **database** cannot accept 1,080 connections. A connection pooler or smaller pools must be part of the plan.

**Time to the limit.** *A disk holds 4 TB, 3 TB are used, and it grows 50 GB a week.* That leaves 1,000 ÷ 50 = 20 weeks. If moving to a new shard takes 12 weeks, start within 8 weeks, not when the 90% alert rings.

## Use cases
| Case | What to plan | Why |
|---|---|---|
| Big sale on a known date | Load test at the expected peak, add servers before, freeze risky changes | Autoscaling reacts too slowly to a jump in seconds |
| Steady growth | Monthly forecast with a trigger | Boring and cheap |
| Database close to one machine's limit | Months of work: archive, replicas, then shards | It cannot be scaled in minutes |
| LLM feature on GPUs or an outside API | Tokens per minute, quotas, a fallback model | Quota and GPUs can take weeks to get |
| Marketing sends 10M push messages | Spread the sending over time | You can shape demand, not only supply |

## When not to use it
- **Small, stateless services in the cloud**: autoscaling with a sensible maximum is enough.
- **A product before launch**: there is no history. Estimate, make scaling easy, and measure in the first weeks.
- **Long-range exact forecasts**: a 3-year number is mostly guesswork. Plan months, and review often.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Large reserve | Survives surprises | Idle machines every day |
| Autoscaling | Pay for what you use | Slow for sudden jumps, and useless for a database limit |
| Adding hardware | Quick | Hides waste, and the bill stays |
| Making code cheaper | Lasting saving | Engineer time, and the result is uncertain |
| Refusing extra load (shedding) | Most users stay happy | Some users get an error |

## What goes wrong
- **Planning with averages.** The system dies at the evening peak. Fix: use the highest few minutes of the busiest days.
- **Testing with unreal traffic.** The same 10 products are always in the cache. Fix: use the real mix of keys, sizes and reads and writes.
- **Forgetting the empty cache.** *With 10,000 reads/s and a 95% hit rate, the database sees 500/s. After a cache restart it sees 10,000/s, 20 times more.* Fix: plan for it: warm the cache, limit database calls, combine equal requests.
- **Autoscaling moves the limit.** Twice the app servers means twice the database connections. Fix: set a maximum that the next layer can take.
- **Retries during trouble** multiply the load just when capacity is lowest. Fix: retry limits, and drop low-priority work first.
- **Quotas nobody knew about**: cloud limits, IP addresses, open files, a partner's rate limit. Fix: keep a list with current use.

## Interview questions
1. **Traffic will be 10 times higher in a year. What do you do?** Find what breaks first at 2, 5 and 10 times. Stateless servers just need more copies. Data needs a plan now: caching, replicas, then sharding.
2. **How do you find the capacity of one server?** Raise real-looking load step by step, and note where latency passes the target. Watch which resource is full at that point.
3. **How much room do you keep?** Enough to lose a zone at peak. With 3 equal zones, each must stay below 2/3, about 66%, or the other two cannot take over.
4. **CPU is at 40% but latency is bad. Why?** Something else is the limit: a lock, a connection pool, disk, or a slow dependency. More CPU will not help.
5. **Autoscaling is on. Why plan at all?** It cannot create database capacity, quotas or GPUs, and new servers need time to start.
6. **How do you prepare for a sale?** Forecast with the business team, test above that number, add capacity early, prepare switches for optional features, and use a waiting room for the rest.
7. **What do you do when you cannot add capacity in time?** Reduce demand: cache more, delay background jobs, limit heavy users, switch off optional features, queue the rest.

Related: [resilience](../12_resilience/README.md), [observability and SLOs](../16_observability_and_slo/README.md), [cost](../20_incidents_privacy_and_cost/README.md).
