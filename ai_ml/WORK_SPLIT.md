# Work Split: Claude and Antigravity

> **Finished.** This page records how the first 15 AI/ML topics were shared and checked. The "definition of done" still applies to new topics. For the later work, see the [milestones](../MILESTONES.md).

Each tool owns whole folders, so the two never edit the same file.

| Owner | HLD | LLD | Status |
|---|---|---|---|
| **Claude** | 00 Fundamentals, 01 RAG, 02 LLM Serving, 03 Recommendations | 01 Vector Index, 02 Batcher, 03 LLM Gateway, 04 Feature Store | ✅ Done |
| **Claude** | Shared files: `index.html`, root `README.md`, `ROADMAP.md`, briefs for all topics | | ✅ Done |
| **Antigravity** | 04 Agent Platform, 05 Fraud Detection, 06 Training Platform | 05 Agent Executor, 06 Model Registry, 07 DAG Runner, 08 Eval Harness | ✅ Done, reviewed by Claude |

## Rules
1. Only create or edit files in folders you own. The one shared file is `ai_ml/README.md`: change only the 📝 on your own rows.
2. Antigravity works on the branch `antigravity/ai-ml`, started from the branch that contains this file.
3. One commit per topic.
4. After Antigravity finishes, ask Claude to review the branch. A second model catches different mistakes.

## Definition of done
**LLD `solution.py`**
- Python 3.15, standard library only, no network calls, no API keys.
- Meets every item in the folder's README sections 1, 2 and 4.
- Type hints, frozen dataclasses for value objects, domain-specific exceptions.
- The `__main__` block uses `assert`, finishes in a few seconds, and passes 3 times in a row.

**HLD `design.md`**
- Same six sections as [the RAG design](./hld/01_rag_platform/design.md), with a Mermaid diagram.
- Estimates show their arithmetic, and assumptions are marked in *italics*.
- Covers every deep dive in the folder's README, plus a failure-mode table.
- No invented benchmarks or statistics.

## Prompt to paste into Antigravity
```text
Read ai_ml/WORK_SPLIT.md and ai_ml/README.md, then follow the rules there.
Create the branch antigravity/ai-ml from the current branch.

You own these folders only:
- ai_ml/lld/05_agent_executor, 06_model_registry, 07_ml_pipeline_dag, 08_llm_eval_harness
- ai_ml/hld/04_agent_platform, 05_fraud_detection, 06_training_platform

For each LLD folder, write solution.py that meets its README.
Match the style of ai_ml/lld/03_llm_gateway/solution.py.
For each HLD folder, write design.md that meets its README.
Match the structure of ai_ml/hld/01_rag_platform/design.md.

Run each solution.py three times and show me the output.
When a topic is done, replace the Status section in its README with a link to the
new file, and change its row in ai_ml/README.md from 📝 to a ✅ link.
Do one topic at a time, with one commit per topic. Do not edit any other file.
```
