# 🤖 AI/ML System Design Track (HLD + LLD)

System design and machine coding specifically for AI and ML systems. Finish the core [LLD](../lld/) and [HLD](../hld/) basics first; this track builds on them.

**Status**: ✅ complete · 📝 brief ready, solution pending

## 🏛️ HLD
Start with **[AI/ML Design Fundamentals](./hld/00_fundamentals/README.md)** ✅

Guides: [Classic ML Basics](./hld/00_fundamentals/classic_ml_basics.md) · [LLM Basics](./hld/00_fundamentals/llm_basics.md) · [Embeddings & Vector Search](./hld/00_fundamentals/embeddings_and_search.md) · [Evaluating ML & LLM Systems](./hld/00_fundamentals/evaluation.md) · [LLM Application Security](./hld/00_fundamentals/llm_security.md) · [Prompting, RAG & Fine-Tuning](./hld/00_fundamentals/fine_tuning.md) · [MLOps & Monitoring](./hld/00_fundamentals/mlops_and_monitoring.md) · [Agents & MCP](./hld/00_fundamentals/agents_and_mcp.md) · [Reasoning & Multimodal](./hld/00_fundamentals/reasoning_and_multimodal.md)

| # | System | Focus | Brief | Design |
|---|---|---|---|---|
| 01 | Enterprise RAG Platform | Permissions, hybrid search, evaluation | [README](./hld/01_rag_platform/README.md) | ✅ [design.md](./hld/01_rag_platform/design.md) |
| 02 | LLM Inference Serving | KV cache, continuous batching, routing | [README](./hld/02_llm_inference_serving/README.md) | ✅ [design.md](./hld/02_llm_inference_serving/design.md) |
| 03 | Feed Recommendations | Retrieval → ranking funnel, bias, cold start | [README](./hld/03_recommendation_system/README.md) | ✅ [design.md](./hld/03_recommendation_system/design.md) |
| 04 | AI Agent Platform | Durable runs, sandboxing, approvals | [README](./hld/04_agent_platform/README.md) | ✅ [design.md](./hld/04_agent_platform/design.md) |
| 05 | Real-Time Fraud Detection | Streaming features, delayed labels | [README](./hld/05_fraud_detection/README.md) | ✅ [design.md](./hld/05_fraud_detection/design.md) |
| 06 | Training Platform | Gang scheduling, checkpoints | [README](./hld/06_training_platform/README.md) | ✅ [design.md](./hld/06_training_platform/design.md) |
| 07 | LLM Chat Assistant | Context window, streaming, GPU capacity | [README](./hld/07_chat_assistant/README.md) | ✅ [design.md](./hld/07_chat_assistant/design.md) |
| 08 | Semantic Product Search | Two-tower retrieval, hybrid, filters | [README](./hld/08_semantic_search/README.md) | ✅ [design.md](./hld/08_semantic_search/design.md) |
| 09 | Ad Click Prediction | Calibration, delayed labels, exploration | [README](./hld/09_ads_click_prediction/README.md) | ✅ [design.md](./hld/09_ads_click_prediction/design.md) |
| 10 | Content Moderation | Cascade, base rates, human review | [README](./hld/10_content_moderation/README.md) | ✅ [design.md](./hld/10_content_moderation/design.md) |
| 11 | AI Coding Assistant | Context selection, latency, privacy | [README](./hld/11_coding_assistant/README.md) | ✅ [design.md](./hld/11_coding_assistant/design.md) |
| 12 | Image Generation Service | GPU queues, fairness, safety | [README](./hld/12_image_generation/README.md) | ✅ [design.md](./hld/12_image_generation/design.md) |

## 📐 LLD (Python, standard library only)

| # | Problem | Focus | Brief | Solution |
|---|---|---|---|---|
| 01 | Vector Index (HNSW) | Graph search, recall, filters | [README](./lld/01_vector_index/README.md) | ✅ [solution.py](./lld/01_vector_index/solution.py) |
| 02 | Dynamic Batching Server | Condition variables, backpressure | [README](./lld/02_inference_batcher/README.md) | ✅ [solution.py](./lld/02_inference_batcher/solution.py) |
| 03 | LLM Gateway | Circuit breaker, budgets, fallback | [README](./lld/03_llm_gateway/README.md) | ✅ [solution.py](./lld/03_llm_gateway/solution.py) |
| 04 | Feature Store | Point-in-time joins, no skew | [README](./lld/04_feature_store/README.md) | ✅ [solution.py](./lld/04_feature_store/solution.py) |
| 05 | Agent Tool Executor | Tool registry, limits, approvals | [README](./lld/05_agent_executor/README.md) | ✅ [solution.py](./lld/05_agent_executor/solution.py) |
| 06 | Model Registry & Canary | Lifecycle, stable traffic split | [README](./lld/06_model_registry/README.md) | ✅ [solution.py](./lld/06_model_registry/solution.py) |
| 07 | ML Pipeline DAG Runner | Parallel steps, caching | [README](./lld/07_ml_pipeline_dag/README.md) | ✅ [solution.py](./lld/07_ml_pipeline_dag/solution.py) |
| 08 | LLM Eval Harness | Scorers, regression gate | [README](./lld/08_llm_eval_harness/README.md) | ✅ [solution.py](./lld/08_llm_eval_harness/solution.py) |
| 09 | RAG Pipeline | Hybrid search, citations, permissions | [README](./lld/09_rag_pipeline/README.md) | ✅ [solution.py](./lld/09_rag_pipeline/solution.py) |
| 10 | Semantic Cache | Similarity, single-flight, isolation | [README](./lld/10_semantic_cache/README.md) | ✅ [solution.py](./lld/10_semantic_cache/solution.py) |
| 11 | Conversation Memory | Token budget, summarisation | [README](./lld/11_conversation_memory/README.md) | ✅ [solution.py](./lld/11_conversation_memory/solution.py) |
| 12 | LLM Token Rate Limiter | Reserve and settle tokens | [README](./lld/12_token_rate_limiter/README.md) | ✅ [solution.py](./lld/12_token_rate_limiter/solution.py) |
| 13 | Continuous Batching Scheduler | KV memory, preemption | [README](./lld/13_continuous_batching_scheduler/README.md) | ✅ [solution.py](./lld/13_continuous_batching_scheduler/solution.py) |
| 14 | Drift Detector | PSI, KS test, alerts | [README](./lld/14_drift_detector/README.md) | ✅ [solution.py](./lld/14_drift_detector/solution.py) |
| 15 | Experiment Assignment | Hashing, layers, exposure | [README](./lld/15_experiment_assignment/README.md) | ✅ [solution.py](./lld/15_experiment_assignment/solution.py) |
| 16 | Prompt Registry | Versions, eval gate, rollback | [README](./lld/16_prompt_registry/README.md) | ✅ [solution.py](./lld/16_prompt_registry/solution.py) |

## 🗓️ Suggested 4-week order
| Week | HLD | LLD |
|---|---|---|
| 1 | Fundamentals, RAG | Vector Index |
| 2 | LLM Serving | Dynamic Batcher, LLM Gateway |
| 3 | Recommendations, Fraud | Feature Store, Model Registry |
| 4 | Agent Platform, Training Platform | Agent Executor, DAG Runner, Eval Harness |

Run every finished solution's self-check:
```bash
for f in ai_ml/lld/*/solution.py; do python3 "$f" || echo "FAILED: $f"; done
```

How the first topics were shared between Claude and Antigravity, and the standard for new ones: [WORK_SPLIT.md](./WORK_SPLIT.md).
