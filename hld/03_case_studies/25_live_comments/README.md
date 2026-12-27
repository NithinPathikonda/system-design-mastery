# System Design: Real-Time Live Video Comments (YouTube Live / Twitch Chat)
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Design a real-time live comment system supporting 10 million concurrent viewers across 50,000 live streams, including single mega-streams with 1 million concurrent viewers and 1,000 comments per second."

## Try it first (45 min)
1. What breaks if you try to fan out 1,000 comments/s directly to 1,000,000 concurrent viewers, and how do hierarchical fan-out, batching, and sampling reduce egress by 100×?
2. Should viewers receive live comments over Server-Sent Events (SSE), WebSockets, or long polling—and how do you handle posting new comments?
3. How do you enforce slow mode, remove toxic comments after they are already on viewers' screens, and make sure authors always see their own comment even under sampling?
4. What happens when an edge gateway holding 100,000 viewers crashes, and how do you avoid live chat spoiling a goal 8 seconds before the HLS video stream shows it?

Then compare with [design.md](./design.md).
