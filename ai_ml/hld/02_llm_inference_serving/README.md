# System Design: LLM Inference Serving
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Serve a 70B-parameter open-weights chat model to internal teams with streaming output. Peak is 500 requests/sec."

## Try it first (45 min)
1. Which runs out first: GPU compute or GPU memory? Show the arithmetic.
2. Why does static batching waste GPUs when outputs differ in length?
3. Why is round-robin a poor load balancer here?
4. Autoscaling takes minutes. What protects you during a spike?

Then compare with [design.md](./design.md). Related LLD: [Dynamic Batcher](../../lld/02_inference_batcher/README.md).
