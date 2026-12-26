# Evaluating ML and LLM Systems

## In one minute
Without measurement you cannot tell whether a change helped. Check **offline** (on saved data, before release) and **online** (on real users, after). Choose the metric from the harm done by each kind of mistake.

## How it works
| Term | Meaning |
|---|---|
| Precision | Of those flagged, the share that were right |
| Recall | Of the real cases, the share we found |
| PR-AUC | Summary across thresholds; better than accuracy for rare events |
| NDCG@k | Are the most relevant results near the top? |
| Log loss, calibration | Do predicted probabilities match what happens? |

**Rare events**: *0.5% are bad, recall 90%, false positive rate 1%*. Out of 100,000: 450 caught, 995 good ones flagged, so precision is only about 31%.

**LLM output**: exact or rule checks where possible (valid JSON, correct number); human rating; an **LLM judge** with a written rubric, checked against human labels.

**A/B test size** (rough rule, 80% power, 5% significance): `n per group ≈ 16 × p(1−p) ÷ δ²`. *To detect 5.0% → 5.5%*, about 30,000 users per group.

Code: [Eval Harness](../../lld/08_llm_eval_harness/README.md).

## Use cases
| Case | Measure | Why |
|---|---|---|
| Fraud | Recall at a fixed precision | Review capacity limits false alarms |
| Search and feed | NDCG offline, clicks and returns online | Order matters |
| RAG | Retrieval recall, then groundedness | Finds which half failed |
| Release gate | Scores on a fixed set, plus critical cases that must all pass | Averages hide serious failures |

## When not to use it
- One overall score to approve a release: check important groups separately.
- An LLM judge as the only judge for high-risk output.
- A/B testing with too few users, or when harm would be unacceptable: use offline and shadow tests.

## Trade-offs
| Method | Gain | Cost |
|---|---|---|
| Offline set | Fast, repeatable | Goes stale; may not predict users |
| Human review | Most trustworthy | Slow, costly, people disagree |
| LLM judge | Cheap at scale | Biases, for example toward longer answers |
| A/B test | Real effect | Slow and exposes users |

## What goes wrong
- **Test data leaks into training**. Fix: separate by time and by user or document.
- **Stopping a test when it looks good** inflates false wins. Fix: set the size in advance.
- **Improvement on average, worse for a group**. Fix: break down by language, device, category.
- **Gaming the metric**: clickbait raises clicks. Fix: guardrails such as complaints and return visits.

## Interview questions
1. **Why not accuracy for fraud?** Predicting "never fraud" scores very high and catches nothing.
2. **Precision or recall for medical screening?** Usually recall, with a second check to remove false alarms.
3. **Offline improved, online did not. Why?** Mismatched metric, old data, feedback loops, added latency.
4. **How do you trust an LLM judge?** Compare with human labels on a sample and repeat when the judge changes.
5. **What goes in an evaluation set?** Common cases, hard cases, past failures and attacks.
6. **What is a guardrail metric?** Something that must not get worse, such as latency, cost or reports of harm.
