# System Design: Maps and Navigation (Google Maps)
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Design a map service that shows maps, finds the fastest route using live traffic, predicts the arrival time and guides drivers, for 100 million daily users."

## Try it first (45 min)
1. Why is running Dijkstra on the whole road graph too slow, and what can you prepare in advance?
2. Traffic changes every minute. How do you use it without preparing everything again?
3. How do you turn noisy GPS points into speeds per road?
4. How do you serve map images to millions of phones cheaply, and what happens in a tunnel with no signal?

Then compare with [design.md](./design.md).
