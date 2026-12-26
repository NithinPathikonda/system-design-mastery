"""
In-Memory Pub-Sub Broker - SDE-III Machine Coding Solution

A topic is an append-only log. Each consumer group reads all of it at its own pace;
inside a group every message goes to one member.

Delivery is at least once: an offset counts as done only after the handler returns.
Members work in parallel, so order inside a group is not guaranteed. Kafka solves this
with partitions, where one member owns a partition.
"""

from __future__ import annotations
from dataclasses import dataclass
from enum import Enum, auto
import threading
import time
from typing import Callable, Dict, List, Mapping, Optional, Set, Tuple


class BrokerError(Exception):
    """Base error for the broker."""


class TopicNotFoundError(BrokerError):
    pass


class TopicExistsError(BrokerError):
    pass


class BrokerClosedError(BrokerError):
    pass


class StartFrom(Enum):
    EARLIEST = auto()
    LATEST = auto()


@dataclass(frozen=True)
class Message:
    topic: str
    offset: int
    payload: object


@dataclass(frozen=True)
class DeadLetter:
    message: Message
    group: str
    error: str


Handler = Callable[[Message], None]


class _Group:
    """All fields are protected by the topic's condition variable."""

    def __init__(self, start: int) -> None:
        self.next_offset = start   # next message to hand out
        self.committed = start     # everything below this is finished
        self.finished: Set[int] = set()  # finished, but an earlier one is still running

    def complete(self, offset: int) -> None:
        self.finished.add(offset)
        while self.committed in self.finished:
            self.finished.remove(self.committed)
            self.committed += 1


class _Topic:
    def __init__(self, name: str) -> None:
        self.name = name
        self.log: List[Message] = []
        self.groups: Dict[str, _Group] = {}
        self.cond = threading.Condition()
        self.closed = False


class Subscription:
    """One member of a group, with its own worker thread."""

    def __init__(self, topic: _Topic, group_name: str, group: _Group, handler: Handler,
                 max_attempts: int, dead_letters: List[DeadLetter]) -> None:
        self._topic, self._group_name, self._group = topic, group_name, group
        self._handler = handler
        self._max_attempts = max_attempts
        self._dead_letters = dead_letters
        self._stopped = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def unsubscribe(self) -> None:
        """Finish the current message, then leave. Other members take the rest."""
        with self._topic.cond:
            self._stopped = True
            self._topic.cond.notify_all()
        if threading.current_thread() is not self._thread:
            self._thread.join()

    def _claim(self) -> Optional[Message]:
        topic, group = self._topic, self._group
        with topic.cond:
            topic.cond.wait_for(
                lambda: self._stopped or topic.closed or group.next_offset < len(topic.log))
            if self._stopped or group.next_offset >= len(topic.log):
                return None  # on close, the backlog is finished first
            message = topic.log[group.next_offset]
            group.next_offset += 1  # claimed under the lock: no other member can get it
            return message

    def _run(self) -> None:
        while (message := self._claim()) is not None:
            error = self._process(message)  # user code runs outside the lock
            with self._topic.cond:
                if error is not None:
                    self._dead_letters.append(DeadLetter(message, self._group_name, error))
                self._group.complete(message.offset)
                self._topic.cond.notify_all()

    def _process(self, message: Message) -> Optional[str]:
        """A poison message is retried, then parked, so it cannot block the group."""
        error = ""
        for _ in range(self._max_attempts):
            try:
                self._handler(message)
                return None
            except Exception as failure:
                error = f"{type(failure).__name__}: {failure}"
        return error


class Broker:
    def __init__(self, max_attempts: int = 3) -> None:
        if max_attempts < 1:
            raise BrokerError("max_attempts must be at least 1")
        self._max_attempts = max_attempts
        self._topics: Dict[str, _Topic] = {}
        self._subscriptions: List[Subscription] = []
        self._lock = threading.Lock()
        self._closed = False
        self.dead_letters: List[DeadLetter] = []

    def create_topic(self, name: str) -> None:
        with self._lock:
            self._check_open()
            if name in self._topics:
                raise TopicExistsError(name)
            self._topics[name] = _Topic(name)

    def publish(self, topic_name: str, payload: object) -> int:
        """Append and return. Slow consumers never slow down a publisher."""
        topic = self._topic(topic_name)
        with topic.cond:
            if topic.closed:
                raise BrokerClosedError("broker is closed")
            offset = len(topic.log)
            topic.log.append(Message(topic_name, offset, payload))
            topic.cond.notify_all()
            return offset

    def subscribe(self, topic_name: str, group_name: str, handler: Handler,
                  start: StartFrom = StartFrom.EARLIEST) -> Subscription:
        """`start` only matters for a new group. An existing group continues where it was."""
        topic = self._topic(topic_name)
        with self._lock:
            self._check_open()
            with topic.cond:
                group = topic.groups.get(group_name)
                if group is None:
                    group = _Group(0 if start is StartFrom.EARLIEST else len(topic.log))
                    topic.groups[group_name] = group
            subscription = Subscription(topic, group_name, group, handler, self._max_attempts, self.dead_letters)
            self._subscriptions.append(subscription)
            return subscription

    def lag(self, topic_name: str) -> Mapping[str, int]:
        """Unfinished messages per group: the main health metric of a consumer."""
        topic = self._topic(topic_name)
        with topic.cond:
            return {name: len(topic.log) - g.committed for name, g in topic.groups.items()}

    def wait_until_idle(self, topic_name: str, timeout_s: float = 5.0) -> bool:
        topic = self._topic(topic_name)
        with topic.cond:
            return topic.cond.wait_for(
                lambda: all(g.committed == len(topic.log) for g in topic.groups.values()), timeout_s)

    def close(self) -> None:
        """Refuse new messages, let subscribers finish the backlog, then stop them."""
        with self._lock:
            self._closed = True
            topics, subscriptions = list(self._topics.values()), list(self._subscriptions)
        for topic in topics:
            with topic.cond:
                topic.closed = True
                topic.cond.notify_all()
        for subscription in subscriptions:
            subscription._thread.join()

    def _topic(self, name: str) -> _Topic:
        with self._lock:
            if name not in self._topics:
                raise TopicNotFoundError(name)
            return self._topics[name]

    def _check_open(self) -> None:
        if self._closed:
            raise BrokerClosedError("broker is closed")


if __name__ == "__main__":
    print("=== Every group gets all messages; members of a group share them ===")
    broker = Broker()
    broker.create_topic("orders")
    seen: List[Tuple[str, str, int]] = []

    def member(group: str, name: str) -> Handler:
        def handle(message: Message) -> None:
            time.sleep(0.001)
            seen.append((group, name, message.payload))
        return handle

    for name in ("b1", "b2", "b3"):
        broker.subscribe("orders", "billing", member("billing", name))
    broker.subscribe("orders", "email", member("email", "e1"))
    publishers = [threading.Thread(target=lambda k=k: [broker.publish("orders", k * 50 + n) for n in range(50)])
                  for k in range(4)]
    for t in publishers:
        t.start()
    for t in publishers:
        t.join()
    assert broker.wait_until_idle("orders")
    for group in ("billing", "email"):
        assert sorted(p for g, _, p in seen if g == group) == list(range(200))  # none lost, none twice
    assert len({m for g, m, _ in seen if g == "billing"}) == 3
    assert [p for g, _, p in seen if g == "email"] == [m.payload for m in broker._topic("orders").log]

    print("=== A slow consumer does not block publishers ===")
    broker.create_topic("slow")
    gate = threading.Event()
    broker.subscribe("slow", "g", lambda _m: gate.wait(5) and None)
    begin = time.perf_counter()
    for n in range(500):
        broker.publish("slow", n)
    assert time.perf_counter() - begin < 1.0 and broker.lag("slow") == {"g": 500}
    gate.set()
    assert broker.wait_until_idle("slow")

    print("=== The commit never passes a message that is still running ===")
    broker.create_topic("gap")
    hold, second_done = threading.Event(), threading.Event()

    def out_of_order(message: Message) -> None:
        if message.payload == "first":
            assert hold.wait(5)
        else:
            second_done.set()

    for _ in range(2):
        broker.subscribe("gap", "g", out_of_order)
    broker.publish("gap", "first")
    broker.publish("gap", "second")
    assert second_done.wait(5) and broker.lag("gap") == {"g": 2}
    hold.set()
    assert broker.wait_until_idle("gap") and broker.lag("gap") == {"g": 0}

    print("=== Poison message: 3 attempts, then the dead-letter list; the rest continue ===")
    broker.create_topic("poison")
    attempts: List[object] = []

    def picky(message: Message) -> None:
        attempts.append(message.payload)
        if message.payload == "bad":
            raise ValueError("cannot parse")

    broker.subscribe("poison", "g", picky)
    for payload in ("a", "bad", "b"):
        broker.publish("poison", payload)
    assert broker.wait_until_idle("poison") and attempts == ["a", "bad", "bad", "bad", "b"]
    assert [(d.message.payload, d.error) for d in broker.dead_letters] == [("bad", "ValueError: cannot parse")]

    print("=== Start position, and a group that resumes after its member left ===")
    broker.create_topic("resume")
    broker.publish("resume", 1)
    early: List[object] = []
    late: List[object] = []
    broker.subscribe("resume", "late", lambda m: late.append(m.payload), StartFrom.LATEST)
    first = broker.subscribe("resume", "early", lambda m: early.append(m.payload))
    assert broker.wait_until_idle("resume")
    first.unsubscribe()
    broker.publish("resume", 2)
    broker.subscribe("resume", "early", lambda m: early.append(m.payload))
    assert broker.wait_until_idle("resume")
    assert early == [1, 2] and late == [2]

    broker.publish("resume", 3)
    broker.close()  # the backlog is finished before closing
    assert early == [1, 2, 3]
    try:
        broker.publish("resume", 4)
        raise AssertionError("broker is closed")
    except BrokerClosedError:
        pass
    print("Pub-Sub broker verified!")
