# AI/ML System Design Fundamentals

Read this before the case studies. It covers what is *different* from classic HLD; sharding, caching and queues still apply.

## 1. How an ML design round differs

| Classic HLD | AI/ML HLD |
| :--- | :--- |
| Output is correct or a bug | Output is probabilistic; you need metrics and thresholds |
| Failure is loud (5xx) | Failure is often silent (quality drifts, HTTP is still 200) |
| Code defines behaviour | Code + data + model weights define behaviour; version all three |
| CPU and I/O are cheap | GPU time or tokens usually dominate cost |

### 45-minute plan
| Time | Step | What to say |
| :--- | :--- | :--- |
| 0–5 | Frame it | Business goal → ML objective → what the label is. Ask whether ML is needed at all; name a rule-based baseline |
| 5–10 | Metrics and scale | Offline metric, online metric, guardrails, QPS, latency budget |
| 10–18 | Data | Sources, labels, label delay, leakage, features |
| 18–33 | Architecture | Offline path (train) and online path (serve), drawn separately |
| 33–42 | Deep dives | Two bottlenecks you choose |
| 42–45 | Operate | Rollout, monitoring, retraining, rollback |

## 2. Metrics
| Problem | Offline | Watch out |
| :--- | :--- | :--- |
| Rare-event classification | PR-AUC, recall at fixed precision | Accuracy is meaningless at 0.1% positives |
| Ranking | NDCG@k, recall@k | Offline gains often do not transfer online; A/B test |
| Probabilities used in decisions | Log loss, calibration error | A model can rank well and still be badly calibrated |
| Retrieval for RAG | Recall@k, MRR | Measure separately from answer quality |
| LLM output | Rubric or LLM-judge score, task success | Check the judge against human labels |

Always pair an **online goal metric** with **guardrails** (latency, cost, complaints).

## 3. Training-serving skew and leakage
- **Skew**: the same feature is computed differently offline and online. Fix: one definition with two stores, or log the features used at serving time and train on those.
- **Leakage**: training sees information that was not available at prediction time. Fix: point-in-time joins, and split by time rather than randomly.
- Practice: [Feature Store LLD](../../lld/04_feature_store/README.md).

## 4. Drift
| Type | Changes | Detect with |
| :--- | :--- | :--- |
| Data drift | Inputs `P(x)` | PSI or KS test per feature |
| Concept drift | Relationship `P(y\|x)` | Metric on fresh labels |
| Label delay | Truth arrives late (chargebacks take weeks) | Proxy labels, prediction distribution |

Data drift does not always hurt quality. Alert on it, but retrain based on metrics.

## 5. Safe rollout
1. **Offline eval** on a time-based holdout and on important slices.
2. **Shadow**: the new model scores live traffic, results are only logged.
3. **Canary**: 1% → 5% → 25%, with automatic rollback on guardrails.
4. **A/B test**: assign by a stable user hash and fix the sample size up front.

Rollback must be a pointer change in the model registry, not a redeploy.

## 6. Vector search
| Index | Idea | Choose when |
| :--- | :--- | :--- |
| Flat | Scan everything | Under ~100k vectors, or as ground truth |
| IVF | Cluster, then probe a few clusters | Memory matters, data is fairly stable |
| HNSW | Layered proximity graph | Low latency and high recall; RAM is affordable |
| PQ (combined with the above) | Compress vectors to short codes | Very large sets; re-rank with full vectors |

Practice: [Vector Index LLD](../../lld/01_vector_index/README.md).

## 7. LLM serving in one page
- **Prefill** processes the prompt in parallel and is compute-bound. It drives **TTFT** (time to first token).
- **Decode** emits one token at a time and is memory-bandwidth-bound. It drives **ITL** (inter-token latency).
- The **KV cache** keeps attention state per token, so decode does not redo the prompt. It is what limits concurrency on a GPU.
- `KV bytes per token = 2 × layers × kv_heads × head_dim × bytes_per_value`

## 8. RAG, fine-tuning or prompting?
| Need | Reach for |
| :--- | :--- |
| Behaviour change describable in words | Prompt, few-shot examples |
| Private or frequently changing facts, citations | RAG |
| Consistent style or format, or a smaller cheaper model | Fine-tuning (often LoRA) |

Fine-tuning is a poor way to add facts: updating or deleting one means retraining, and there are no citations.
