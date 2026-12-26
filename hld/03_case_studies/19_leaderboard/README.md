# System Design: Real-Time Gaming Leaderboard
**Difficulty**: `SDE-II / SDE-III`

## Prompt
> "Design a real-time leaderboard for 50 million players supporting live score updates, top-100 queries, and a player's exact rank and surrounding neighbors."

## Try it first (45 min)
1. Why is `SELECT ... ORDER BY score DESC` in SQL too slow, and how does a Redis Sorted Set achieve `O(log N)` updates and ranks?
2. How do you break ties fairly ("whoever reached the score first ranks higher") without overflowing IEEE-754 53-bit precision?
3. How do you prevent duplicate match-result retries from double-counting a player's points?
4. When a single Redis shard is no longer enough (500M players), how do you shard a global leaderboard?

Then compare with [design.md](./design.md).
