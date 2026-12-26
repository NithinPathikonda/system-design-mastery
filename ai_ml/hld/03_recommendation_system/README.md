# System Design: Personalized Feed Recommendations
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Design the home feed of a short-video app: 100M daily users, 100M videos, 20 videos per page."

## Try it first (45 min)
1. You cannot score 100M videos per request. What is the funnel?
2. What do you optimize, and what goes wrong if it is only clicks?
3. How does a video uploaded one minute ago get shown?
4. Offline NDCG went up but the A/B test is flat. Give three reasons.

Then compare with [design.md](./design.md). Related LLD: [Feature Store](../../lld/04_feature_store/README.md), [Vector Index](../../lld/01_vector_index/README.md).
