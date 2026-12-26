# System Design: LLM Chat Assistant
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Build a chat assistant used by 10 million people a day, with history and streaming answers."

## Try it first (45 min)
1. What happens when the conversation is longer than the context window?
2. The connection drops mid-answer. What now?
3. How many GPUs, roughly?
4. How do you stop one user using all the capacity?

Then compare with [design.md](./design.md). Related: [LLM basics](../00_fundamentals/llm_basics.md), [LLM serving](../02_llm_inference_serving/design.md).
