# System Design: Distributed Job & Cron Scheduler
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Design a distributed scheduler that runs 100 million one-off and recurring cron jobs per day with at-least-once delivery, retries, and lease recovery."

## Try it first (45 min)
1. Why does polling a single SQL table with `SELECT ... WHERE run_at <= NOW()` break at 30,000 jobs/s on the hour?
2. How do leases and fencing tokens prevent split-brain when a worker pauses (GC/network partition) and comes back?
3. How do you ensure a recurring cron job (`0 * * * *`) generates exactly one run per scheduled slot?
4. What happens during a 10-minute scheduler outage (misfire policies)?

Then compare with [design.md](./design.md).
