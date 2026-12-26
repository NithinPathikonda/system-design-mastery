# System Design: AI Agent Platform
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Let teams build agents that call tools and run for up to an hour, safely and with a full audit trail."

## Try it first (45 min)
1. A worker dies after sending an email but before saving that fact. What happens on resume?
2. Whose permissions does the agent use?
3. How does a run wait two hours for approval without holding a worker?
4. How do you know a new prompt version is better?

## Starting numbers
- 200k runs/day, ~15 model calls per run, ~3k input tokens per call
- 1% of runs last longer than 10 minutes

## Deep dives `design.md` must cover
- Durable execution: resume after a crash without repeating side effects
- Sandboxing for generated code, with network limits
- Tool permissions act on behalf of the user, with human approval for risky actions
- Prompt injection through tool output
- Context growth: summarizing, memory, and prefix caching
- Cost and step limits, tracing, and evaluation

## Solution
Compare your design with [design.md](./design.md). Related LLD: [Agent Tool Executor](../../lld/05_agent_executor/README.md), [LLM Eval Harness](../../lld/08_llm_eval_harness/README.md).
