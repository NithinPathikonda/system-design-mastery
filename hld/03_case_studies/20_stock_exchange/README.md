# System Design: Electronic Stock Exchange & Matching Engine
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Design an electronic stock exchange matching limit and market orders with price-time priority, sub-millisecond matching latency, deterministic replay, and zero lost fills."

## Try it first (45 min)
1. Why is the matching engine for a stock symbol **single-threaded** with zero locks instead of multi-threaded?
2. What data structure gives `O(1)` cancel, `O(1)` best bid/ask, and FIFO price-time priority?
3. How do you achieve fault tolerance and exact deterministic recovery without calling a SQL database on the hot path?
4. How do you broadcast real-time market data to thousands of brokers without slowing down matching?

Then compare with [design.md](./design.md).
