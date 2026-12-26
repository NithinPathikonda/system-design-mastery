# Template Method Pattern (Behavioral)

## 1. In one minute
The Template Method pattern puts the **fixed skeleton of an algorithm** in a base class (`run()`), and lets subclasses fill in only the steps that vary (`extract()`, `transform()`, `load()`) plus optional hooks (`before_load()`, `on_complete()`, `on_error()`). This follows the **Hollywood Principle** ("don't call us, we'll call you"): the base class controls step ordering, validation, and error handling so every subclass obeys the exact same lifecycle without duplicating orchestration code.

---

## 2. How it works
Defined by the Gang of Four (*Design Patterns*, 1994), Template Method relies on **inheritance** to share an invariant algorithm structure:
- **Template Method** (`DataIngestionPipeline.run()`, annotated with `@typing.final` from Python 3.8+): executes `validate -> extract -> transform -> before_load -> load -> on_complete` in a fixed order and routes any failure to `on_error(stage, exc)` before re-raising.
- **Abstract primitive steps** (`@abstractmethod` `extract`, `transform`, `load`): mandatory steps every concrete subclass (`CsvUserPipeline`, `JsonEventPipeline`) must implement; Python's `abc.ABC` raises `TypeError` at instantiation if any are missing.
- **Optional hooks** (`before_load`, `on_complete`, `on_error`): concrete no-op defaults on the base class that subclasses override only when needed (e.g., `JsonEventPipeline.before_load` enforces `max_batch_size`).

```mermaid
flowchart TD
    Run["@final run(raw_source)"] --> Val[_validate_source]
    Val --> Ext["extract() [abstract]"]
    Ext --> Tr["transform() [abstract]"]
    Tr --> Pre["before_load() [hook]"]
    Pre --> Load["load() [abstract]"]
    Load --> Done["on_complete() [hook]"]
    Val -.->|error| Err["on_error(stage, exc) + raise"]
    Ext -.->|error| Err
    Tr -.->|error| Err
    Pre -.->|error| Err
    Load -.->|error| Err
```

Run the reference implementation:
```bash
python3 lld/02_design_patterns/11_template_method/pattern.py
```

---

## 3. Use cases
1. **ETL / data ingestion pipelines**: Enforcing a uniform `validate -> extract -> transform -> load -> audit` workflow across CSV, JSON, Parquet, and API connectors while keeping format parsing isolated in subclasses.
2. **Test frameworks (`unittest.TestCase`)**: Python's standard library `unittest.TestCase.run()` is a textbook Template Method calling `setUp()` -> `test_*()` -> `tearDown()` (guaranteeing cleanup even on failure).
3. **Evaluation harnesses and ML training loops**: Running a fixed sequence (validate dataset -> run cases in bounded parallel -> aggregate overall and by-tag metrics -> emit report) while letting subclasses customize case execution or scoring.
4. **HTTP / RPC server request lifecycles (Django class-based views, `http.server.BaseHTTPRequestHandler`)**: Base classes handle dispatch, headers, and error envelopes while subclasses override only `get()` or `post()`.

---

## 4. When not to use it
- **Steps need to be mixed and matched independently at runtime**: If you have 3 extractors × 4 transformers × 3 loaders, subclassing creates 36 subclasses! Use **Strategy** (composition: `Pipeline(extractor=..., transformer=..., loader=...)`) instead so components combine freely.
- **Deep inheritance hierarchies (3+ levels)**: Multi-level Template Method hierarchies become hard to trace ("yo-yo problem"—jumping up and down 4 parent classes to understand one call). Keep Template Method inheritance flat (at most 1 base class + concrete leaf subclasses).
- **The steps themselves don't share a stable sequence**: If subclass B needs to run `transform` *before* `extract`, the skeleton isn't actually invariant—forcing Template Method will produce awkward flag hacks.

---

## 5. Trade-offs

| Dimension | Template Method (Inheritance) | Strategy (Composition) |
| :--- | :--- | :--- |
| Mechanism | Subclass overrides abstract steps & hooks | Context delegates to injected `Protocol` objects |
| Control over step ordering | Strong — base class enforces exact sequence (`@final`) | Equally strong in a coordinator calling injected strategies |
| Combining independent variations | Poor — subclass explosion (`M × N`) | Excellent — pass any combination at runtime |
| Coupling | Tighter (subclass coupled to base class internals) | Loose (depends only on narrow `Protocol`s) |
| Simplicity for cohesive single-axis variants | Clean and concise (one class per format) | More small objects/wiring at call site |

---

## 6. What goes wrong
1. **Subclass overrides `run()` and silently skips validation or hooks**: In Python, `@typing.final` is checked by static type checkers (mypy/pyright), **not** enforced at runtime—a careless subclass can override `run()` and bypass `_validate_source()`.
   - *Fix*: Annotate `run()` with `@final` (caught in CI by mypy/pyright) and test invariant stages on subclasses (or use `__init_subclass__` to forbid overriding `run` at class-definition time if strict runtime enforcement is needed).
2. **Swallowing exceptions inside `on_error()`**: Calling `on_error()` and forgetting to `raise` makes a failed ingestion return a bogus success result.
   - *Fix*: Always re-raise the exception after `on_error()` logs or records metrics.
3. **Hook proliferation ("20 hooks in base class")**: Adding a new hook (`before_extract`, `after_extract`, `before_row`, `after_row`, ...) for every one-off subclass requirement turns the base class into an unreadable soup.
   - *Fix*: Keep hooks minimal and stable; if different pipelines need arbitrary per-stage plugins, switch to a **Chain of Responsibility / Middleware** pipeline or composed **Strategies**.
4. **Calling overridden methods from `__init__`**: Invoking an abstract hook inside `Base.__init__()` runs the subclass method *before* the subclass's own `__init__()` finishes initializing its attributes, causing `AttributeError`.
   - *Fix*: Never call overridable methods from `__init__`; run the template method explicitly after construction completes.

---

## 7. Interview questions

1. **Template Method vs. Strategy: when do you choose one over the other in an LLD interview?**
   - *Answer*: Both keep an algorithm's skeleton invariant while letting parts vary. Choose **Template Method** when the varying steps belong together as one cohesive format/variant (e.g., `CsvUserPipeline` owns CSV parsing + CSV row normalization) and you only vary along one axis. Choose **Strategy** (composition) when steps vary independently (`Extractor × Transformer × Loader`), need runtime swapping, or must be unit-tested in complete isolation.
   - *Follow-up*: Why do modern codebases favor Strategy over Template Method by default? Because composition avoids fragile base-class coupling and scales cleanly when a second axis of variation appears later.

2. **What is the "Hollywood Principle" and how does Template Method implement it?**
   - *Answer*: "Don't call us, we'll call you." Instead of subclasses calling a bunch of helper methods on a base class in whatever order they remember, the base class's `run()` method drives execution and calls down into subclass methods (`extract`, `transform`, `load`) at the exact right points.
   - *Follow-up*: How does this help enforce security or audit invariants? Validation (`_validate_source`) and audit logging (`on_complete`/`on_error`) live in one place in `run()`, so subclasses cannot forget to invoke them.

3. **In Python, does `@typing.final` actually stop a subclass from overriding `run()` at runtime?**
   - *Answer*: No—per PEP 591, `@typing.final` is a hint enforced by static type checkers (`mypy`, `pyright`), not the Python runtime interpreter. If you truly need a runtime check, you can enforce it inside `__init_subclass__` by verifying `"run" not in cls.__dict__`.
   - *Follow-up*: Does `abc.ABC` + `@abstractmethod` enforce checks at runtime? Yes—Python raises `TypeError` when you try to instantiate any concrete subclass that has not implemented all abstract methods.

4. **What is the difference between a *primitive step* (`@abstractmethod`) and a *hook* in Template Method?**
   - *Answer*: A **primitive step** (`extract`, `transform`, `load`) is mandatory—the algorithm cannot run without the subclass providing it. A **hook** (`before_load`, `on_complete`, `on_error`) has a sensible default implementation (often a no-op) on the base class so subclasses override it only if they need extra behavior at that lifecycle point.
   - *Follow-up*: What if a subclass overrides `on_complete()` and *that* raises an exception after `load()` already wrote data? Document clearly whether `on_complete()` is best-effort telemetry (wrapped in its own error handler) or part of the contract—in `pattern.py`, `on_complete()` runs outside the `try` block for ingestion stages so it does not falsely blame `"load"` in `on_error()`.

5. **Give a real example of Template Method in Python's standard library.**
   - *Answer*: `unittest.TestCase` (defines the test execution template: `setUp` -> test method -> `tearDown` -> `doCleanups`), `collections.abc.Sequence` (defines `__contains__`, `__iter__`, `__reversed__`, `index`, `count` in terms of abstract `__getitem__` and `__len__`), and `http.server.BaseHTTPRequestHandler`.
   - *Follow-up*: Notice how `collections.abc.Sequence` works—you only implement 2 methods (`__getitem__`, `__len__`) and get 5 methods for free! That's Template Method at its cleanest.
