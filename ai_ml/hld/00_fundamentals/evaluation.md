# Evaluating ML and LLM Systems

## In one minute
Without measurement you cannot tell whether a prompt edit, retriever tweak, or new model helped or silently broke production. Check **offline** (fast, repeatable, before release) and **online** (real users, after release). Choose metrics from the real cost of each mistake, split multi-stage pipelines (like RAG) so you know *which* stage failed, and calibrate any automated LLM judge against humans.

**Picture it**: Think of an airline testing an autopilot update on recorded storm scenarios in a flight simulator before trying it on a small split of live routes: the simulator suite is offline evaluation, the live split is online A/B testing, and testing navigation separately from landing is split-stage evaluation (like retrieval versus generation). Having a junior grader score simulator runs with a rubric is an LLM judge, and having senior captains audit a sample of those grades is human calibration.

**Where the picture stops**: at fixed physics. Real users constantly invent new inputs outside your test set, automated LLM judges carry biases like preferring longer or first-listed answers, and online tests fail if traffic splits unevenly or sample sizes are too small.

## How it works
### Classic ML & ranking metrics
| Term | Meaning | When to prefer it |
|---|---|---|
| Precision | Of those flagged positive, the share that were truly positive | False alarms hurt users or overwhelm human reviewers |
| Recall | Of all real positives, the share we caught | Missed cases are costly (fraud, medical, abuse) |
| PR-AUC | Area under precision-recall curve across thresholds | Rare events—ROC-AUC looks artificially high when negatives dominate |
| NDCG@k | Graded relevance weighted by $\frac{1}{\log_2(\text{rank}+1)}$ | Search, feeds, and recommendations where top positions dominate clicks |
| Log loss / Calibration (ECE) | Whether predicted probabilities match real frequencies | Ads bidding (`eCPM = pCTR × bid`) and risk pricing |

**Rare-event arithmetic**: *Out of 100,000 events, 0.5% (500) are fraud and 99,500 are legitimate. Suppose recall = 90% and false positive rate = 1%.* True positives = `500 × 0.90 = 450`; false positives = `99,500 × 0.01 = 995`. Precision = `450 ÷ (450 + 995) = 450 ÷ 1,445 ≈ 31.1%`—more than two-thirds of alerts are false alarms even at 99% specificity.

### Layered evaluation for LLM & RAG systems
1. **Deterministic checks (cheapest, run on 100%)**: JSON schema validation, unit tests for generated code, citation IDs exist in retrieved docs, tool argument schemas, latency/token ceilings.
2. **Split RAG into retrieval vs. generation**:
   - *Retrieval*: **Recall@k** and **MRR / NDCG@k** on labeled `(query, gold_doc_ids)` pairs.
   - *Generation*: **Faithfulness / groundedness** (every claim supported by retrieved context) and **answer relevance** (actually answers the user). Evaluating only end-to-end hides whether a bad answer came from missing chunks or hallucination.
3. **LLM-as-a-Judge (Zheng et al., 2023)**: use a strong model with an explicit rubric—ideally **binary pass/fail** or small anchored scales rather than vague 1–10 ratings. Watch three documented judge biases:
   - **Position bias**: prefers the first (or second) option in pairwise comparisons. *Fix*: run both `(A, B)` and `(B, A)` and treat flips as ties.
   - **Verbosity bias**: favours longer answers even when padded. *Fix*: rubric explicitly penalizes fluff and checks factual accuracy first.
   - **Self-enhancement bias**: rates its own model family higher. *Fix*: judge with a different model family and calibrate against human labels (*100–300* stratified examples) using **Cohen's $\kappa$** or binary precision/recall; re-calibrate whenever the judge or rubric changes.

### Online experimentation & statistical hygiene
- **Sample size rule of thumb** (two-sided 5% significance, 80% power, where $2(z_{0.975}+z_{0.8})^2 \approx 15.7 \approx 16$):
  $$n \text{ per group} \approx \frac{16 \times p(1 - p)}{\delta^2}$$
  *To detect conversion moving from 5.0% to 5.5% (`p = 0.05`, `δ = 0.005`)*: `16 × 0.05 × 0.95 ÷ (0.005)² = 0.76 ÷ 0.000025 = 30,400` users per group (~60,800 total).
- **Sample Ratio Mismatch (SRM)**: run a $\chi^2$ test on group counts first—if a large 50/50 test (say *100,000* users) logs 48.5/51.5, stop and fix the bucketing/logging bug before trusting any metric.
- **Interleaving for ranking**: blending ranker A and ranker B into one result list per user detects ranking improvements with far fewer users than a pure A/B split.
- **CI/CD release gate**: require both overall score stability and **zero regressions on critical slices** (safety, top intents, minority languages, past incident tests).

Code: [Eval Harness](../../lld/08_llm_eval_harness/README.md), [Experiment Assignment](../../lld/15_experiment_assignment/README.md).

## Use cases
| Case | Measure | Why |
|---|---|---|
| Fraud detection | Recall at a fixed precision / review budget | Ops team capacity caps daily false alarms |
| Search and feed ranking | NDCG@k offline, interleaving + clicks/retention online | Top-3 order drives most engagement |
| Enterprise RAG assistant | Retrieval Recall@k + generation faithfulness + citation accuracy | Separates index/chunking bugs from prompt/model hallucinations |
| Coding assistant | Pass@k against real unit tests offline; accept/retain rate online | Compilers and tests give exact ground truth |
| Production CI release gate | Golden eval suite + adversarial security set + latency/cost guardrails | Averages alone hide severe edge-case regressions |

## When not to use it
- Approving a release on one aggregate average: check high-risk slices separately.
- Relying on an uncalibrated LLM judge as the sole gate for medical, legal, or financial actions.
- Running an online A/B test when traffic is far below the required sample size $n$ or when bad outputs cause irreversible user harm (use offline + shadow + human review instead).

## Trade-offs
| Method | Gain | Cost |
|---|---|---|
| Deterministic checks | Instant, exact, zero variance | Cannot grade open-ended prose quality |
| Offline golden set | Fast, repeatable in CI | Goes stale; can be overfitted if engineers tune directly to it |
| Human review | Highest trust on subtle quality | Slow, expensive, needs clear guidelines to keep inter-rater agreement high |
| LLM-as-a-Judge | Scales to thousands of examples cheaply | Position, verbosity, and self-preference biases; must be calibrated against humans |
| Online A/B test | Measures true user behaviour and latency impact | Slow, exposes real users, susceptible to network effects and novelty bias |

## What goes wrong
- **Train/test leakage or benchmark contamination**: eval examples appear in training or prompt few-shots, inflating scores. Fix: split by time, user, or document, and keep a locked holdout set untouched during prompt tuning.
- **Peeking at A/B results**: stopping as soon as $p < 0.05$ inflates false positives sharply. Fix: commit to the sample size upfront (or use sequential testing methods) and correct for multiple metrics.
- **Simpson's paradox / slice regression**: overall metric rises while mobile or non-English users drop sharply. Fix: report key slices alongside the overall mean.
- **Goodhart's law (gaming the metric)**: optimizing raw clicks rewards clickbait; optimizing judge scores rewards verbose fluff. Fix: pair primary metrics with guardrails (complaints, bounce rate, task completion, latency, cost).
- **Eval drift**: golden set no longer matches real user traffic. Fix: continuously add anonymized samples from recent production failures and edge cases.

## Interview questions
1. **Why is PR-AUC preferred over ROC-AUC and accuracy for 0.5% fraud detection?** Because 99.5% of events are negative, predicting "never fraud" gives 99.5% accuracy and a 1% FPR still yields 995 false alarms vs. 450 caught (~31% precision). PR-AUC focuses directly on the rare positive class's precision-recall trade-off.
2. **How do you make an LLM-as-a-Judge trustworthy enough for a CI release gate?** Use binary pass/fail rubrics instead of vague 1–10 scores, swap `(A, B)` / `(B, A)` order to cancel position bias, pick a judge outside the candidate model family, and measure agreement (Cohen's $\kappa$ or false-pass rate) against 100–300 human-labeled examples—re-checking whenever the judge changes.
3. **Offline metrics improved by +5%, but the online A/B test was flat or negative. What are the top causes?** (1) Offline proxy doesn't match user value, (2) the new model added latency that hurt engagement, (3) train/eval data is stale or leaked, (4) novelty/position bias or feedback loops in production, or (5) a Sample Ratio Mismatch logging bug.
4. **Why must you evaluate RAG retrieval and generation separately?** If an end-to-end score drops, split metrics tell you immediately whether the right chunk never reached the prompt (low Recall@k → fix chunking, embeddings, or hybrid search) or the chunk arrived and the LLM ignored/distorted it (low faithfulness → fix prompt, context size, or model).
5. **What is Sample Ratio Mismatch (SRM), and what do you do when you see it?** SRM means observed traffic split deviates statistically from the configured split (e.g., 48/52 instead of 50/50 on 100k users). Treat the experiment results as invalid until you find the root cause (bot filtering asymmetry, crash in treatment losing telemetry, or broken hashing).
6. **How do you stop engineers from overfitting prompts to the golden eval set?** Maintain two sets: a dev eval set visible during iteration, and a blind locked holdout set refreshed periodically from production traffic that runs only at release gating.
7. **What is a guardrail metric, and give three examples for an LLM product?** A metric that must not regress even if the primary quality metric rises: e.g., P95 TTFT latency, dollar cost per resolved ticket, and safety refusal / user escalation rate.
