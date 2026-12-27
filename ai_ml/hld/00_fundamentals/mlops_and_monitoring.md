# MLOps and Model Monitoring

## In one minute
A model can keep returning `200 OK` while getting steadily worse. MLOps makes models **reproducible** (code, data, features, prompts, and weights versioned together), **safe to release** (offline gates → shadow → canary → instant rollback), and **observable** in production—catching silent data breaks, drift, and cost spikes long before delayed ground-truth labels arrive.

## How it works
```text
data → features (point-in-time) → train → offline gate → registry → shadow → canary → full
                                    ↑                                                   │
                                    └───────── drift, SLOs, delayed labels ─────────────┘
```

### Three silent failure classes
| Problem | Meaning | How you detect it |
|---|---|---|
| **Data (covariate) drift** | Input distribution $P(X)$ shifts (e.g., new user segment or traffic mix) | PSI on binned features, KS test on continuous features, null/schema checks, embedding/token-length shifts for LLMs |
| **Concept drift** | Relationship $P(Y \mid X)$ changes (e.g., fraudsters change tactics) | Quality drops once delayed labels arrive; proxy KPIs (chargebacks, escalations, user retries) move first |
| **Training-serving skew** | Online feature computation differs from offline training (or leaks future data) | Log exact online feature vectors at inference time and compare against offline recomputation |

**Population Stability Index (PSI)**: `PSI = Σ (actual − expected) × ln(actual ÷ expected)` over buckets (with small smoothing $\epsilon$ to avoid $\ln 0$). *Example*: if one bucket shifts from *0.20* expected to *0.30* actual, that bucket contributes `(0.30 − 0.20) × ln(0.30 ÷ 0.20) = 0.10 × 0.4055 ≈ 0.041`. Common rule of thumb: `< 0.1` stable, `0.1–0.25` watch closely, `> 0.25` investigate.

### Safe deployment & rollback ladder
1. **Immutable registry bundle**: store model artifact (or prompt + model ID), training dataset snapshot hash, code commit, feature schema, and eval report under one immutable version.
2. **Shadow deployment**: fork a slice of live requests to the new model without returning its answer to users. Compares latency, error rate, and prediction deltas with zero user harm—must disable any external write side effects (tool calls, charges) in shadow mode.
3. **Canary & automated rollback**: route *1% → 5% → 25% → 100%* of traffic while watching guardrails (P99 latency, error rate, refusal rate, cost/request, business conversion). Keep the previous version warm in GPU/RAM so rollback is an atomic routing pointer flip, not a 10-minute cold reload.

### What to monitor for LLMs vs. classic ML
- **Classic ML**: feature null/zero rates, feature PSI/KS, prediction score percentiles (when labels lag *30–60 days*), calibration error, and slice performance (by country, device, tier).
- **LLM / Agent systems (LLMOps)**: end-to-end distributed traces per request (prompt template version, retrieved chunk IDs, tool calls and retries), TTFT, inter-token latency, prompt cache hit rate, token spend per tenant, structured-output parse failures, refusal/guardrail trigger rate, and GPU **KV-cache utilization + request queue wait** (the GPU % from `nvidia-smi` only says that something was running, not how full the server is).

Code: [Model Registry](../../lld/06_model_registry/README.md), [Feature Store](../../lld/04_feature_store/README.md), [DAG Runner](../../lld/07_ml_pipeline_dag/README.md), [Drift Detector](../../lld/14_drift_detector/README.md).

## Use cases
| Case | Practice | Why |
|---|---|---|
| Real-time fraud detection | Point-in-time feature store + frequent gated retraining + score-drift alerts | Attackers adapt weekly, and chargeback labels arrive 30–60 days late |
| Demand forecasting | Scheduled retraining with backtesting across seasonal folds | Seasons and promotions shift distributions predictably |
| Regulated credit scoring | Full immutable lineage (data snapshot, code, weights, explanation logs) | Audits require reproducing any past decision exactly |
| Production RAG / Agent | Versioned prompt + retriever + model bundles with trace logging and shadow evals | Changing a prompt or chunker can break quality as badly as changing weights |

## When not to use it
- A one-off exploratory notebook or offline analysis needs no serving platform.
- Blindly auto-promoting retrained models without automated quality gates and schema checks: one corrupted upstream table will poison production automatically.
- Shadowing expensive frontier LLM calls on 100% of traffic when *5–10%* sampled shadowing gives the same statistical signal at a fraction of the bill.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Frequent retraining | Adapts quickly to drift | Compute cost, higher risk of deploying a regression |
| Train on logged serving features vs. recomputed offline features | Eliminates training-serving skew automatically | Cannot backfill brand-new features for historical dates |
| Shadow deployment before canary | Zero user risk; proves latency and score stability | Extra serving compute; cannot measure real user reaction |
| Keep previous model warm for instant rollback | Sub-second recovery on bad release | Extra GPU/RAM overhead during rollout windows |
| Batch predictions vs. online serving | Simple, cheap, predictable latency (cache lookup) | Stale for real-time context and new users |

## What goes wrong
- **Upstream schema break fills a feature with zeros or nulls** (`200 OK`, silent accuracy collapse). Fix: enforce pre-training and pre-serving data contracts (null %, min/max, enum membership) and alert on sudden shifts.
- **Label leakage in offline training**: joining a transaction with a user's *current* account status instead of their status *at transaction time* yields fake 99% offline AUC and poor live performance. Fix: point-in-time (`AS OF`) feature joins.
- **Delayed labels hide concept drift** for weeks. Fix: monitor input/score distributions, proxy signals (user edits, retries, manual escalations), and human-sampled audits in the interim.
- **Selection bias / feedback loop**: the model never learns whether blocked transactions or unshown recommendations were actually good. Fix: reserve a small randomized control/exploration slice (*1–2%*) where safe.
- **Unbounded LLM cost spike** from a buggy agent loop or prompt change. Fix: per-tenant token/dollar rate limits, max step caps, and real-time spend alerts.
- **Cannot reproduce last month's production model**. Fix: immutable registry records linking exact data snapshot, code commit, config, prompt template, and eval metrics.

## Interview questions
1. **How do you detect model degradation when ground-truth labels take 30 days to arrive?** Watch three layers: data health (null rates, schema violations), distribution shifts (input PSI/KS and predicted score percentiles), and fast proxy metrics (user retries, edits, escalations, human-audited daily samples).
2. **How do you eliminate training-serving skew in a real-time ML system?** Either run a single shared feature transformation definition in both batch and online paths via a feature store, or log the exact feature vectors computed during serving and train future models directly on those logged snapshots (using point-in-time joins for labels).
3. **Why is raw GPU utilization a misleading alert metric for LLM serving?** The common `nvidia-smi` number is only the [share of time in which at least one kernel was running](https://docs.nvidia.com/deploy/nvml-api/structnvmlUtilization__t.html). It can read close to 100% with plenty of room left, and it says nothing about a full KV cache or a growing queue. Alert on TTFT, tokens/s, KV-cache memory pressure, and queue wait time instead.
4. **What are the risks of shadow deployments, and how do you mitigate them?** Shadow traffic doubles compute/API cost and can trigger duplicate side effects (sending emails, mutating DBs, charging cards) if downstream tools are not stubbed or marked dry-run. Sample shadow traffic (e.g., *5–10%*) and disable all write side effects.
5. **When should retraining be triggered automatically vs. gated by a human?** Trigger training automatically on schedule or confirmed drift, and run automated data-validation and offline-eval gates—but gate promotion to production (or auto-promote only through a canary with strict automated rollback) so corrupted upstream data cannot take over silently.
6. **How do you break a feedback loop in a fraud or ranking model?** Maintain a small, controlled randomized exploration or holdout slice (e.g., *1–2%* of borderline cases sent to human review or alternate ranking) so future training data includes unbiased counter-examples.
7. **What must a Model Registry record for an LLM application compared to a classic ML model?** In addition to weights/version, data snapshot, code commit, and eval scores, record the exact prompt template version, system instructions, tool schemas, retrieval index/embedding model version, and decoding parameters (`temperature`, `max_tokens`), because changing any one of them changes production behaviour.
