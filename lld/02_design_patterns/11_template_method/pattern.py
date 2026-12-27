"""
Template Method Pattern (Behavioral) - SDE-III Implementation
Scenario: Structured Data Ingestion Pipeline (CSV & JSON pipelines).

The abstract base class defines the invariant skeleton (`run()`, marked @final):
validate -> extract -> transform -> before_load hook -> load -> on_complete hook.
Subclasses implement only the format-specific steps and optional hooks without
duplicating orchestration, stage tracking, or error reporting.
"""

from __future__ import annotations

import csv
import io
import json
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, final


class IngestionError(Exception):
    """Base error for data ingestion pipelines."""


class SourceValidationError(IngestionError):
    """Raised when the raw source payload is blank or malformed."""


class RecordTransformError(IngestionError):
    """Raised when an extracted record violates required schema rules."""


@dataclass(frozen=True)
class IngestionReport:
    pipeline_name: str
    extracted_count: int
    loaded_count: int
    stages_run: tuple[str, ...]


class DataIngestionPipeline(ABC):
    """
    Abstract base class owning the fixed algorithm skeleton (Hollywood Principle:
    "Don't call us, we'll call you").
    """

    @final
    def run(self, raw_source: str) -> IngestionReport:
        stages: list[str] = []
        current_stage = "validate"
        try:
            stages.append(current_stage)
            self._validate_source(raw_source)

            current_stage = "extract"
            stages.append(current_stage)
            raw_records = self.extract(raw_source)

            current_stage = "transform"
            stages.append(current_stage)
            cleaned = self.transform(raw_records)

            current_stage = "before_load"
            stages.append(current_stage)
            self.before_load(cleaned)

            current_stage = "load"
            stages.append(current_stage)
            loaded = self.load(cleaned)
        except Exception as exc:
            self.on_error(current_stage, exc)
            raise

        report = IngestionReport(
            pipeline_name=self.__class__.__name__,
            extracted_count=len(raw_records),
            loaded_count=loaded,
            stages_run=tuple(stages),
        )
        self.on_complete(report)
        return report

    def _validate_source(self, raw_source: str) -> None:
        if not isinstance(raw_source, str) or not raw_source.strip():
            raise SourceValidationError("raw_source must be a non-empty string")

    # --- Primitive abstract steps subclasses MUST implement ---
    @abstractmethod
    def extract(self, raw_source: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def transform(self, records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]: ...

    @abstractmethod
    def load(self, records: Sequence[Mapping[str, Any]]) -> int: ...

    # --- Optional hooks with safe no-op defaults ---
    def before_load(self, records: Sequence[Mapping[str, Any]]) -> None:
        pass

    def on_complete(self, report: IngestionReport) -> None:
        pass

    def on_error(self, stage: str, error: Exception) -> None:
        pass


class CsvUserPipeline(DataIngestionPipeline):
    """Ingests CSV user rows, normalizes emails, and stores deduplicated users."""

    def __init__(self) -> None:
        self.stored_users: dict[str, dict[str, str]] = {}
        self.errors_seen: list[tuple[str, str]] = []

    def extract(self, raw_source: str) -> list[dict[str, Any]]:
        reader = csv.DictReader(io.StringIO(raw_source.strip()))
        if not reader.fieldnames or {"id", "email"} - set(reader.fieldnames):
            raise SourceValidationError("CSV must include 'id' and 'email' headers")
        return [dict(row) for row in reader]

    def transform(self, records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for idx, rec in enumerate(records):
            uid = str(rec.get("id", "")).strip()
            email = str(rec.get("email", "")).strip().lower()
            if not uid or "@" not in email:
                raise RecordTransformError(f"row {idx}: invalid id={uid!r} or email={email!r}")
            out.append({"id": uid, "email": email})
        return out

    def load(self, records: Sequence[Mapping[str, Any]]) -> int:
        count = 0
        for rec in records:
            self.stored_users[rec["id"]] = dict(rec)
            count += 1
        return count

    def on_error(self, stage: str, error: Exception) -> None:
        self.errors_seen.append((stage, str(error)))


class JsonEventPipeline(DataIngestionPipeline):
    """Ingests JSON event arrays, drops debug noise, and writes events to a sink."""

    def __init__(self, *, max_batch_size: int = 100) -> None:
        self._max_batch_size = max_batch_size
        self.stored_events: list[dict[str, Any]] = []
        self.completed_reports: list[IngestionReport] = []

    def extract(self, raw_source: str) -> list[dict[str, Any]]:
        try:
            parsed = json.loads(raw_source)
        except json.JSONDecodeError as exc:
            raise SourceValidationError(f"invalid JSON: {exc}") from exc
        if not isinstance(parsed, list):
            raise SourceValidationError("JSON root must be a list of objects")
        return parsed

    def transform(self, records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        cleaned: list[dict[str, Any]] = []
        for rec in records:
            if not isinstance(rec, Mapping) or "type" not in rec:
                raise RecordTransformError("every event must be a dict with 'type'")
            if rec["type"] == "debug":
                continue  # filter out debug events
            cleaned.append({"type": str(rec["type"]), "payload": rec.get("payload")})
        return cleaned

    def before_load(self, records: Sequence[Mapping[str, Any]]) -> None:
        if len(records) > self._max_batch_size:
            raise IngestionError(f"batch size {len(records)} exceeds max {self._max_batch_size}")

    def load(self, records: Sequence[Mapping[str, Any]]) -> int:
        self.stored_events.extend(dict(r) for r in records)
        return len(records)

    def on_complete(self, report: IngestionReport) -> None:
        self.completed_reports.append(report)


if __name__ == "__main__":
    # 1. CSV pipeline follows fixed skeleton and normalizes records
    csv_pipe = CsvUserPipeline()
    r_csv = csv_pipe.run("id,email\n1,Alice@Example.com\n2,bob@example.com\n")
    assert r_csv.extracted_count == 2 and r_csv.loaded_count == 2
    assert r_csv.stages_run == ("validate", "extract", "transform", "before_load", "load")
    assert csv_pipe.stored_users["1"]["email"] == "alice@example.com"

    # 2. JSON pipeline filters debug events and fires on_complete hook
    json_pipe = JsonEventPipeline(max_batch_size=5)
    r_json = json_pipe.run('[{"type": "debug"}, {"type": "purchase", "payload": 42}]')
    assert r_json.extracted_count == 2 and r_json.loaded_count == 1
    assert len(json_pipe.completed_reports) == 1

    # 3. Edge case: empty valid inputs (header-only CSV / empty JSON array) succeed cleanly with 0 loaded
    r_empty_csv = csv_pipe.run("id,email\n")
    assert r_empty_csv.extracted_count == 0 and r_empty_csv.loaded_count == 0
    r_empty_json = json_pipe.run("[]")
    assert r_empty_json.extracted_count == 0 and r_empty_json.loaded_count == 0

    # 4. Edge case: malformed input aborts before load(), triggers on_error with exact stage, and propagates
    csv_fail = CsvUserPipeline()
    try:
        csv_fail.run("id,email\n1,not-an-email\n")
        raise AssertionError("invalid email must fail in transform stage")
    except RecordTransformError:
        pass
    assert csv_fail.stored_users == {}
    assert len(csv_fail.errors_seen) == 1 and csv_fail.errors_seen[0][0] == "transform"

    # 5. Edge case: before_load hook aborts oversized batch before load() writes anything
    tiny_json = JsonEventPipeline(max_batch_size=1)
    try:
        tiny_json.run('[{"type": "a"}, {"type": "b"}]')
        raise AssertionError("before_load hook must abort oversized batch")
    except IngestionError:
        pass
    assert tiny_json.stored_events == []

    # 6. Edge case: incomplete subclass missing abstractmethod cannot be instantiated
    class IncompletePipeline(DataIngestionPipeline):
        def extract(self, raw_source: str) -> list[dict[str, Any]]:
            return []

    try:
        IncompletePipeline()  # type: ignore[abstract]
        raise AssertionError("incomplete ABC subclass must raise TypeError")
    except TypeError:
        pass

    print("Template Method pattern verified!")
