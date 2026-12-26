# System Design: Proximity Service (Yelp / Nearby Places)
**Difficulty**: `SDE-III`

## Prompt
> "Design a read-heavy location search service that finds nearby businesses within a chosen radius (0.5 km to 20 km) across 200 million global places."

## Try it first (45 min)
1. Why is this architecture fundamentally different from Uber's live driver index?
2. Compare Geohash, Quadtree, H3, and PostGIS R-tree (GiST) for static places.
3. Why must a Geohash search query the center cell **plus all 8 neighbors**?
4. How do you handle extreme density skew between Manhattan and rural Nevada?

Then compare with [design.md](./design.md).
