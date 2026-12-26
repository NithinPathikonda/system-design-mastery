# System Design: Enterprise RAG Platform
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Employees ask questions in chat and get answers with citations from 10M company documents. Users must never see content they lack permission for."

## Try it first (45 min)
1. How does a permission change reach the index, and how fast?
2. What happens when retrieval finds nothing useful?
3. How do you change the embedding model with no downtime?
4. An answer is wrong. How do you tell whether retrieval or generation failed?

Then compare with [design.md](./design.md). Related LLD: [Vector Index](../../lld/01_vector_index/README.md), [LLM Gateway](../../lld/03_llm_gateway/README.md).
