"""
Singleton Pattern (Creational) - SDE-III Implementation

Demonstrates:
1. Thread-safe lazy Singleton via a metaclass (`SingletonMeta`) with double-checked
   locking and per-class storage (so subclasses never collide on one instance).
2. Exactly-once `__init__` execution (avoiding the classic `__new__` trap where
   Python re-runs `__init__` on every call and silently resets fields).
3. Exception safety: a failed first initialization never caches a half-built instance.
4. Explicit warning & DI alternative: prefer creating one instance at the
   composition root and injecting it rather than scattering global singletons.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, TypeVar

T = TypeVar("T")


class SingletonError(Exception):
    """Base error for Singleton lifecycle issues."""


class SingletonInitError(SingletonError):
    """Raised when singleton initialization fails validation."""


class SingletonMeta(type):
    """
    Thread-safe Singleton metaclass.

    Stores instances per concrete class (`_instances[cls]`) with a per-class lock
    so initializing ClassA never blocks initializing unrelated ClassB, and failed
    `__init__` calls never leave a broken instance cached.
    """

    _meta_lock = threading.Lock()
    _class_locks: dict[type, threading.Lock] = {}
    _instances: dict[type, Any] = {}

    def _get_class_lock(cls) -> threading.Lock:
        with SingletonMeta._meta_lock:
            lock = SingletonMeta._class_locks.get(cls)
            if lock is None:
                lock = threading.Lock()
                SingletonMeta._class_locks[cls] = lock
            return lock

    def __call__(cls, *args: Any, **kwargs: Any) -> Any:
        # Fast path: already initialized.
        existing = SingletonMeta._instances.get(cls)
        if existing is not None:
            return existing

        lock = cls._get_class_lock()
        with lock:
            existing = SingletonMeta._instances.get(cls)
            if existing is None:
                # super().__call__ invokes __new__ and __init__ exactly once.
                # If __init__ raises, nothing is written to _instances.
                instance = super().__call__(*args, **kwargs)
                SingletonMeta._instances[cls] = instance
                return instance
            return existing

    def reset_for_testing(cls) -> None:
        """Clears cached instance so isolated unit tests do not leak state."""
        lock = cls._get_class_lock()
        with lock:
            SingletonMeta._instances.pop(cls, None)


class AppConfig(metaclass=SingletonMeta):
    """Immutable application settings loaded once per process."""

    init_count = 0

    def __init__(self, settings: Mapping[str, str] | None = None) -> None:
        raw = dict(settings or {})
        if not raw.get("env"):
            raise SingletonInitError("setting 'env' is required")
        type(self).init_count += 1
        self._settings: Mapping[str, str] = MappingProxyType(raw)

    @property
    def settings(self) -> Mapping[str, str]:
        return self._settings


class MetricsRegistry(metaclass=SingletonMeta):
    """Second independent singleton class proving subclasses/siblings never collide."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}
        self._lock = threading.Lock()

    def inc(self, metric: str) -> int:
        with self._lock:
            self._counts[metric] = self._counts.get(metric, 0) + 1
            return self._counts[metric]

    def get(self, metric: str) -> int:
        with self._lock:
            return self._counts.get(metric, 0)


if __name__ == "__main__":
    # 1. Edge case: failed first init must NOT cache a broken half-initialized instance
    try:
        AppConfig({})
        raise AssertionError("missing 'env' must fail initialization")
    except SingletonInitError:
        pass
    assert AppConfig.init_count == 0

    # 2. Thread safety: 20 threads racing via Barrier all get the same instance and init runs once
    barrier = threading.Barrier(20)
    instances: list[AppConfig] = []
    inst_lock = threading.Lock()

    def create_cfg(idx: int) -> None:
        barrier.wait()
        cfg = AppConfig({"env": f"prod-{idx}"})
        with inst_lock:
            instances.append(cfg)

    threads = [threading.Thread(target=create_cfg, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=3.0)

    assert len(instances) == 20
    assert len({id(obj) for obj in instances}) == 1
    assert AppConfig.init_count == 1

    # 3. Edge case: subsequent call does NOT re-run __init__ or overwrite settings; settings are immutable
    first_env = instances[0].settings["env"]
    again = AppConfig({"env": "staging-overwrite-attempt"})
    assert again is instances[0]
    assert again.settings["env"] == first_env
    assert AppConfig.init_count == 1
    try:
        again.settings["env"] = "hacked"  # type: ignore[index]
        raise AssertionError("singleton settings must be immutable")
    except TypeError:
        pass

    # 4. Edge case: two distinct SingletonMeta classes never share an instance
    m1 = MetricsRegistry()
    m2 = MetricsRegistry()
    assert m1 is m2 and m1 is not again
    assert m1.inc("requests") == 1 and m2.get("requests") == 1

    # 5. Edge case: reset_for_testing cleanly isolates subsequent test runs
    AppConfig.reset_for_testing()
    fresh = AppConfig({"env": "test"})
    assert fresh is not instances[0] and fresh.settings["env"] == "test"

    print("Singleton pattern verified!")
