"""
Logging Framework (Log4j-lite) - SDE-III Machine Coding Solution

Producer-consumer       : log calls only put a record on a queue; one thread does the I/O.
Chain of Responsibility : each handler writes the record if its level allows, then passes it on.
Strategy                : pluggable sinks and formatters.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import IntEnum
import io
import json
import os
import queue
import sys
import tempfile
import threading
import time
from typing import Callable, Dict, List, Mapping, Optional, Protocol, Sequence, TextIO, Tuple, Union


class LoggingError(Exception):
    """Base error for the logging framework."""


class LoggerClosedError(LoggingError):
    pass


def _require_positive_int(name: str, value: int) -> None:
    # queue.Queue(0) means "no limit", and NaN passes a plain `value <= 0` check
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise LoggingError(f"{name} must be a positive whole number")


class Level(IntEnum):
    DEBUG = 10
    INFO = 20
    WARN = 30
    ERROR = 40
    FATAL = 50


@dataclass(frozen=True)
class LogRecord:
    timestamp: float
    level: Level
    logger: str
    thread_id: int
    message: str
    context: Mapping[str, object] = field(default_factory=dict)


class Formatter(Protocol):
    def format(self, record: LogRecord) -> str: ...


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="milliseconds")


class TextFormatter:
    def format(self, record: LogRecord) -> str:
        extra = "".join(f" {k}={v}" for k, v in record.context.items())
        line = (f"{_iso(record.timestamp)} [{record.thread_id}] {record.level.name} "
                f"{record.logger} - {record.message}{extra}")
        # Escaping newlines in the whole line stops user input from forging extra log lines.
        return line.replace("\r", "\\r").replace("\n", "\\n")


class JsonFormatter:
    def format(self, record: LogRecord) -> str:
        # The context is nested, so a key such as "ts" or "level" cannot replace a real field.
        return json.dumps({"ts": _iso(record.timestamp), "level": record.level.name, "logger": record.logger,
                           "thread": record.thread_id, "message": record.message, "context": record.context}, default=str)


class Sink(Protocol):
    def write(self, line: str) -> None: ...
    def flush(self) -> None: ...
    def close(self) -> None: ...


class ConsoleSink:
    def __init__(self, stream: Optional[TextIO] = None) -> None:
        self._stream = stream or sys.stdout

    def write(self, line: str) -> None:
        self._stream.write(line + "\n")

    def flush(self) -> None:
        self._stream.flush()

    def close(self) -> None:
        self.flush()  # we did not open the console, so we do not close it


class FileSink(ConsoleSink):
    def __init__(self, path: str) -> None:
        super().__init__(open(path, "a", encoding="utf-8"))

    def close(self) -> None:
        self._stream.close()


class NetworkSink:
    """Batches lines. The transport is injected, for example an HTTP POST."""

    def __init__(self, send: Callable[[List[str]], None], batch_size: int = 100) -> None:
        _require_positive_int("batch_size", batch_size)
        self._send = send
        self._batch_size = batch_size
        self._batch: List[str] = []

    def write(self, line: str) -> None:
        self._batch.append(line)
        if len(self._batch) >= self._batch_size:
            self.flush()

    def flush(self) -> None:
        if self._batch:
            batch, self._batch = self._batch, []
            self._send(batch)

    def close(self) -> None:
        self.flush()


class Handler:
    """One link of the chain. A failing sink is counted, never raised.

    A handler belongs to one manager, because closing that manager closes its sink.
    """

    def __init__(self, min_level: Level, sink: Sink, formatter: Optional[Formatter] = None) -> None:
        self._min_level = min_level
        self._sink = sink
        self._formatter = formatter or TextFormatter()
        self._next: Optional[Handler] = None
        self.is_attached = False
        self.failures = 0

    def set_next(self, handler: Handler) -> Handler:
        self._next = handler
        return handler

    def handle(self, record: LogRecord) -> None:
        if record.level >= self._min_level:
            self._safely(lambda: self._sink.write(self._formatter.format(record)))
        if self._next:
            self._next.handle(record)

    def flush(self) -> None:
        self._safely(self._sink.flush)
        if self._next:
            self._next.flush()

    def close(self) -> None:
        self._safely(self._sink.close)
        if self._next:
            self._next.close()

    def _safely(self, action: Callable[[], None]) -> None:
        try:
            action()
        except Exception:
            self.failures += 1


_Item = Union[LogRecord, threading.Event, None]  # record, flush marker, or stop


class LogManager:
    """
    Owns the queue and the writer thread. The queue is bounded: when it is full,
    records are dropped and counted, because logging must never block the application.
    """

    def __init__(self, handlers: Sequence[Handler], level: Level = Level.INFO, capacity: int = 10_000,
                 clock: Callable[[], float] = time.time) -> None:
        if not handlers:
            raise LoggingError("at least one handler is required")
        _require_positive_int("capacity", capacity)
        # The same handler twice would make the chain a circle that never ends.
        if len({id(h) for h in handlers}) != len(handlers) or any(h.is_attached for h in handlers):
            raise LoggingError("a handler can be used only once")
        for handler in handlers:
            handler.is_attached = True
        for current, following in zip(handlers, handlers[1:]):
            current.set_next(following)
        self._head = handlers[0]
        self.level = level
        self._clock = clock
        self._queue: "queue.Queue[_Item]" = queue.Queue(capacity)
        self._loggers: Dict[str, Logger] = {}
        self._lock = threading.Lock()
        self._closed = False
        self.dropped = 0
        self._writer = threading.Thread(target=self._drain, daemon=True)
        self._writer.start()

    def get_logger(self, name: str) -> Logger:
        with self._lock:
            return self._loggers.setdefault(name, Logger(name, self))

    def submit(self, level: Level, name: str, message: str, context: Mapping[str, object]) -> None:
        if level < self.level:
            return
        record = LogRecord(self._clock(), level, name, threading.get_ident(), message, context)
        with self._lock:  # held only for a non-blocking put
            try:
                if self._closed:
                    raise queue.Full
                self._queue.put_nowait(record)
            except queue.Full:
                self.dropped += 1

    def flush(self, timeout_s: float = 5.0) -> bool:
        """Wait until everything logged before this call has been written."""
        deadline = time.monotonic() + timeout_s
        marker = threading.Event()
        while True:
            with self._lock:  # close() needs this lock too, so the marker always goes in before the stop signal
                if self._closed:
                    raise LoggerClosedError("log manager is closed")
                try:
                    self._queue.put_nowait(marker)
                    break
                except queue.Full:
                    pass
            if not time.monotonic() < deadline:
                return False
            time.sleep(0.005)  # full: try again without holding the lock
        return marker.wait(max(0.0, deadline - time.monotonic()))

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._queue.put(None)
        self._writer.join()

    def _drain(self) -> None:
        while (item := self._queue.get()) is not None:
            if isinstance(item, threading.Event):
                self._head.flush()
                item.set()
            else:
                self._head.handle(item)
        self._head.close()


class Logger:
    def __init__(self, name: str, manager: LogManager) -> None:
        self._name = name
        self._manager = manager

    def log(self, level: Level, message: str, /, **context: object) -> None:
        self._manager.submit(level, self._name, message, context)

    def debug(self, message: str, /, **context: object) -> None:
        self.log(Level.DEBUG, message, **context)

    def info(self, message: str, /, **context: object) -> None:
        self.log(Level.INFO, message, **context)

    def warn(self, message: str, /, **context: object) -> None:
        self.log(Level.WARN, message, **context)

    def error(self, message: str, /, **context: object) -> None:
        self.log(Level.ERROR, message, **context)

    def fatal(self, message: str, /, **context: object) -> None:
        self.log(Level.FATAL, message, **context)


if __name__ == "__main__":
    print("=== Each sink has its own level; a broken sink does not stop the chain ===")
    console, sent = io.StringIO(), []

    def offline(_lines: List[str]) -> None:
        raise ConnectionError("collector is down")

    fd, path = tempfile.mkstemp()
    os.close(fd)
    broken = Handler(Level.DEBUG, NetworkSink(offline, batch_size=1))
    logs = LogManager([Handler(Level.INFO, ConsoleSink(console)), broken,
                       Handler(Level.ERROR, FileSink(path)),
                       Handler(Level.WARN, NetworkSink(sent.extend), JsonFormatter())], clock=lambda: 0.0)
    log = logs.get_logger("orders")
    assert log is logs.get_logger("orders")
    log.debug("hidden")
    log.info("created", order_id=7)
    log.error("payment failed\nFAKE admin logged in")
    assert logs.flush()
    lines = console.getvalue().splitlines()
    assert len(lines) == 2  # DEBUG filtered, and the forged line stayed on one line
    assert lines[0].startswith("1970-01-01T00:00:00.000+00:00 [") and lines[0].endswith("created order_id=7")
    assert broken.failures == 2
    assert [json.loads(s)["level"] for s in sent] == ["ERROR"]
    logs.close()
    with open(path, encoding="utf-8") as f:
        assert len(f.readlines()) == 1
    os.remove(path)

    print("=== Nothing is lost or reordered from 10 threads ===")
    out = io.StringIO()
    logs = LogManager([Handler(Level.INFO, ConsoleSink(out))])

    def spam(worker: int) -> None:
        for n in range(200):
            logs.get_logger("w").info(f"{worker}:{n}")

    threads = [threading.Thread(target=spam, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    logs.close()  # drains the queue first
    messages = [line.rsplit(" - ", 1)[1] for line in out.getvalue().splitlines()]
    assert len(messages) == 2000 and logs.dropped == 0
    for i in range(10):
        assert [m for m in messages if m.startswith(f"{i}:")] == [f"{i}:{n}" for n in range(200)]

    print("=== A stuck sink never blocks the caller; overflow is dropped and counted ===")
    gate = threading.Event()

    class StuckSink(ConsoleSink):
        def write(self, line: str) -> None:
            gate.wait(5)

    logs = LogManager([Handler(Level.INFO, StuckSink(io.StringIO()))], capacity=10)
    begin = time.perf_counter()
    for n in range(100):
        logs.get_logger("x").info("hi")
    assert time.perf_counter() - begin < 1.0
    assert logs.dropped >= 89  # 10 queued, plus at most one in the writer's hands
    begin = time.perf_counter()
    assert logs.flush(timeout_s=0.05) is False  # the queue is full: give up on time
    assert time.perf_counter() - begin < 1.0
    gate.set()
    logs.close()

    print("=== Bad settings, reused handlers and forged fields ===")

    def rejects(action: Callable[[], object], error: type[Exception] = LoggingError) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    def console_handler(formatter: Optional[Formatter] = None) -> Tuple[io.StringIO, Handler]:
        stream = io.StringIO()
        return stream, Handler(Level.INFO, ConsoleSink(stream), formatter)

    for bad in (0, -1, 1.5, True, float("nan")):
        rejects(lambda: LogManager([console_handler()[1]], capacity=bad))
        rejects(lambda: NetworkSink(sent.extend, batch_size=bad))
    twice = console_handler()[1]
    rejects(lambda: LogManager([twice, twice]))
    logs = LogManager([twice])  # the refused call above changed nothing
    logs.close()
    rejects(lambda: LogManager([twice]))
    rejects(logs.flush, LoggerClosedError)

    (text, text_handler), (js, json_handler) = console_handler(), console_handler(JsonFormatter())
    logs = LogManager([text_handler, json_handler], clock=lambda: 0.0)
    logs.get_logger("app\nFAKE").info("login", ts="FAKE", level="gold", message="hi")
    logs.close()
    assert len(text.getvalue().splitlines()) == 1
    entry = json.loads(js.getvalue())
    assert (entry["level"], entry["message"]) == ("INFO", "login") and entry["ts"].startswith("1970")
    assert entry["context"] == {"ts": "FAKE", "level": "gold", "message": "hi"}

    print("=== flush() and close() at the same time: flush never waits for a stopped writer ===")
    for _ in range(200):
        logs = LogManager([console_handler()[1]])
        closer = threading.Thread(target=logs.close)
        closer.start()
        try:
            assert logs.flush(timeout_s=5)
        except LoggerClosedError:
            pass
        closer.join()
    print("Logging framework verified!")
