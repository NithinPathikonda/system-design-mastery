"""
ML Pipeline DAG Runner - AI/ML Machine Coding Solution

Builds validated step DAGs (Builder), executes independent branches in parallel
with bounded concurrency, retries transient failures with per-step backoff,
isolates failures by skipping descendants while unrelated branches finish,
caches outputs by (code_version, params, inputs) hash, and emits run events.
"""

from __future__ import annotations
from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from enum import Enum
import hashlib
import logging
import pickle
import threading
import time
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Protocol, Sequence, Set, Tuple

Clock = Callable[[], float]
logger = logging.getLogger(__name__)
Sleeper = Callable[[float], None]
StepFn = Callable[[Mapping[str, Any], Mapping[str, Any]], Any]


# --- Exceptions ---------------------------------------------------------------

class PipelineError(Exception):
    """Base error for the ML pipeline DAG runner."""


class DuplicateStepError(PipelineError):
    """Raised when two steps share the same name."""


class MissingDependencyError(PipelineError):
    """Raised when a step depends on a step that is not defined."""


class CycleDetectedError(PipelineError):
    """Raised when the pipeline dependency graph contains a cycle."""


class InvalidConfigError(PipelineError):
    """Raised when retry or concurrency parameters are invalid."""


# --- Value objects & state ----------------------------------------------------

class StepStatus(Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    CACHED = "CACHED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 1
    backoff_s: float = 0.05
    backoff_multiplier: float = 2.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise InvalidConfigError("max_attempts must be >= 1")
        if self.backoff_s < 0.0:
            raise InvalidConfigError("backoff_s must be >= 0")
        if self.backoff_multiplier < 1.0:
            raise InvalidConfigError("backoff_multiplier must be >= 1.0")


@dataclass(frozen=True)
class StepSpec:
    name: str
    fn: StepFn
    deps: Tuple[str, ...] = ()
    code_version: str = "v1"
    params: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    retry: RetryPolicy = RetryPolicy()


@dataclass(frozen=True)
class StepResult:
    step_name: str
    status: StepStatus
    output: Any = None
    attempts: int = 0
    cache_key: Optional[str] = None
    error: Optional[str] = None
    blob: Optional[bytes] = field(default=None, repr=False)  # serialized output handed to children


@dataclass(frozen=True)
class RunEvent:
    timestamp: float
    step_name: str
    status: StepStatus
    attempt: int
    detail: str


EventListener = Callable[[RunEvent], None]


@dataclass(frozen=True)
class PipelineRunResult:
    results: Mapping[str, StepResult]
    execution_order: Tuple[str, ...]
    events: Tuple[RunEvent, ...]

    @property
    def succeeded(self) -> bool:
        return all(r.status in (StepStatus.SUCCEEDED, StepStatus.CACHED) for r in self.results.values())


# --- Cache strategy -----------------------------------------------------------

class StepCache(Protocol):
    def get(self, key: str) -> Optional[bytes]: ...
    def put(self, key: str, blob: bytes) -> None: ...


class InMemoryStepCache:
    """
    Thread-safe content-addressed step cache. It holds serialized bytes, not live objects,
    so a step that mutates its input cannot corrupt the cache or a sibling step.
    """

    def __init__(self) -> None:
        self._store: Dict[str, bytes] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[bytes]:
        with self._lock:
            return self._store.get(key)

    def put(self, key: str, blob: bytes) -> None:
        with self._lock:
            self._store[key] = blob


def canonical(value: Any) -> str:
    """
    Stable text form of a parameter. Types are kept, so 1 and "1" stay different.
    Unknown objects are rejected: their repr may shorten or hide the data, and two
    different values with one repr would silently share a cache entry.
    """
    if value is None or isinstance(value, (bool, int, float, str, bytes)):
        return f"{type(value).__name__}:{value!r}"
    if isinstance(value, (list, tuple)):
        return f"{type(value).__name__}[{','.join(canonical(v) for v in value)}]"
    if isinstance(value, (set, frozenset)):
        return f"set[{','.join(sorted(canonical(v) for v in value))}]"
    if isinstance(value, Mapping):
        pairs = sorted(f"{canonical(k)}={canonical(v)}" for k, v in value.items())
        return f"map[{','.join(pairs)}]"
    raise InvalidConfigError(f"parameter type '{type(value).__name__}' cannot be hashed safely")


def compute_cache_key(step: StepSpec, input_blobs: Mapping[str, bytes]) -> str:
    digests = {name: hashlib.sha256(blob).hexdigest() for name, blob in input_blobs.items()}
    raw = canonical([step.name, step.code_version, step.params, digests])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# --- Validated DAG & Builder --------------------------------------------------

@dataclass(frozen=True)
class Pipeline:
    steps: Mapping[str, StepSpec]
    children: Mapping[str, Tuple[str, ...]]
    topological_order: Tuple[str, ...]


class PipelineBuilder:
    """Builds and validates an immutable DAG before anything runs."""

    def __init__(self) -> None:
        self._steps: Dict[str, StepSpec] = {}

    def add_step(
        self,
        name: str,
        fn: StepFn,
        deps: Iterable[str] = (),
        code_version: str = "v1",
        params: Optional[Mapping[str, Any]] = None,
        retry: Optional[RetryPolicy] = None,
    ) -> PipelineBuilder:
        if not name:
            raise InvalidConfigError("step name must be non-empty")
        if name in self._steps:
            raise DuplicateStepError(f"duplicate step '{name}'")
        canonical(params or {})  # reject unhashable parameters now, not in the middle of a run
        dep_tuple = tuple(dict.fromkeys(deps))
        self._steps[name] = StepSpec(
            name=name,
            fn=fn,
            deps=dep_tuple,
            code_version=code_version,
            params=MappingProxyType(dict(params or {})),
            retry=retry or RetryPolicy(),
        )
        return self

    def build(self) -> Pipeline:
        # 1. Reject missing dependencies up front.
        for step in self._steps.values():
            for dep in step.deps:
                if dep not in self._steps:
                    raise MissingDependencyError(
                        f"step '{step.name}' depends on unknown step '{dep}'"
                    )

        # 2. Kahn's topological sort detects cycles before any step executes.
        children: Dict[str, List[str]] = {name: [] for name in self._steps}
        in_degree: Dict[str, int] = {name: len(spec.deps) for name, spec in self._steps.items()}
        for name, spec in self._steps.items():
            for dep in spec.deps:
                children[dep].append(name)

        queue: deque[str] = deque(sorted(n for n, deg in in_degree.items() if deg == 0))
        topo: List[str] = []
        while queue:
            node = queue.popleft()
            topo.append(node)
            for child in sorted(children[node]):
                in_degree[child] -= 1
                if in_degree[child] == 0:
                    queue.append(child)

        if len(topo) != len(self._steps):
            in_cycle = sorted(set(self._steps.keys()) - set(topo))
            raise CycleDetectedError(f"cycle detected involving steps: {', '.join(in_cycle)}")

        return Pipeline(
            steps=MappingProxyType(dict(self._steps)),
            children=MappingProxyType({k: tuple(v) for k, v in children.items()}),
            topological_order=tuple(topo),
        )


# --- DAG Runner ---------------------------------------------------------------

class DAGRunner:
    """
    Executes a validated Pipeline with bounded parallelism, per-step retries,
    failure isolation, content-addressed caching, and observer events.
    """

    def __init__(
        self,
        max_workers: int = 4,
        cache: Optional[StepCache] = None,
        clock: Clock = time.monotonic,
        sleep: Sleeper = time.sleep,
    ) -> None:
        if max_workers < 1:
            raise InvalidConfigError("max_workers must be >= 1")
        self._max_workers = max_workers
        self._cache = cache if cache is not None else InMemoryStepCache()
        self._clock = clock
        self._sleep = sleep
        self._listeners: List[EventListener] = []
        self._lock = threading.Lock()

    def add_listener(self, listener: EventListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def _run_single_step(
        self,
        step: StepSpec,
        input_blobs: Mapping[str, bytes],
        emit: Callable[[StepStatus, int, str], None],
    ) -> StepResult:
        cache_key = compute_cache_key(step, input_blobs)
        blob = self._cache.get(cache_key)
        if blob is not None:
            emit(StepStatus.CACHED, 0, f"cache hit {cache_key[:12]}")
            return StepResult(step.name, StepStatus.CACHED, output=pickle.loads(blob), cache_key=cache_key, blob=blob)

        last_err = ""
        for attempt in range(1, step.retry.max_attempts + 1):
            emit(StepStatus.RUNNING, attempt, f"attempt {attempt}/{step.retry.max_attempts}")
            try:
                # Runs outside all locks. Every attempt gets its own fresh copy of the inputs.
                # Pickle is only safe for data this pipeline wrote itself.
                inputs = MappingProxyType({name: pickle.loads(b) for name, b in input_blobs.items()})
                output = step.fn(inputs, step.params)
                blob = pickle.dumps(output)
            except Exception as err:
                last_err = str(err)
                if attempt < step.retry.max_attempts:
                    delay = step.retry.backoff_s * (step.retry.backoff_multiplier ** (attempt - 1))
                    self._sleep(delay)
            else:
                self._cache.put(cache_key, blob)
                emit(StepStatus.SUCCEEDED, attempt, f"cached under {cache_key[:12]}")
                return StepResult(
                    step.name, StepStatus.SUCCEEDED, output=output, attempts=attempt, cache_key=cache_key, blob=blob
                )

        emit(StepStatus.FAILED, step.retry.max_attempts, last_err)
        return StepResult(
            step.name,
            StepStatus.FAILED,
            output=None,
            attempts=step.retry.max_attempts,
            cache_key=cache_key,
            error=last_err,
        )

    def run(self, pipeline: Pipeline) -> PipelineRunResult:
        results: Dict[str, StepResult] = {}
        remaining_deps: Dict[str, int] = {name: len(spec.deps) for name, spec in pipeline.steps.items()}
        skipped: Set[str] = set()
        execution_order: List[str] = []
        event_log: List[RunEvent] = []
        event_lock = threading.Lock()

        def emit_threadsafe(step_name: str, status: StepStatus, attempt: int, detail: str) -> None:
            event = RunEvent(self._clock(), step_name, status, attempt, detail)
            with event_lock:
                event_log.append(event)
            with self._lock:
                listeners = tuple(self._listeners)
            for listener in listeners:
                try:
                    listener(event)
                except Exception:
                    logger.exception("run event listener failed")  # observers must not stop the run

        def mark_descendants_skipped(failed_step: str) -> None:
            queue = deque(pipeline.children[failed_step])
            while queue:
                child = queue.popleft()
                if child in skipped or child in results:
                    continue
                skipped.add(child)
                results[child] = StepResult(
                    child, StepStatus.SKIPPED, error=f"upstream step '{failed_step}' failed"
                )
                emit_threadsafe(child, StepStatus.SKIPPED, 0, f"skipped due to '{failed_step}'")
                queue.extend(pipeline.children[child])

        pending: Dict[Future[StepResult], str] = {}

        with ThreadPoolExecutor(max_workers=self._max_workers) as pool:
            def submit_ready(names: Iterable[str]) -> None:
                for name in names:
                    if name in skipped or name in results:
                        continue
                    spec = pipeline.steps[name]
                    input_blobs = {dep: results[dep].blob for dep in spec.deps}
                    fut = pool.submit(
                        self._run_single_step,
                        spec,
                        input_blobs,
                        lambda st, att, det, n=name: emit_threadsafe(n, st, att, det),
                    )
                    pending[fut] = name

            initial_ready = [n for n in pipeline.topological_order if remaining_deps[n] == 0]
            submit_ready(initial_ready)

            while pending:
                done, _ = wait(pending.keys(), return_when=FIRST_COMPLETED)
                newly_ready: List[str] = []
                for fut in done:
                    step_name = pending.pop(fut)
                    res = fut.result()
                    results[step_name] = res
                    execution_order.append(step_name)
                    if res.status is StepStatus.FAILED:
                        mark_descendants_skipped(step_name)
                    else:
                        for child in pipeline.children[step_name]:
                            if child in skipped:
                                continue
                            remaining_deps[child] -= 1
                            if remaining_deps[child] == 0:
                                newly_ready.append(child)
                submit_ready(newly_ready)

        return PipelineRunResult(
            results=MappingProxyType(results),
            execution_order=tuple(execution_order),
            events=tuple(event_log),
        )


# --- Self-check ---------------------------------------------------------------

if __name__ == "__main__":
    print("=== 1. Reject cycles and missing dependencies before anything runs ===")
    ran_on_invalid = [0]

    def should_not_run(_inputs: Mapping[str, Any], _params: Mapping[str, Any]) -> int:
        ran_on_invalid[0] += 1
        return 1

    try:
        (
            PipelineBuilder()
            .add_step("a", should_not_run, deps=("b",))
            .add_step("b", should_not_run, deps=("c",))
            .add_step("c", should_not_run, deps=("a",))
            .build()
        )
        raise AssertionError("expected CycleDetectedError")
    except CycleDetectedError:
        assert ran_on_invalid[0] == 0

    try:
        PipelineBuilder().add_step("train", should_not_run, deps=("missing_prep",)).build()
        raise AssertionError("expected MissingDependencyError")
    except MissingDependencyError:
        assert ran_on_invalid[0] == 0

    print("=== 2. Dependency order, true parallel overlap, and bounded parallelism ===")
    overlap_barrier = threading.Barrier(2, timeout=2.0)
    active = [0]
    peak_active = [0]
    active_lock = threading.Lock()

    def track_concurrency(fn: StepFn) -> StepFn:
        def wrapped(inputs: Mapping[str, Any], params: Mapping[str, Any]) -> Any:
            with active_lock:
                active[0] += 1
                peak_active[0] = max(peak_active[0], active[0])
            try:
                return fn(inputs, params)
            finally:
                with active_lock:
                    active[0] -= 1

        return wrapped

    def ingest(_inputs: Mapping[str, Any], params: Mapping[str, Any]) -> int:
        return int(params["rows"])

    def feat_a(inputs: Mapping[str, Any], _params: Mapping[str, Any]) -> int:
        overlap_barrier.wait()  # proves feat_a and feat_b genuinely overlap in parallel
        return inputs["ingest"] + 10

    def feat_b(inputs: Mapping[str, Any], _params: Mapping[str, Any]) -> int:
        overlap_barrier.wait()
        return inputs["ingest"] * 2

    def feat_c(inputs: Mapping[str, Any], _params: Mapping[str, Any]) -> int:
        time.sleep(0.02)
        return inputs["ingest"] + 1

    def train(inputs: Mapping[str, Any], params: Mapping[str, Any]) -> Dict[str, Any]:
        return {
            "score": inputs["feat_a"] + inputs["feat_b"] + inputs["feat_c"],
            "lr": params["lr"],
        }

    dag = (
        PipelineBuilder()
        .add_step("ingest", track_concurrency(ingest), params={"rows": 100})
        .add_step("feat_a", track_concurrency(feat_a), deps=("ingest",))
        .add_step("feat_b", track_concurrency(feat_b), deps=("ingest",))
        .add_step("feat_c", track_concurrency(feat_c), deps=("ingest",))
        .add_step("train", track_concurrency(train), deps=("feat_a", "feat_b", "feat_c"), params={"lr": 0.01})
        .build()
    )

    observed_events: List[RunEvent] = []
    runner = DAGRunner(max_workers=2)
    runner.add_listener(observed_events.append)
    run1 = runner.run(dag)
    assert run1.succeeded
    assert run1.results["train"].output == {"score": 110 + 200 + 101, "lr": 0.01}
    assert run1.execution_order[0] == "ingest" and run1.execution_order[-1] == "train"
    assert peak_active[0] == 2  # overlapped (== 2) AND bounded by max_workers (<= 2)
    assert any(e.status is StepStatus.SUCCEEDED and e.step_name == "train" for e in observed_events)

    print("=== 3. Retries with backoff and failure isolation ===")
    flaky_attempts = [0]
    sleeps: List[float] = []
    skipped_called = [0]

    def flaky(_inputs: Mapping[str, Any], _params: Mapping[str, Any]) -> str:
        flaky_attempts[0] += 1
        if flaky_attempts[0] < 3:
            raise RuntimeError("transient glitch")
        return "ok-on-3rd"

    def always_fails(_inputs: Mapping[str, Any], _params: Mapping[str, Any]) -> str:
        raise RuntimeError("corrupt shard")

    def downstream_of_fail(_inputs: Mapping[str, Any], _params: Mapping[str, Any]) -> str:
        skipped_called[0] += 1
        return "never"

    def unrelated_branch(_inputs: Mapping[str, Any], _params: Mapping[str, Any]) -> str:
        return "independent-ok"

    iso_dag = (
        PipelineBuilder()
        .add_step("flaky", flaky, retry=RetryPolicy(max_attempts=3, backoff_s=0.1, backoff_multiplier=2.0))
        .add_step("bad", always_fails, retry=RetryPolicy(max_attempts=2, backoff_s=0.05))
        .add_step("bad_child", downstream_of_fail, deps=("bad",))
        .add_step("bad_grandchild", downstream_of_fail, deps=("bad_child",))
        .add_step("healthy", unrelated_branch, deps=("flaky",))
        .build()
    )

    iso_run = DAGRunner(max_workers=3, sleep=sleeps.append).run(iso_dag)
    assert not iso_run.succeeded
    assert iso_run.results["flaky"].status is StepStatus.SUCCEEDED and iso_run.results["flaky"].attempts == 3
    assert iso_run.results["healthy"].status is StepStatus.SUCCEEDED
    assert iso_run.results["bad"].status is StepStatus.FAILED and iso_run.results["bad"].attempts == 2
    assert iso_run.results["bad_child"].status is StepStatus.SKIPPED
    assert iso_run.results["bad_grandchild"].status is StepStatus.SKIPPED
    assert skipped_called[0] == 0
    assert sorted(sleeps) == [0.05, 0.1, 0.2]

    print("=== 4. Second run is fully cached; parameter change re-runs only step & descendants ===")
    exec_counts: Dict[str, int] = {"load": 0, "featurize": 0, "train": 0, "eval": 0, "side": 0}
    count_lock = threading.Lock()

    def counted(name: str, fn: StepFn) -> StepFn:
        def wrapped(inputs: Mapping[str, Any], params: Mapping[str, Any]) -> Any:
            with count_lock:
                exec_counts[name] += 1
            return fn(inputs, params)

        return wrapped

    def build_cache_dag(scale: int) -> Pipeline:
        return (
            PipelineBuilder()
            .add_step("load", counted("load", lambda _i, p: p["base"]), params={"base": 10})
            .add_step("featurize", counted("featurize", lambda i, p: i["load"] * p["scale"]),
                      deps=("load",), params={"scale": scale})
            .add_step("train", counted("train", lambda i, _p: i["featurize"] + 5), deps=("featurize",))
            .add_step("eval", counted("eval", lambda i, _p: i["train"] * 2), deps=("train",))
            .add_step("side", counted("side", lambda i, _p: i["load"] + 1), deps=("load",))
            .build()
        )

    shared_cache = InMemoryStepCache()
    cached_runner = DAGRunner(max_workers=4, cache=shared_cache)

    r1 = cached_runner.run(build_cache_dag(scale=2))
    assert r1.succeeded and r1.results["eval"].output == ((10 * 2) + 5) * 2
    assert exec_counts == {"load": 1, "featurize": 1, "train": 1, "eval": 1, "side": 1}

    # Second run with identical graph: every single step must be a cache hit.
    r2 = cached_runner.run(build_cache_dag(scale=2))
    assert r2.succeeded
    assert all(res.status is StepStatus.CACHED for res in r2.results.values())
    assert exec_counts == {"load": 1, "featurize": 1, "train": 1, "eval": 1, "side": 1}

    # Changing one parameter on `featurize` re-runs only `featurize`, `train`, and `eval`.
    r3 = cached_runner.run(build_cache_dag(scale=3))
    assert r3.succeeded and r3.results["eval"].output == ((10 * 3) + 5) * 2
    assert r3.results["load"].status is StepStatus.CACHED
    assert r3.results["side"].status is StepStatus.CACHED
    assert r3.results["featurize"].status is StepStatus.SUCCEEDED
    assert r3.results["train"].status is StepStatus.SUCCEEDED
    assert r3.results["eval"].status is StepStatus.SUCCEEDED
    assert exec_counts == {"load": 1, "featurize": 2, "train": 2, "eval": 2, "side": 1}

    print("=== 5. Cache never mixes up look-alike data and is safe from mutation ===")
    def two_step(first: StepFn, second: StepFn, params: Mapping[str, Any]) -> Pipeline:
        return (
            PipelineBuilder()
            .add_step("load", first, params=params)
            .add_step("use", second, deps=("load",))
            .build()
        )

    class Table:
        """Like a large array: its repr hides the data."""

        def __init__(self, value: int) -> None:
            self.value = value

        def __repr__(self) -> str:
            return "<Table ...>"

    lookalike = DAGRunner()
    for value in (1, 2):
        out = lookalike.run(two_step(lambda _i, p: Table(p["v"]), lambda i, _p: i["load"].value * 10, {"v": value}))
        assert out.results["use"].output == value * 10

    mutating = two_step(lambda _i, _p: [1, 2], lambda i, _p: i["load"].append(9), {})
    mut_runner = DAGRunner()
    for _ in range(2):
        assert mut_runner.run(mutating).results["load"].output == [1, 2]

    assert canonical({1: 0}) != canonical({"1": 0})
    try:
        PipelineBuilder().add_step("x", should_not_run, params={"t": Table(1)})
        raise AssertionError("expected InvalidConfigError")
    except InvalidConfigError:
        pass

    logger.disabled = True  # keep the expected error out of the demo output

    def broken_listener(_event: RunEvent) -> None:
        raise RuntimeError("metrics sink is down")

    noisy = DAGRunner()
    noisy.add_listener(broken_listener)
    assert noisy.run(mutating).succeeded

    print("ML pipeline DAG runner verified!")
