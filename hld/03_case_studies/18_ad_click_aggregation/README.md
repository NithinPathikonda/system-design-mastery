# System Design: Real-Time Ad Click Event Aggregation
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Design an ad click aggregation pipeline handling 1 billion clicks per day, powering real-time advertiser dashboards, top-K campaigns, and exact billing reconciliation."

## Try it first (45 min)
1. Why must windowing use **event time** with watermarks instead of processing time?
2. How do you deduplicate duplicate clicks (network retries and bot double-clicks) at 58,000 events/s?
3. How do you avoid hot partitions when one Super Bowl ad receives 20% of all clicks?
4. Why keep a batch reconciliation job alongside a streaming aggregator for billing?

Then compare with [design.md](./design.md).
