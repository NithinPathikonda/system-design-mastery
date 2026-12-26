# AI/ML Machine Coding: LLM Evaluation Harness
**Difficulty**: `Hard` | **Language**: `Python 3.15` (standard library only)

---

## 1. Functional Requirements (FR)
- Run a dataset of cases through a system under test.
- Pluggable scorers: exact match, contains, regex, and an LLM judge (faked).
- Compare two versions and report regressions, overall and by tag.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Bounded parallelism, with results in dataset order.
- A case that errors is reported as an error, not silently dropped or scored zero.
- Release gate: fail when a metric falls more than its allowed margin.
- Paired bootstrap confidence interval with a fixed seed.

---

## 3. Recommended Design Patterns
- Strategy: scorers
- Composite: weighted scorers
- Template method: evaluation run

---

## 4. What the Self-Check Must Prove
- Every scorer.
- Errors are counted separately.
- The gate blocks a regression in one tag even when the average improves.
- Same seed gives the same report.

---

## 5. Interviewer Follow-ups
1. **How do you check that the LLM judge can be trusted?**
   Have people label a sample and measure how often the judge agrees, beyond chance (for example Cohen's kappa). Repeat it when the judge model or its prompt changes.
2. **The judge prefers the first answer it sees. What do you do?**
   Ask twice with the order swapped, and count a win only if both agree. Or randomise the order so the bias averages out.
3. **With 50 cases, how small a change can you detect?**
   Not a small one. At an 80% pass rate, 50 cases give a standard error of about 5.7 points, so roughly ±11 points at 95% for one system. Comparing two systems on the same cases helps, but a change of a few points still needs far more cases.
4. **How do you stop test cases leaking into prompts?**
   Keep a private test set, never use its cases as prompt examples, and scan prompts for exact and near copies. Add new real cases regularly.

---

## 6. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/08_llm_eval_harness/solution.py
```
