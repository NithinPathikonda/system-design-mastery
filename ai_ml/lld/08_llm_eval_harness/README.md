# AI/ML Machine Coding: LLM Evaluation Harness
**Difficulty**: `Hard` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: Deciding if a new version is really better, and not just lucky or better only on average.
- **Picture it**: A school that compares two ways of teaching. The same pupils take the same test both times. You look at each class and not only at the whole school. A pupil who was ill is listed as absent and does not get zero points.
- **Key idea**: Score the same cases with both versions and compare case by case. Look at each group of cases (*tag*) alone. Count errors separately. A *bootstrap* picks the cases again and again by chance, to show how much of the difference could be luck.
- **Why the simple way fails**: Compare two averages. Maths goes from 3 of 6 to 6 of 6, and safety falls from 2 of 2 to 1 of 2. The average rises from 5 of 8 to 7 of 8, although safety is now only half as good.
- **Remember**: "The same cases for both, a check for every group, and errors are never hidden inside the average."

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

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `EvalCase`, `Scorer`, results | Ask: what decides that a release is stopped? |
| 10–25 | Two simple scorers and the run loop | Exact rules first, a model as judge last |
| 25–35 | Limited threads, results in order | An error is a result too, not a zero |
| 35–50 | Compare two reports by group | Fail if a group gets worse, even if the average is better |
| 50–60 | Confidence interval with a fixed seed | Compare the same case in both versions |

| Operation | Cost | Why |
|---|---|---|
| Run | O(cases × scorers) scoring, plus a summary per tag | Time is mostly model calls, divided by the number of threads. The summary reads all cases once for each tag |
| Compare | O(r × cases + r log r) | `r` resamples, which are then sorted. For each scorer and group, with *1,000* resamples by default |

---

## 6. Interviewer Follow-ups
1. **How do you check that the LLM judge can be trusted?**
   Have people label a sample and measure how often the judge agrees, beyond chance (for example Cohen's kappa). Repeat it when the judge model or its prompt changes.
2. **The judge prefers the first answer it sees. What do you do?**
   Ask twice with the order swapped, and count a win only if both agree. Or randomise the order so the bias averages out.
3. **With 50 cases, how small a change can you detect?**
   Not a small one. At an 80% pass rate, 50 cases give a standard error of about 5.7 points, so roughly ±11 points at 95% for one system. Comparing two systems on the same cases helps, but a change of a few points still needs far more cases.
4. **How do you stop test cases leaking into prompts?**
   Keep a private test set, never use its cases as prompt examples, and scan prompts for exact and near copies. Add new real cases regularly.

---

## 7. Solution
Try it yourself first, then compare with [solution.py](./solution.py).

```bash
python3 ai_ml/lld/08_llm_eval_harness/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class EvalHarness {
        +run(sut, dataset) EvalReport
        +compare(baseline, candidate, rules, seed, n_resamples, max_error_rate_increase) ComparisonReport
    }
    class SystemUnderTest {
        <<interface>>
        +str version
        +generate(prompt) str
    }
    class Scorer {
        <<interface>>
        +str name
        +score(case, output) ScoreResult
    }
    class ExactMatchScorer {
        +score(case, output) ScoreResult
    }
    class ContainsScorer {
        +score(case, output) ScoreResult
    }
    class RegexScorer {
        +score(case, output) ScoreResult
    }
    class LLMJudgeScorer {
        +score(case, output) ScoreResult
    }
    class WeightedScorer {
        +score(case, output) ScoreResult
    }
    class JudgeModel {
        <<interface>>
        +judge(prompt, expected, output) Tuple
    }
    class EvalReport {
        +str version
        +int total_cases
        +int ok_cases
        +int error_cases
    }
    class ComparisonReport {
        +str baseline_version
        +str candidate_version
        +bool gate_passed
        +Tuple violations
    }
    EvalHarness --> SystemUnderTest
    EvalHarness "1" o-- "many" Scorer
    Scorer <|.. ExactMatchScorer
    Scorer <|.. ContainsScorer
    Scorer <|.. RegexScorer
    Scorer <|.. LLMJudgeScorer
    Scorer <|.. WeightedScorer
    LLMJudgeScorer --> JudgeModel
    EvalHarness ..> EvalReport : produces
    EvalHarness ..> ComparisonReport : produces
```

### Evaluation and regression gate flow
```mermaid
flowchart TD
    In["EvalHarness.run(sut, dataset)"] --> Gen["Worker threads call generate(prompt)"]
    Gen --> Score["Run every Scorer via score(case, output)"]
    Err -->|yes| MarkErr["Record CaseStatus ERROR; keep out of mean score"]
    Err -->|no| Rep["Aggregate overall and by_tag into EvalReport"]
    Score --> Err{"Did generate() or a scorer raise?"}
    MarkErr --> Rep
    Rep --> Cmp["compare(baseline, candidate, rules, seed)"]
    Cmp --> Boot["Compare cases that are OK in both, with a seeded bootstrap CI"]
    Boot --> Gate{"Mean drop above a GateRule, more errors, or nothing to compare?"}
    Gate -->|yes| Fail["ComparisonReport with gate_passed false and violations"]
    Gate -->|no| Pass["ComparisonReport with gate_passed true"]
```

**Say while drawing:** Deterministic scorers and `LLMJudgeScorer` share the same `Scorer` protocol, and `WeightedScorer` composes them cleanly. Failed calls stay tracked as `ERROR` cases rather than being silently dropped or zeroed, and `compare()` gates the mean change overall and per tag, so one worse subgroup cannot hide behind a good average. The seeded bootstrap interval is reported next to it to show how sure we are.

