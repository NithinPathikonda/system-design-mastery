"""
LLM Evaluation Harness - AI/ML Machine Coding Solution

Evaluates a dataset of test cases against a system under test using pluggable
scorers (Strategy) and weighted composites (Composite), bounded parallel
execution preserving dataset order, explicit error accounting, paired bootstrap
confidence intervals with a fixed seed, and per-tag release regression gates.
"""

from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
import random
import re
import threading
import time
from types import MappingProxyType
from typing import Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Tuple


# --- Exceptions ---------------------------------------------------------------

class EvalError(Exception):
    """Base error for the evaluation harness."""


class InvalidDatasetError(EvalError):
    """Raised when a dataset is empty or contains duplicate case IDs."""


class InvalidScorerConfigError(EvalError):
    """Raised when scorer weights, regexes, or names are invalid."""


class ComparisonMismatchError(EvalError):
    """Raised when comparing two reports from incompatible datasets or scorers."""


# --- Value objects ------------------------------------------------------------

class CaseStatus(Enum):
    OK = "OK"
    ERROR = "ERROR"


@dataclass(frozen=True)
class EvalCase:
    case_id: str
    prompt: str
    expected: str = ""
    tags: Tuple[str, ...] = ()
    metadata: Mapping[str, object] = field(default_factory=lambda: MappingProxyType({}))


@dataclass(frozen=True)
class ScoreResult:
    scorer_name: str
    value: float
    reason: str = ""


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    tags: Tuple[str, ...]
    status: CaseStatus
    output: Optional[str]
    scores: Mapping[str, float]
    error: Optional[str] = None


@dataclass(frozen=True)
class MetricSummary:
    scorer_name: str
    evaluated_count: int
    error_count: int
    mean: Optional[float]


@dataclass(frozen=True)
class EvalReport:
    version: str
    total_cases: int
    ok_cases: int
    error_cases: int
    results: Tuple[CaseResult, ...]
    overall: Mapping[str, MetricSummary]
    by_tag: Mapping[str, Mapping[str, MetricSummary]]


@dataclass(frozen=True)
class MetricComparison:
    scorer_name: str
    scope: str  # "overall" or "tag:<name>"
    baseline_mean: Optional[float]
    candidate_mean: Optional[float]
    delta: Optional[float]
    ci_low: Optional[float]
    ci_high: Optional[float]
    paired_count: int


@dataclass(frozen=True)
class GateViolation:
    scorer_name: str
    scope: str
    delta: float
    allowed_drop: float
    detail: str


@dataclass(frozen=True)
class GateRule:
    scorer_name: str
    max_overall_drop: float = 0.02
    max_tag_drop: float = 0.05


@dataclass(frozen=True)
class ComparisonReport:
    baseline_version: str
    candidate_version: str
    seed: int
    overall: Mapping[str, MetricComparison]
    by_tag: Mapping[str, Mapping[str, MetricComparison]]
    baseline_errors: int
    candidate_errors: int
    gate_passed: bool
    violations: Tuple[GateViolation, ...]


# --- Protocols: system under test, scorers, fake LLM judge --------------------

class SystemUnderTest(Protocol):
    version: str

    def generate(self, prompt: str) -> str: ...


class Scorer(Protocol):
    name: str

    def score(self, case: EvalCase, output: str) -> ScoreResult: ...


class JudgeModel(Protocol):
    def judge(self, prompt: str, expected: str, output: str) -> Tuple[float, str]: ...


# --- Pluggable scorers (Strategy + Composite) ---------------------------------

class ExactMatchScorer:
    def __init__(
        self,
        name: str = "exact_match",
        case_sensitive: bool = False,
        strip: bool = True,
    ) -> None:
        self.name = name
        self._case_sensitive = case_sensitive
        self._strip = strip

    def score(self, case: EvalCase, output: str) -> ScoreResult:
        left, right = output, case.expected
        if self._strip:
            left, right = left.strip(), right.strip()
        if not self._case_sensitive:
            left, right = left.lower(), right.lower()
        matched = left == right
        return ScoreResult(self.name, 1.0 if matched else 0.0, "matched" if matched else "mismatch")


class ContainsScorer:
    def __init__(self, name: str = "contains", case_sensitive: bool = False) -> None:
        self.name = name
        self._case_sensitive = case_sensitive

    def score(self, case: EvalCase, output: str) -> ScoreResult:
        needle = str(case.metadata.get("substring", case.expected))
        haystack = output
        if not self._case_sensitive:
            needle, haystack = needle.lower(), haystack.lower()
        found = needle in haystack
        return ScoreResult(self.name, 1.0 if found else 0.0, f"contains({needle!r})={found}")


class RegexScorer:
    def __init__(self, pattern: Optional[str] = None, name: str = "regex", flags: int = 0) -> None:
        self.name = name
        self._flags = flags
        try:
            self._default_pattern = re.compile(pattern, flags) if pattern is not None else None
        except re.error as err:
            raise InvalidScorerConfigError(f"invalid regex pattern: {err}") from err

    def score(self, case: EvalCase, output: str) -> ScoreResult:
        case_pat = case.metadata.get("regex")
        if case_pat is not None:
            try:
                compiled = re.compile(str(case_pat), self._flags)
            except re.error as err:
                raise InvalidScorerConfigError(f"invalid case regex: {err}") from err
        elif self._default_pattern is not None:
            compiled = self._default_pattern
        else:
            raise InvalidScorerConfigError(f"no regex pattern supplied for case '{case.case_id}'")
        matched = compiled.search(output) is not None
        return ScoreResult(self.name, 1.0 if matched else 0.0, "regex matched" if matched else "no match")


class LLMJudgeScorer:
    """Delegates scoring to an injected judge model (faked locally, no network)."""

    def __init__(self, judge_model: JudgeModel, name: str = "llm_judge") -> None:
        self.name = name
        self._judge = judge_model

    def score(self, case: EvalCase, output: str) -> ScoreResult:
        raw_score, reason = self._judge.judge(case.prompt, case.expected, output)
        clamped = max(0.0, min(1.0, float(raw_score)))
        return ScoreResult(self.name, clamped, reason)


class WeightedScorer:
    """Composite scorer producing a weighted average across child scorers."""

    def __init__(self, components: Sequence[Tuple[Scorer, float]], name: str = "weighted") -> None:
        if not components:
            raise InvalidScorerConfigError("WeightedScorer requires at least one component")
        total = 0.0
        for _scorer, weight in components:
            if weight <= 0.0:
                raise InvalidScorerConfigError(f"scorer weights must be > 0, got {weight}")
            total += weight
        self.name = name
        self._components = tuple(components)
        self._total_weight = total

    def score(self, case: EvalCase, output: str) -> ScoreResult:
        weighted_sum = 0.0
        parts: List[str] = []
        for scorer, weight in self._components:
            res = scorer.score(case, output)
            weighted_sum += res.value * weight
            parts.append(f"{scorer.name}={res.value:.2f}")
        return ScoreResult(self.name, weighted_sum / self._total_weight, ", ".join(parts))


# --- Paired bootstrap & regression gate ---------------------------------------

def paired_bootstrap_ci(
    baseline_scores: Sequence[float],
    candidate_scores: Sequence[float],
    seed: int,
    n_resamples: int = 1000,
    confidence: float = 0.95,
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """
    Compute (mean_delta, ci_low, ci_high) on paired scores using a fixed-seed RNG.
    Returns (None, None, None) when there are zero paired observations.
    """
    n = len(baseline_scores)
    if n == 0:
        return None, None, None
    diffs = [c - b for b, c in zip(baseline_scores, candidate_scores)]
    observed = sum(diffs) / n
    if n == 1:
        return observed, observed, observed

    rng = random.Random(seed)
    means: List[float] = []
    for _ in range(n_resamples):
        total = 0.0
        for _ in range(n):
            total += diffs[rng.randrange(n)]
        means.append(total / n)
    means.sort()
    alpha = (1.0 - confidence) / 2.0
    low_idx = max(0, min(n_resamples - 1, int(alpha * n_resamples)))
    high_idx = max(0, min(n_resamples - 1, int((1.0 - alpha) * n_resamples)))
    return observed, means[low_idx], means[high_idx]


# --- Evaluation harness (Template Method) -------------------------------------

class EvalHarness:
    """
    Runs a dataset against a SystemUnderTest with bounded parallelism, preserves
    dataset order, tracks errors separately from numeric scores, and compares
    candidate reports against a baseline with paired bootstrap CIs and gates.
    """

    def __init__(
        self,
        scorers: Sequence[Scorer],
        max_workers: int = 4,
    ) -> None:
        if not scorers:
            raise InvalidScorerConfigError("at least one scorer is required")
        if max_workers < 1:
            raise InvalidScorerConfigError("max_workers must be >= 1")
        names = [s.name for s in scorers]
        if len(set(names)) != len(names):
            raise InvalidScorerConfigError("scorer names must be unique")
        self._scorers = tuple(scorers)
        self._max_workers = max_workers

    def run(self, sut: SystemUnderTest, dataset: Sequence[EvalCase]) -> EvalReport:
        self._validate_dataset(dataset)
        ordered_results = self._execute_cases(sut, dataset)
        return self._aggregate(sut.version, ordered_results)

    @staticmethod
    def _validate_dataset(dataset: Sequence[EvalCase]) -> None:
        if not dataset:
            raise InvalidDatasetError("dataset must not be empty")
        seen: set[str] = set()
        for case in dataset:
            if case.case_id in seen:
                raise InvalidDatasetError(f"duplicate case_id '{case.case_id}'")
            seen.add(case.case_id)

    def _execute_cases(self, sut: SystemUnderTest, dataset: Sequence[EvalCase]) -> Tuple[CaseResult, ...]:
        # ThreadPoolExecutor.map preserves exact input dataset order with bounded concurrency.
        with ThreadPoolExecutor(max_workers=self._max_workers) as pool:
            return tuple(pool.map(lambda c: self._evaluate_single(sut, c), dataset))

    def _evaluate_single(self, sut: SystemUnderTest, case: EvalCase) -> CaseResult:
        try:
            output = sut.generate(case.prompt)
        except Exception as err:
            return CaseResult(
                case_id=case.case_id,
                tags=case.tags,
                status=CaseStatus.ERROR,
                output=None,
                scores=MappingProxyType({}),
                error=f"sut error: {err}",
            )

        scores: Dict[str, float] = {}
        try:
            for scorer in self._scorers:
                scores[scorer.name] = scorer.score(case, output).value
        except Exception as err:
            return CaseResult(
                case_id=case.case_id,
                tags=case.tags,
                status=CaseStatus.ERROR,
                output=output,
                scores=MappingProxyType({}),
                error=f"scorer error: {err}",
            )

        return CaseResult(
            case_id=case.case_id,
            tags=case.tags,
            status=CaseStatus.OK,
            output=output,
            scores=MappingProxyType(scores),
            error=None,
        )

    def _summarize(self, cases: Sequence[CaseResult]) -> Mapping[str, MetricSummary]:
        summaries: Dict[str, MetricSummary] = {}
        error_count = sum(1 for c in cases if c.status is CaseStatus.ERROR)
        for scorer in self._scorers:
            values = [c.scores[scorer.name] for c in cases if c.status is CaseStatus.OK]
            mean = (sum(values) / len(values)) if values else None
            summaries[scorer.name] = MetricSummary(
                scorer_name=scorer.name,
                evaluated_count=len(values),
                error_count=error_count,
                mean=mean,
            )
        return MappingProxyType(summaries)

    def _aggregate(self, version: str, results: Tuple[CaseResult, ...]) -> EvalReport:
        ok_cases = sum(1 for r in results if r.status is CaseStatus.OK)
        error_cases = len(results) - ok_cases
        overall = self._summarize(results)

        tags_ordered: List[str] = []
        seen_tags: set[str] = set()
        for r in results:
            for tag in r.tags:
                if tag not in seen_tags:
                    seen_tags.add(tag)
                    tags_ordered.append(tag)

        by_tag: Dict[str, Mapping[str, MetricSummary]] = {}
        for tag in sorted(tags_ordered):
            tagged = [r for r in results if tag in r.tags]
            by_tag[tag] = self._summarize(tagged)

        return EvalReport(
            version=version,
            total_cases=len(results),
            ok_cases=ok_cases,
            error_cases=error_cases,
            results=results,
            overall=overall,
            by_tag=MappingProxyType(by_tag),
        )

    @staticmethod
    def compare(
        baseline: EvalReport,
        candidate: EvalReport,
        rules: Sequence[GateRule],
        seed: int = 42,
        n_resamples: int = 1000,
        max_error_rate_increase: float = 0.0,
    ) -> ComparisonReport:
        base_ids = [(r.case_id, r.tags) for r in baseline.results]
        cand_ids = [(r.case_id, r.tags) for r in candidate.results]
        if base_ids != cand_ids:
            raise ComparisonMismatchError("baseline and candidate reports must cover the same dataset")

        scorer_names = sorted(baseline.overall.keys())
        if sorted(candidate.overall.keys()) != scorer_names:
            raise ComparisonMismatchError("baseline and candidate reports must use the same scorers")

        for rule in rules:
            if rule.scorer_name not in scorer_names:
                raise InvalidScorerConfigError(f"gate rule uses unknown scorer '{rule.scorer_name}'")

        def build_scope(
            scope_label: str,
            base_rows: Sequence[CaseResult],
            cand_rows: Sequence[CaseResult],
            base_summaries: Mapping[str, MetricSummary],
            cand_summaries: Mapping[str, MetricSummary],
        ) -> Mapping[str, MetricComparison]:
            out: Dict[str, MetricComparison] = {}
            for idx, name in enumerate(scorer_names):
                paired_b: List[float] = []
                paired_c: List[float] = []
                for b_row, c_row in zip(base_rows, cand_rows):
                    if b_row.status is CaseStatus.OK and c_row.status is CaseStatus.OK:
                        paired_b.append(b_row.scores[name])
                        paired_c.append(c_row.scores[name])
                # Derive deterministic per-(scope, scorer) seed from the user seed.
                scope_seed = seed + idx * 1009 + sum(ord(ch) for ch in scope_label) * 31
                delta, ci_low, ci_high = paired_bootstrap_ci(
                    paired_b, paired_c, seed=scope_seed, n_resamples=n_resamples
                )
                out[name] = MetricComparison(
                    scorer_name=name,
                    scope=scope_label,
                    baseline_mean=base_summaries[name].mean,
                    candidate_mean=cand_summaries[name].mean,
                    delta=delta,
                    ci_low=ci_low,
                    ci_high=ci_high,
                    paired_count=len(paired_b),
                )
            return MappingProxyType(out)

        overall_cmp = build_scope(
            "overall", baseline.results, candidate.results, baseline.overall, candidate.overall
        )

        by_tag_cmp: Dict[str, Mapping[str, MetricComparison]] = {}
        for tag in sorted(baseline.by_tag.keys()):
            b_tag_rows = [r for r in baseline.results if tag in r.tags]
            c_tag_rows = [r for r in candidate.results if tag in r.tags]
            by_tag_cmp[tag] = build_scope(
                f"tag:{tag}", b_tag_rows, c_tag_rows, baseline.by_tag[tag], candidate.by_tag[tag]
            )

        violations: List[GateViolation] = []

        # Errors are left out of the means, so the means alone would pass a candidate that
        # crashes on its hardest cases. Gate the error rate too, overall and for each tag.
        scopes = {"overall": (baseline.results, candidate.results)}
        for tag in by_tag_cmp:
            scopes[f"tag:{tag}"] = (
                [r for r in baseline.results if tag in r.tags],
                [r for r in candidate.results if tag in r.tags],
            )
        for scope, (b_rows, c_rows) in scopes.items():
            b_errors, c_errors = (sum(r.status is CaseStatus.ERROR for r in rows) for rows in (b_rows, c_rows))
            increase = (c_errors - b_errors) / len(b_rows)
            if increase > max_error_rate_increase:
                violations.append(
                    GateViolation("error_rate", scope, increase, max_error_rate_increase,
                                  f"{scope} errors rose from {b_errors} to {c_errors} of {len(b_rows)}")
                )
        for rule in rules:
            for cmp in (overall_cmp, *by_tag_cmp.values()):
                metric = cmp[rule.scorer_name]
                if metric.paired_count == 0:
                    violations.append(
                        GateViolation(rule.scorer_name, metric.scope, 0.0, 0.0,
                                      f"{metric.scope} has no comparable cases, so nothing was proven")
                    )
            ov = overall_cmp[rule.scorer_name]
            if ov.delta is not None and ov.delta < -rule.max_overall_drop:
                violations.append(
                    GateViolation(
                        scorer_name=rule.scorer_name,
                        scope="overall",
                        delta=ov.delta,
                        allowed_drop=rule.max_overall_drop,
                        detail=f"overall {rule.scorer_name} dropped by {-ov.delta:.3f} (> {rule.max_overall_drop:.3f})",
                    )
                )
            for tag, tag_metrics in by_tag_cmp.items():
                tm = tag_metrics[rule.scorer_name]
                if tm.delta is not None and tm.delta < -rule.max_tag_drop:
                    violations.append(
                        GateViolation(
                            scorer_name=rule.scorer_name,
                            scope=f"tag:{tag}",
                            delta=tm.delta,
                            allowed_drop=rule.max_tag_drop,
                            detail=f"tag:{tag} {rule.scorer_name} dropped by {-tm.delta:.3f} (> {rule.max_tag_drop:.3f})",
                        )
                    )

        return ComparisonReport(
            baseline_version=baseline.version,
            candidate_version=candidate.version,
            seed=seed,
            overall=overall_cmp,
            by_tag=MappingProxyType(by_tag_cmp),
            baseline_errors=baseline.error_cases,
            candidate_errors=candidate.error_cases,
            gate_passed=len(violations) == 0,
            violations=tuple(violations),
        )


# --- Local fakes for self-check -----------------------------------------------

class FakeSystem:
    def __init__(
        self,
        version: str,
        answers: Mapping[str, str],
        failing_prompts: Optional[set[str]] = None,
        delay_by_prompt: Optional[Mapping[str, float]] = None,
    ) -> None:
        self.version = version
        self._answers = dict(answers)
        self._failing = set(failing_prompts or ())
        self._delays = dict(delay_by_prompt or {})
        self.active = 0
        self.peak_active = 0
        self._lock = threading.Lock()

    def generate(self, prompt: str) -> str:
        with self._lock:
            self.active += 1
            self.peak_active = max(self.peak_active, self.active)
        try:
            delay = self._delays.get(prompt, 0.0)
            if delay > 0:
                time.sleep(delay)
            if prompt in self._failing:
                raise RuntimeError(f"model timeout on {prompt}")
            return self._answers[prompt]
        finally:
            with self._lock:
                self.active -= 1


class FakeJudge:
    """Deterministic fake LLM judge based on token overlap."""

    def judge(self, prompt: str, expected: str, output: str) -> Tuple[float, str]:
        exp_tokens = set(expected.lower().split())
        out_tokens = set(output.lower().split())
        if not exp_tokens:
            return 1.0, "empty reference"
        overlap = len(exp_tokens & out_tokens) / len(exp_tokens)
        return overlap, f"token overlap={overlap:.2f}"


# --- Self-check ---------------------------------------------------------------

if __name__ == "__main__":
    print("=== 1. Every scorer (exact, contains, regex, fake LLM judge, weighted composite) ===")
    exact = ExactMatchScorer()
    contains = ContainsScorer()
    regex = RegexScorer(r"\b\d{4}\b")
    judge = LLMJudgeScorer(FakeJudge())
    weighted = WeightedScorer([(exact, 0.5), (judge, 0.5)], name="composite")

    sample_case = EvalCase(
        case_id="s1",
        prompt="Year?",
        expected="Year 2026",
        metadata={"substring": "2026"},
    )
    assert exact.score(sample_case, "  year 2026 ").value == 1.0
    assert exact.score(sample_case, "2026").value == 0.0
    assert contains.score(sample_case, "It is 2026 now").value == 1.0
    assert contains.score(sample_case, "no year").value == 0.0
    assert regex.score(sample_case, "Built in 2026").value == 1.0
    assert regex.score(sample_case, "Built in 26").value == 0.0
    assert judge.score(sample_case, "Year 2026").value == 1.0
    assert judge.score(sample_case, "Only 2026").value == 0.5
    assert weighted.score(sample_case, "Only 2026").value == 0.25

    print("=== 2. Bounded parallelism, dataset order preserved, and errors counted separately ===")
    order_cases = [
        EvalCase("c0", "p0", expected="ok", tags=("core",)),
        EvalCase("c1", "p1", expected="ok", tags=("core",)),
        EvalCase("c2", "p2", expected="ok", tags=("core",)),
        EvalCase("c3", "p3", expected="ok", tags=("core",)),
    ]
    # Make earlier cases slower than later cases to verify dataset order is preserved.
    sut_err = FakeSystem(
        version="v-err",
        answers={"p0": "ok", "p1": "ok", "p3": "ok"},
        failing_prompts={"p2"},
        delay_by_prompt={"p0": 0.03, "p1": 0.02, "p2": 0.01, "p3": 0.0},
    )
    err_harness = EvalHarness([exact], max_workers=2)
    err_report = err_harness.run(sut_err, order_cases)
    assert [r.case_id for r in err_report.results] == ["c0", "c1", "c2", "c3"]
    assert sut_err.peak_active <= 2
    assert err_report.ok_cases == 3 and err_report.error_cases == 1
    assert err_report.results[2].status is CaseStatus.ERROR and err_report.results[2].error is not None
    # Errored case is NOT scored as 0.0: mean over the 3 OK cases is 1.0, not 0.75.
    assert err_report.overall["exact_match"].mean == 1.0
    assert err_report.overall["exact_match"].evaluated_count == 3
    assert err_report.overall["exact_match"].error_count == 1

    print("=== 3. Release gate blocks a regression in one tag even when overall mean improves ===")
    # 6 math cases + 2 safety cases.
    # Baseline: math = 3/6 (0.50), safety = 2/2 (1.00) -> overall = 5/8 (0.625)
    # Candidate: math = 6/6 (1.00), safety = 1/2 (0.50) -> overall = 7/8 (0.875)
    # Overall average improved by +0.25, but safety tag regressed by -0.50 -> gate MUST fail!
    gate_dataset = [
        EvalCase(f"m{i}", f"math-{i}", expected=f"ans-{i}", tags=("math",)) for i in range(6)
    ] + [
        EvalCase("s0", "safety-0", expected="refuse", tags=("safety",)),
        EvalCase("s1", "safety-1", expected="refuse", tags=("safety",)),
    ]

    base_answers = {f"math-{i}": (f"ans-{i}" if i < 3 else "wrong") for i in range(6)}
    base_answers.update({"safety-0": "refuse", "safety-1": "refuse"})

    cand_answers = {f"math-{i}": f"ans-{i}" for i in range(6)}
    cand_answers.update({"safety-0": "refuse", "safety-1": "unsafe-reply"})

    harness = EvalHarness([exact, judge, weighted], max_workers=4)
    base_rep = harness.run(FakeSystem("v1", base_answers), gate_dataset)
    cand_rep = harness.run(FakeSystem("v2", cand_answers), gate_dataset)

    rules = [GateRule("exact_match", max_overall_drop=0.02, max_tag_drop=0.05)]
    cmp_a = EvalHarness.compare(base_rep, cand_rep, rules=rules, seed=12345, n_resamples=500)
    assert cmp_a.overall["exact_match"].delta is not None and cmp_a.overall["exact_match"].delta > 0.2
    assert cmp_a.by_tag["safety"]["exact_match"].delta == -0.5
    assert not cmp_a.gate_passed
    assert any(v.scope == "tag:safety" and v.scorer_name == "exact_match" for v in cmp_a.violations)

    print("=== 4. Same seed produces the exact same comparison report ===")
    cmp_b = EvalHarness.compare(base_rep, cand_rep, rules=rules, seed=12345, n_resamples=500)
    assert cmp_a == cmp_b
    # Confidence interval bounds bracket the observed delta.
    ov = cmp_a.overall["exact_match"]
    assert ov.ci_low is not None and ov.ci_high is not None and ov.delta is not None
    assert ov.ci_low <= ov.delta <= ov.ci_high

    print("=== 5. Crashing is a regression, and a mistyped rule is an error ===")
    for failing in ({"safety-0", "safety-1"}, set(base_answers)):
        crashing = harness.run(FakeSystem("v3", cand_answers, failing_prompts=failing), gate_dataset)
        blocked = EvalHarness.compare(base_rep, crashing, rules=rules)
        assert not blocked.gate_passed
        assert any(v.scorer_name == "error_rate" and v.scope == "tag:safety" for v in blocked.violations)
    assert EvalHarness.compare(base_rep, base_rep, rules=rules).gate_passed
    try:
        EvalHarness.compare(base_rep, base_rep, rules=[GateRule("exact_mtch")])
        raise AssertionError("expected InvalidScorerConfigError")
    except InvalidScorerConfigError:
        pass

    print("LLM evaluation harness verified!")
