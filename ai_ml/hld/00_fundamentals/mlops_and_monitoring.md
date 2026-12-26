# MLOps and Model Monitoring

## In one minute
A model can keep returning `200 OK` while getting steadily worse. MLOps makes models **reproducible** (code, data and parameters versioned), **safe to release** and **watched** in production.

## How it works
```text
data → features → train → evaluate → registry → shadow → canary → full
                     ↑                                        │
                     └──────────── monitor and retrain ───────┘
```
| Problem | Meaning | How you notice |
|---|---|---|
| Data drift | Inputs change | Compare feature distributions |
| Concept drift | The relation between input and answer changes | Quality drops once labels arrive |
| Training-serving skew | Feature computed differently online | Compare logged serving values with offline ones |

**Population stability index**: `PSI = Σ (actual − expected) × ln(actual ÷ expected)` over buckets. A common rule of thumb: under 0.1 little change, above 0.25 investigate.

**Release**: *shadow* (predict but do not act) → *canary* (small traffic) → full, keeping the old version ready.

Code: [Model Registry](../../lld/06_model_registry/README.md), [Feature Store](../../lld/04_feature_store/README.md), [DAG Runner](../../lld/07_ml_pipeline_dag/README.md).

## Use cases
| Case | Practice | Why |
|---|---|---|
| Fraud model | Retrain often, watch drift | Attackers adapt |
| Demand forecast | Scheduled retraining | Seasons change |
| Regulated credit decision | Full lineage and audit | Must explain past decisions |
| LLM feature | Version prompts and models, run evals | Prompts are code |

## When not to use it
- A one-off analysis needs no platform.
- Automatic retraining without quality checks: it can learn from bad data.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Retrain often | Fresh | Compute and risk of a bad model |
| Batch predictions | Simple, cheap | Stale |
| Online predictions | Fresh inputs | Latency and availability duties |

## What goes wrong
- **A broken data source** fills a feature with zeros. Fix: check ranges and missing rates before training and serving.
- **Late labels** hide failures. Fix: watch score distributions and business numbers meanwhile.
- **Feedback loop**: the model only sees results of its own choices. Fix: a small random or control group.
- **Cannot reproduce a model**. Fix: record data snapshot, code version, parameters.

## Interview questions
1. **How do you detect trouble without labels?** Input and score distributions, missing values, business metrics.
2. **What must a registry store?** Model file, data and code versions, metrics, owner, stage.
3. **What triggers retraining?** A schedule, drift, or a quality drop, with a gate before release.
4. **Shadow or canary first?** Shadow: no user impact. Canary then shows real effects.
5. **How do you roll back?** Keep the previous model loaded and switch the pointer.
6. **How do you prevent skew?** One feature definition, or train on logged serving features.
