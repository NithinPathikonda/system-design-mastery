"""
Inventory Management System (Multi-Warehouse) - SDE-III Machine Coding Solution

Highlights:
- Multi-warehouse stock accounting with strict invariant: on_hand >= reserved >= 0,
  available = on_hand - reserved.
- Pluggable WarehouseAllocationStrategy (single-warehouse preference or multi-warehouse split)
  evaluated strictly outside the service lock on immutable stock snapshots, with atomic
  re-validation and optimistic retry under lock.
- All-or-nothing multi-SKU reservations with lazy TTL expiry (no background sweeper needed),
  idempotent reserve/restock/transfer, and append-only stock movement audit ledger.
- Low-stock alerts dispatched to listeners strictly outside locks with full error isolation.
"""

from __future__ import annotations

import itertools
import math
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class InventoryError(Exception):
    """Base error for inventory management."""


class InvalidInputError(InventoryError):
    """Raised on empty IDs, non-positive quantities, booleans, or NaN TTLs."""


class NotFoundError(InventoryError):
    """Raised when a warehouse, SKU, or reservation does not exist."""


class DuplicateError(InventoryError):
    """Raised when registering an already existing warehouse."""


class InsufficientStockError(InventoryError):
    """Raised when available stock cannot satisfy a reservation or transfer."""


class ReservationExpiredError(InventoryError):
    """Raised when committing a reservation after its TTL expired."""


class InvalidStateError(InventoryError):
    """Raised on an illegal reservation state transition."""


class IdempotencyConflictError(InventoryError):
    """Raised when an idempotency_key is reused with different parameters."""


# ---------------------------------------------------------------------------
# Enums & Immutable Models
# ---------------------------------------------------------------------------


class ReservationStatus(Enum):
    RESERVED = auto()
    COMMITTED = auto()
    RELEASED = auto()
    EXPIRED = auto()


class MovementKind(Enum):
    RESTOCK = auto()
    COMMIT = auto()
    TRANSFER_OUT = auto()
    TRANSFER_IN = auto()


@dataclass(frozen=True)
class AllocationLine:
    warehouse_id: str
    sku: str
    quantity: int


@dataclass(frozen=True)
class Reservation:
    reservation_id: str
    order_id: str
    allocations: tuple[AllocationLine, ...]
    expires_at: float
    status: ReservationStatus


@dataclass(frozen=True)
class StockLevel:
    warehouse_id: str
    sku: str
    on_hand: int
    reserved: int
    reorder_threshold: int

    @property
    def available(self) -> int:
        return self.on_hand - self.reserved


@dataclass(frozen=True)
class StockLedgerEntry:
    entry_id: int
    kind: MovementKind
    warehouse_id: str
    sku: str
    delta: int
    ref_id: str
    timestamp: float


@dataclass(frozen=True)
class LowStockAlert:
    warehouse_id: str
    sku: str
    available: int
    reorder_threshold: int


# ---------------------------------------------------------------------------
# Allocation Strategy Protocol
# ---------------------------------------------------------------------------


class WarehouseAllocationStrategy(Protocol):
    def plan(
        self,
        requested: Mapping[str, int],
        available_by_warehouse: Mapping[str, Mapping[str, int]],
    ) -> tuple[AllocationLine, ...] | None: ...


class SingleWarehouseFirstStrategy:
    """Prefer one warehouse that can fulfill all SKUs; otherwise split greedily by warehouse ID."""

    def plan(
        self,
        requested: Mapping[str, int],
        available_by_warehouse: Mapping[str, Mapping[str, int]],
    ) -> tuple[AllocationLine, ...] | None:
        wh_ids = sorted(available_by_warehouse)
        # 1. Try single warehouse fulfillment to minimize split shipments
        for wid in wh_ids:
            stock = available_by_warehouse[wid]
            if all(stock.get(sku, 0) >= qty for sku, qty in requested.items()):
                return tuple(
                    AllocationLine(wid, sku, qty) for sku, qty in sorted(requested.items())
                )
        # 2. Fall back to multi-warehouse split
        lines: list[AllocationLine] = []
        for sku, need in sorted(requested.items()):
            remaining = need
            for wid in wh_ids:
                avail = available_by_warehouse[wid].get(sku, 0)
                if avail <= 0:
                    continue
                take = min(avail, remaining)
                lines.append(AllocationLine(wid, sku, take))
                remaining -= take
                if remaining == 0:
                    break
            if remaining > 0:
                return None
        return tuple(lines)


AlertListener = Callable[[LowStockAlert], None]
ListenerErrorHook = Callable[[AlertListener, Exception], None]


# ---------------------------------------------------------------------------
# Internal Mutable State
# ---------------------------------------------------------------------------


@dataclass
class _SkuBucket:
    on_hand: int = 0
    reserved: int = 0
    reorder_threshold: int = 0

    @property
    def available(self) -> int:
        return self.on_hand - self.reserved


@dataclass
class _ReservationRecord:
    reservation_id: str
    order_id: str
    allocations: tuple[AllocationLine, ...]
    expires_at: float
    status: ReservationStatus = ReservationStatus.RESERVED
    idempotency_key: str | None = None

    def snapshot(self) -> Reservation:
        return Reservation(
            reservation_id=self.reservation_id,
            order_id=self.order_id,
            allocations=self.allocations,
            expires_at=self.expires_at,
            status=self.status,
        )


def _require_pos_int(name: str, value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise InvalidInputError(f"{name} must be a positive integer")


def _require_non_empty(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise InvalidInputError(f"{name} must be a non-empty string")


# ---------------------------------------------------------------------------
# Inventory Management Service
# ---------------------------------------------------------------------------


class InventoryService:
    def __init__(
        self,
        allocator: WarehouseAllocationStrategy | None = None,
        default_ttl_s: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        if isinstance(default_ttl_s, bool) or not (math.isfinite(default_ttl_s) and default_ttl_s > 0):
            raise InvalidInputError("default_ttl_s must be a finite positive number")
        self._allocator: WarehouseAllocationStrategy = allocator or SingleWarehouseFirstStrategy()
        self._default_ttl_s = default_ttl_s
        self._clock = clock
        self._on_listener_error = on_listener_error

        self._warehouses: dict[str, dict[str, _SkuBucket]] = {}
        self._reservations: dict[str, _ReservationRecord] = {}
        self._active_res_ids: set[str] = set()
        self._ledger: list[StockLedgerEntry] = []
        self._idem: dict[str, tuple[tuple[object, ...], object]] = {}
        self._listeners: list[AlertListener] = []
        self._res_seq = itertools.count(1)
        self._entry_seq = itertools.count(1)
        self._lock = threading.Lock()

    def add_warehouse(self, warehouse_id: str) -> None:
        _require_non_empty("warehouse_id", warehouse_id)
        with self._lock:
            if warehouse_id in self._warehouses:
                raise DuplicateError(f"warehouse '{warehouse_id}' already exists")
            self._warehouses[warehouse_id] = {}

    def add_alert_listener(self, listener: AlertListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def set_reorder_threshold(self, warehouse_id: str, sku: str, threshold: int) -> None:
        _require_non_empty("sku", sku)
        if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 0:
            raise InvalidInputError("threshold must be an integer >= 0")
        with self._lock:
            wh = self._require_warehouse_locked(warehouse_id)
            bucket = wh.setdefault(sku, _SkuBucket())
            bucket.reorder_threshold = threshold

    def restock(
        self,
        warehouse_id: str,
        sku: str,
        quantity: int,
        reorder_threshold: int | None = None,
        idempotency_key: str | None = None,
    ) -> StockLevel:
        _require_non_empty("sku", sku)
        _require_pos_int("quantity", quantity)
        if reorder_threshold is not None and (
            isinstance(reorder_threshold, bool)
            or not isinstance(reorder_threshold, int)
            or reorder_threshold < 0
        ):
            raise InvalidInputError("reorder_threshold must be an integer >= 0")
        if idempotency_key is not None:
            _require_non_empty("idempotency_key", idempotency_key)

        fp: tuple[object, ...] = ("restock", warehouse_id, sku, quantity, reorder_threshold)
        with self._lock:
            self._expire_all_due_locked()
            if idempotency_key is not None and idempotency_key in self._idem:
                prev_fp, prev_res = self._idem[idempotency_key]
                if prev_fp != fp:
                    raise IdempotencyConflictError(f"idempotency_key '{idempotency_key}' reused with different details")
                assert isinstance(prev_res, StockLevel)
                return prev_res

            wh = self._require_warehouse_locked(warehouse_id)
            bucket = wh.setdefault(sku, _SkuBucket())
            bucket.on_hand += quantity
            if reorder_threshold is not None:
                bucket.reorder_threshold = reorder_threshold
            self._append_ledger_locked(MovementKind.RESTOCK, warehouse_id, sku, quantity, idempotency_key or "restock")
            level = StockLevel(warehouse_id, sku, bucket.on_hand, bucket.reserved, bucket.reorder_threshold)
            if idempotency_key is not None:
                self._idem[idempotency_key] = (fp, level)
            return level

    def transfer(
        self,
        from_warehouse: str,
        to_warehouse: str,
        sku: str,
        quantity: int,
        idempotency_key: str | None = None,
    ) -> tuple[StockLevel, StockLevel]:
        _require_non_empty("sku", sku)
        _require_pos_int("quantity", quantity)
        if from_warehouse == to_warehouse:
            raise InvalidInputError("cannot transfer within the same warehouse")
        if idempotency_key is not None:
            _require_non_empty("idempotency_key", idempotency_key)

        fp: tuple[object, ...] = ("transfer", from_warehouse, to_warehouse, sku, quantity)
        alerts: list[LowStockAlert] = []
        with self._lock:
            self._expire_all_due_locked()
            if idempotency_key is not None and idempotency_key in self._idem:
                prev_fp, prev_res = self._idem[idempotency_key]
                if prev_fp != fp:
                    raise IdempotencyConflictError(f"idempotency_key '{idempotency_key}' reused with different details")
                return prev_res  # type: ignore[return-value]

            src_wh = self._require_warehouse_locked(from_warehouse)
            dst_wh = self._require_warehouse_locked(to_warehouse)
            src_bucket = src_wh.get(sku)
            if src_bucket is None or src_bucket.available < quantity:
                avail = 0 if src_bucket is None else src_bucket.available
                raise InsufficientStockError(
                    f"warehouse '{from_warehouse}' has {avail} available of '{sku}', needs {quantity}"
                )
            dst_bucket = dst_wh.setdefault(sku, _SkuBucket())
            src_bucket.on_hand -= quantity
            dst_bucket.on_hand += quantity
            ref = idempotency_key or f"trf-{next(self._res_seq)}"
            self._append_ledger_locked(MovementKind.TRANSFER_OUT, from_warehouse, sku, -quantity, ref)
            self._append_ledger_locked(MovementKind.TRANSFER_IN, to_warehouse, sku, quantity, ref)
            if src_bucket.available <= src_bucket.reorder_threshold:
                alerts.append(
                    LowStockAlert(from_warehouse, sku, src_bucket.available, src_bucket.reorder_threshold)
                )
            res = (
                StockLevel(from_warehouse, sku, src_bucket.on_hand, src_bucket.reserved, src_bucket.reorder_threshold),
                StockLevel(to_warehouse, sku, dst_bucket.on_hand, dst_bucket.reserved, dst_bucket.reorder_threshold),
            )
            if idempotency_key is not None:
                self._idem[idempotency_key] = (fp, res)
            listeners = list(self._listeners)

        self._notify_alerts(alerts, listeners)
        return res

    def stock_level(self, warehouse_id: str, sku: str) -> StockLevel:
        with self._lock:
            self._expire_all_due_locked()
            wh = self._require_warehouse_locked(warehouse_id)
            bucket = wh.get(sku)
            if bucket is None:
                return StockLevel(warehouse_id, sku, 0, 0, 0)
            return StockLevel(warehouse_id, sku, bucket.on_hand, bucket.reserved, bucket.reorder_threshold)

    def get_reservation(self, reservation_id: str) -> Reservation:
        with self._lock:
            self._expire_all_due_locked()
            rec = self._require_reservation_locked(reservation_id)
            return rec.snapshot()

    def ledger(self) -> list[StockLedgerEntry]:
        with self._lock:
            return list(self._ledger)

    def reserve(
        self,
        order_id: str,
        items: Mapping[str, int],
        ttl_s: float | None = None,
        idempotency_key: str | None = None,
    ) -> Reservation:
        """All-or-nothing reservation across warehouses; allocator strategy runs outside the lock."""
        _require_non_empty("order_id", order_id)
        if not items:
            raise InvalidInputError("items must be non-empty")
        for sku, qty in items.items():
            _require_non_empty("sku", sku)
            _require_pos_int(f"quantity[{sku}]", qty)
        effective_ttl = self._default_ttl_s if ttl_s is None else ttl_s
        if isinstance(effective_ttl, bool) or not (math.isfinite(effective_ttl) and effective_ttl > 0):
            raise InvalidInputError("ttl_s must be a finite positive number")
        if idempotency_key is not None:
            _require_non_empty("idempotency_key", idempotency_key)

        requested = dict(sorted(items.items()))
        fp: tuple[object, ...] = ("reserve", order_id, tuple(requested.items()))

        while True:
            with self._lock:
                self._expire_all_due_locked()
                existing = self._check_reserve_idem_locked(idempotency_key, fp)
                if existing is not None:
                    return existing
                avail_snapshot: dict[str, dict[str, int]] = {
                    wid: {sku: b.available for sku, b in wh.items() if b.available > 0}
                    for wid, wh in self._warehouses.items()
                }

            # Caller-supplied WarehouseAllocationStrategy runs strictly outside self._lock
            # It gets copies, so it cannot change the order or the stock numbers we check against.
            answer = self._allocator.plan(dict(requested), {w: dict(s) for w, s in avail_snapshot.items()})
            if answer is None:
                raise InsufficientStockError(f"insufficient stock for order '{order_id}'")
            plan = tuple(answer)
            self._validate_plan(requested, plan, avail_snapshot)

            with self._lock:
                self._expire_all_due_locked()
                existing = self._check_reserve_idem_locked(idempotency_key, fp)
                if existing is not None:
                    return existing

                # Re-verify every line atomically before reserving any line
                still_available = True
                for line in plan:
                    wh = self._warehouses.get(line.warehouse_id)
                    bucket = None if wh is None else wh.get(line.sku)
                    if bucket is None or bucket.available < line.quantity:
                        still_available = False
                        break
                if not still_available:
                    continue  # another thread took stock while planning; re-snapshot & retry

                for line in plan:
                    self._warehouses[line.warehouse_id][line.sku].reserved += line.quantity

                rid = f"inv-{next(self._res_seq)}"
                rec = _ReservationRecord(
                    reservation_id=rid,
                    order_id=order_id,
                    allocations=plan,
                    expires_at=self._clock() + effective_ttl,
                    status=ReservationStatus.RESERVED,
                    idempotency_key=idempotency_key,
                )
                self._reservations[rid] = rec
                self._active_res_ids.add(rid)
                if idempotency_key is not None:
                    self._idem[idempotency_key] = (fp, rid)
                return rec.snapshot()

    def commit(self, reservation_id: str) -> Reservation:
        """Atomically deduct on_hand & reserved, append audit ledger, and emit low-stock alerts."""
        alerts: list[LowStockAlert] = []
        with self._lock:
            self._expire_all_due_locked()
            rec = self._require_reservation_locked(reservation_id)
            if rec.status is ReservationStatus.COMMITTED:
                return rec.snapshot()  # idempotent commit
            if rec.status is ReservationStatus.EXPIRED:
                raise ReservationExpiredError(f"reservation '{reservation_id}' expired")
            if rec.status is not ReservationStatus.RESERVED:
                raise InvalidStateError(f"cannot commit reservation in state {rec.status.name}")

            for line in rec.allocations:
                bucket = self._warehouses[line.warehouse_id][line.sku]
                bucket.reserved -= line.quantity
                bucket.on_hand -= line.quantity
                self._append_ledger_locked(
                    MovementKind.COMMIT, line.warehouse_id, line.sku, -line.quantity, rec.order_id
                )
                if bucket.available <= bucket.reorder_threshold:
                    alerts.append(
                        LowStockAlert(line.warehouse_id, line.sku, bucket.available, bucket.reorder_threshold)
                    )

            rec.status = ReservationStatus.COMMITTED
            self._active_res_ids.discard(reservation_id)
            snap = rec.snapshot()
            listeners = list(self._listeners)

        self._notify_alerts(alerts, listeners)
        return snap

    def release(self, reservation_id: str) -> Reservation:
        with self._lock:
            self._expire_all_due_locked()
            rec = self._require_reservation_locked(reservation_id)
            if rec.status in (ReservationStatus.RELEASED, ReservationStatus.EXPIRED):
                return rec.snapshot()
            if rec.status is not ReservationStatus.RESERVED:
                raise InvalidStateError(f"cannot release reservation in state {rec.status.name}")
            for line in rec.allocations:
                self._warehouses[line.warehouse_id][line.sku].reserved -= line.quantity
            rec.status = ReservationStatus.RELEASED
            self._active_res_ids.discard(reservation_id)
            self._clear_res_idem_locked(rec)
            return rec.snapshot()

    # -- Internal helpers --

    @staticmethod
    def _validate_plan(
        requested: Mapping[str, int],
        plan: tuple[AllocationLine, ...],
        available: Mapping[str, Mapping[str, int]],
    ) -> None:
        totals: dict[str, int] = {}
        seen_pairs: set[tuple[str, str]] = set()
        for line in plan:
            _require_pos_int("allocation quantity", line.quantity)
            if (line.warehouse_id, line.sku) in seen_pairs:
                raise InvalidInputError(f"invalid allocation line {line}")
            # Without this check, a plan that can never work would make reserve() retry forever.
            if line.quantity > available.get(line.warehouse_id, {}).get(line.sku, 0):
                raise InvalidInputError(f"plan uses stock it was not offered: {line}")
            seen_pairs.add((line.warehouse_id, line.sku))
            totals[line.sku] = totals.get(line.sku, 0) + line.quantity
        if totals != dict(requested):
            raise InvalidInputError("allocation plan does not match requested quantities")

    def _require_warehouse_locked(self, warehouse_id: str) -> dict[str, _SkuBucket]:
        wh = self._warehouses.get(warehouse_id)
        if wh is None:
            raise NotFoundError(f"warehouse '{warehouse_id}' not found")
        return wh

    def _require_reservation_locked(self, reservation_id: str) -> _ReservationRecord:
        rec = self._reservations.get(reservation_id)
        if rec is None:
            raise NotFoundError(f"reservation '{reservation_id}' not found")
        return rec

    def _expire_all_due_locked(self) -> None:
        now = self._clock()
        expired_ids = [
            rid
            for rid in self._active_res_ids
            if self._reservations[rid].expires_at <= now
        ]
        for rid in expired_ids:
            rec = self._reservations[rid]
            for line in rec.allocations:
                self._warehouses[line.warehouse_id][line.sku].reserved -= line.quantity
            rec.status = ReservationStatus.EXPIRED
            self._active_res_ids.discard(rid)
            self._clear_res_idem_locked(rec)

    def _check_reserve_idem_locked(
        self,
        key: str | None,
        fp: tuple[object, ...],
    ) -> Reservation | None:
        if key is None:
            return None
        seen = self._idem.get(key)
        if seen is None:
            return None
        prev_fp, prev_rid = seen
        if prev_fp != fp:
            raise IdempotencyConflictError(f"idempotency_key '{key}' reused with different details")
        assert isinstance(prev_rid, str)
        rec = self._reservations[prev_rid]
        if rec.status is ReservationStatus.EXPIRED:
            return None
        return rec.snapshot()

    def _clear_res_idem_locked(self, rec: _ReservationRecord) -> None:
        if rec.idempotency_key is not None:
            seen = self._idem.get(rec.idempotency_key)
            if seen is not None and seen[1] == rec.reservation_id:
                del self._idem[rec.idempotency_key]

    def _append_ledger_locked(
        self,
        kind: MovementKind,
        warehouse_id: str,
        sku: str,
        delta: int,
        ref_id: str,
    ) -> None:
        self._ledger.append(
            StockLedgerEntry(
                entry_id=next(self._entry_seq),
                kind=kind,
                warehouse_id=warehouse_id,
                sku=sku,
                delta=delta,
                ref_id=ref_id,
                timestamp=self._clock(),
            )
        )

    def _notify_alerts(self, alerts: list[LowStockAlert], listeners: list[AlertListener]) -> None:
        for alert in alerts:
            for listener in listeners:
                try:
                    listener(alert)
                except Exception as exc:
                    if self._on_listener_error is not None:
                        try:
                            self._on_listener_error(listener, exc)
                        except Exception:
                            pass


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    from concurrent.futures import ThreadPoolExecutor

    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    print("=== 1. Multi-warehouse allocation, lazy expiry, low-stock alerts, and transfer ===")
    now = [500.0]
    alerts: list[LowStockAlert] = []
    listener_errors: list[Exception] = []
    inv = InventoryService(
        default_ttl_s=60.0,
        clock=lambda: now[0],
        on_listener_error=lambda _l, e: listener_errors.append(e),
    )
    inv.add_alert_listener(alerts.append)
    inv.add_alert_listener(lambda _a: (_ for _ in ()).throw(RuntimeError("pager down")))

    inv.add_warehouse("wh-east")
    inv.add_warehouse("wh-west")
    inv.restock("wh-east", "phone", 3, reorder_threshold=1, idempotency_key="rs-1")
    assert inv.restock("wh-east", "phone", 3, reorder_threshold=1, idempotency_key="rs-1").on_hand == 3
    inv.restock("wh-west", "phone", 4, reorder_threshold=1)
    inv.restock("wh-west", "case", 5, reorder_threshold=1)

    # Single-warehouse preference: wh-west can fulfill both phone(2) and case(2)
    r1 = inv.reserve("ord-1", {"phone": 2, "case": 2}, idempotency_key="k1")
    assert all(line.warehouse_id == "wh-west" for line in r1.allocations)
    assert inv.reserve("ord-1", {"phone": 2, "case": 2}, idempotency_key="k1").reservation_id == r1.reservation_id
    rejects(IdempotencyConflictError, lambda: inv.reserve("ord-1", {"phone": 1}, idempotency_key="k1"))

    # Multi-warehouse split: 5 phones need 3 from wh-east + 2 from wh-west
    r2 = inv.reserve("ord-2", {"phone": 5})
    assert sum(line.quantity for line in r2.allocations) == 5
    assert inv.stock_level("wh-east", "phone").available == 0
    assert inv.stock_level("wh-west", "phone").available == 0
    # Transfer cannot move reserved stock
    rejects(InsufficientStockError, lambda: inv.transfer("wh-east", "wh-west", "phone", 1))

    # Commit r1 -> deducts on_hand and triggers low-stock alert for wh-west phone (available=0 <= 1)
    c1 = inv.commit(r1.reservation_id)
    assert c1.status is ReservationStatus.COMMITTED
    assert inv.commit(r1.reservation_id).status is ReservationStatus.COMMITTED  # idempotent
    assert any(a.warehouse_id == "wh-west" and a.sku == "phone" for a in alerts)
    assert listener_errors, "broken listener must be isolated"

    # Let r2 expire lazily -> reserved stock returns to available
    now[0] += 61.0
    rejects(ReservationExpiredError, lambda: inv.commit(r2.reservation_id))
    assert inv.get_reservation(r2.reservation_id).status is ReservationStatus.EXPIRED
    assert inv.stock_level("wh-east", "phone").available == 3
    assert inv.stock_level("wh-west", "phone").available == 2

    # Transfer 2 phones from wh-east to wh-west (triggers low-stock alert on wh-east: 1 <= 1)
    src_lvl, dst_lvl = inv.transfer("wh-east", "wh-west", "phone", 2, idempotency_key="tr-1")
    assert (src_lvl.on_hand, dst_lvl.on_hand) == (1, 4)
    assert inv.transfer("wh-east", "wh-west", "phone", 2, idempotency_key="tr-1") == (src_lvl, dst_lvl)

    print("=== 2. Concurrency: 30 orders compete for 10 units across 2 warehouses ===")
    race_inv = InventoryService()
    race_inv.add_warehouse("w1")
    race_inv.add_warehouse("w2")
    race_inv.restock("w1", "gpu", 6)
    race_inv.restock("w2", "gpu", 4)
    barrier = threading.Barrier(30)

    def buy_one(i: int) -> bool:
        barrier.wait(5)
        try:
            r = race_inv.reserve(f"o-{i}", {"gpu": 1})
            race_inv.commit(r.reservation_id)
            return True
        except InsufficientStockError:
            return False

    with ThreadPoolExecutor(30) as pool:
        sold = sum(pool.map(buy_one, range(30)))
    assert sold == 10
    assert race_inv.stock_level("w1", "gpu").on_hand == 0
    assert race_inv.stock_level("w2", "gpu").on_hand == 0
    assert race_inv.stock_level("w1", "gpu").reserved == 0
    assert race_inv.stock_level("w2", "gpu").reserved == 0

    print("=== 3. A broken allocation strategy is rejected instead of retried forever ===")

    class BadStrategy:
        def __init__(self, line: AllocationLine) -> None:
            self.line = line

        def plan(
            self,
            requested: Mapping[str, int],
            available_by_warehouse: Mapping[str, Mapping[str, int]],
        ) -> tuple[AllocationLine, ...]:
            requested["gpu"] = self.line.quantity  # type: ignore[index]  # must not change the order
            return (self.line,)

    for bad_line in (
        AllocationLine("nowhere", "gpu", 2),
        AllocationLine("w1", "gpu", 1),
        AllocationLine("w1", "gpu", 99),
    ):
        bad_inv = InventoryService(BadStrategy(bad_line))
        bad_inv.add_warehouse("w1")
        bad_inv.restock("w1", "gpu", 5)
        rejects(InvalidInputError, lambda: bad_inv.reserve("o", {"gpu": 2}))
        assert bad_inv.stock_level("w1", "gpu").reserved == 0

    rejects(InvalidInputError, lambda: inv.restock("wh-east", "phone", True))  # type: ignore[arg-type]
    rejects(InvalidInputError, lambda: InventoryService(default_ttl_s=float("nan")))
    print("All Inventory Management tests passed!")
