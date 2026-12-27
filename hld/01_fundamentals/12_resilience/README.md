# Resilience: Timeouts, Retries, Circuit Breakers and Backpressure

## In one minute
In a large system something is always failing. Resilience means a small failure **stays small**. The usual danger is not a dead service but a **slow** one: callers wait, run out of threads, and fail too.

**Picture it**: a post office with five clerks. Customs takes ages to answer the phone. Soon all five clerks are waiting on the line, and even people who only want a stamp are stuck. The cure: hang up after a minute (timeout), let at most two clerks call customs (bulkhead), and if it keeps failing, stop calling for a while (circuit breaker).

**Where the picture stops**: A clerk who calls again does little harm. Thousands of programs that all retry at once can keep a weak service down, so retries need a limit, growing waits and some randomness.

## How it works
| Tool | What it does | Key setting |
|---|---|---|
| Timeout | Stop waiting | A little above the normal slow case, such as the 99.9th percentile |
| Deadline | Passes the remaining time to the next service | Stops work nobody waits for |
| Retry | Try again after a short failure | Few attempts, growing delay, random jitter |
| Circuit breaker | Stop calling a service that keeps failing | Failure rate, pause length |
| Bulkhead | A separate pool for each dependency | One slow service cannot use every thread |
| Load shedding | Reject extra work early | Reject before doing expensive steps |
| Backpressure | Tell the sender to slow down | Bounded queues |
| Fallback | A simpler answer | Cached or default data |

**Circuit breaker states**: *closed* (normal) → too many failures → *open* (fail at once) → after a pause → *half-open* (a few test calls) → closed again, or open again.

**Retry delay with full jitter**: `sleep = random(0, min(cap, base × 2^attempt))`. Without randomness, all clients return at the same moment.

**Retries multiply**: three layers each making 3 attempts can turn 1 request into 27. Retry in one layer, and set a **retry budget**, for example at most 10% extra traffic.

Practice in code: [LLM Gateway](../../../ai_ml/lld/03_llm_gateway/README.md) has a circuit breaker, retries and fallback.

## Use cases
| Case | Tools | Why |
|---|---|---|
| Recommendations on a product page | Short timeout, fallback to popular items | The page must load without them |
| Payment provider | Timeout, idempotent retry, breaker | Must not charge twice |
| Flash sale | Load shedding, waiting room | Demand is far above capacity |
| Image processing workers | Bounded queue | Work can wait, memory cannot grow forever |

## When not to use it
- **Do not retry** errors such as `400` or `403`, or unsafe requests without an idempotency key.
- **No fallback that hides danger**: "assume the fraud check passed" needs a business decision.
- **No circuit breaker for one local call** that is already fast to fail.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Short timeout | Frees resources quickly | Cuts off some requests that would have worked |
| More retries | Survives short failures | Extra load at the worst time |
| Large queue | Absorbs bursts | Requests wait so long that users have left |

## What goes wrong
- **Retry storm**: a service recovers and is knocked down by retries. Fix: jitter, budgets, breakers.
- **Timeouts in the wrong order**: the caller waits 1 s while its service waits 5 s, so work continues for nobody. Fix: pass the deadline along.
- **Metastable failure**: overload continues after the original cause is gone, kept alive by retries. Fix: shed load until it recovers.
- **Fallback never tested**: it fails when needed. Fix: use it regularly, and practise failures.

## Interview questions
1. **A dependency became slow and your service died. Why?** Threads were all waiting for it. Add a timeout, a separate pool and a breaker.
2. **How do you choose a timeout?** From measured latency: slightly above the slow-but-normal case, and within the caller's own deadline.
3. **Why jitter?** Clients that failed together would retry together. Random delays spread them out.
4. **Circuit breaker or rate limiter?** A breaker protects the caller from a failing service. A rate limiter protects a service from too many calls.
5. **What do you shed first under overload?** The least valuable work: background jobs, then optional features. Keep checkout and login.
6. **Is a longer queue a fix for overload?** No. If work arrives faster than it is done, the queue only delays the failure. Keep it short and reject early.
