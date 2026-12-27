"""
Tic-Tac-Toe (N x N, K Players) - SDE-III Machine Coding Solution

Highlights:
- O(1) per-move win detection for standard N-in-a-row games via CounterWinDetector,
  plus O(win_length) LineScanWinDetector for general M-in-a-row on N x N boards.
- Single-lock atomic check-and-update for turn order, cell occupancy, board update,
  and win/draw detection.
- Idempotent moves via optional move_id (safe retries, conflict rejection, no zombie
  replay after undo).
- Bot strategies and event listeners run strictly outside the game lock, and listener
  errors are isolated so they never fail a committed move.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class GameError(Exception):
    """Base error for Tic-Tac-Toe."""


class InvalidConfigError(GameError):
    """Raised when board size, win length, or player list is invalid."""


class InvalidMoveError(GameError):
    """Raised when row/col is out of bounds or malformed."""


class CellOccupiedError(GameError):
    """Raised when attempting to play on an occupied cell."""


class NotYourTurnError(GameError):
    """Raised when a player attempts to move out of turn."""


class GameOverError(GameError):
    """Raised when mutating a finished game."""


class UndoError(GameError):
    """Raised when undo cannot be performed."""


class IdempotencyConflictError(GameError):
    """Raised when a move_id is reused with different parameters or after undo."""


# ---------------------------------------------------------------------------
# Core Models
# ---------------------------------------------------------------------------


class GameStatus(Enum):
    IN_PROGRESS = auto()
    WON = auto()
    DRAW = auto()


@dataclass(frozen=True)
class Player:
    player_id: str
    symbol: str


@dataclass(frozen=True)
class MoveRecord:
    seq: int
    player_id: str
    symbol: str
    row: int
    col: int
    move_id: str | None = None


@dataclass(frozen=True)
class MoveResult:
    move: MoveRecord
    status: GameStatus
    winner_id: str | None
    next_player_id: str | None


@dataclass(frozen=True)
class BoardSnapshot:
    size: int
    win_length: int
    grid: tuple[tuple[str | None, ...], ...]
    status: GameStatus
    winner_id: str | None
    current_player_id: str | None
    move_count: int


# ---------------------------------------------------------------------------
# Strategies (Win Detection & Bot)
# ---------------------------------------------------------------------------


class WinDetector(Protocol):
    def on_move(
        self,
        grid: list[list[str | None]],
        symbol: str,
        row: int,
        col: int,
    ) -> bool: ...

    def on_undo(self, symbol: str, row: int, col: int) -> None: ...


class CounterWinDetector:
    """O(1) time win detector when win_length == board size N."""

    def __init__(self, size: int) -> None:
        self._size = size
        self._rows: dict[str, list[int]] = {}
        self._cols: dict[str, list[int]] = {}
        self._diag: dict[str, int] = {}
        self._anti_diag: dict[str, int] = {}

    def _ensure(self, symbol: str) -> None:
        if symbol not in self._rows:
            self._rows[symbol] = [0] * self._size
            self._cols[symbol] = [0] * self._size
            self._diag[symbol] = 0
            self._anti_diag[symbol] = 0

    def on_move(
        self,
        grid: list[list[str | None]],
        symbol: str,
        row: int,
        col: int,
    ) -> bool:
        del grid
        self._ensure(symbol)
        self._rows[symbol][row] += 1
        self._cols[symbol][col] += 1
        if row == col:
            self._diag[symbol] += 1
        if row + col == self._size - 1:
            self._anti_diag[symbol] += 1
        n = self._size
        return (
            self._rows[symbol][row] == n
            or self._cols[symbol][col] == n
            or self._diag[symbol] == n
            or self._anti_diag[symbol] == n
        )

    def on_undo(self, symbol: str, row: int, col: int) -> None:
        self._rows[symbol][row] -= 1
        self._cols[symbol][col] -= 1
        if row == col:
            self._diag[symbol] -= 1
        if row + col == self._size - 1:
            self._anti_diag[symbol] -= 1


class LineScanWinDetector:
    """O(win_length) detector supporting arbitrary M-in-a-row on an N x N board."""

    _AXES = ((0, 1), (1, 0), (1, 1), (1, -1))

    def __init__(self, size: int, win_length: int) -> None:
        self._size = size
        self._win_length = win_length

    def on_move(
        self,
        grid: list[list[str | None]],
        symbol: str,
        row: int,
        col: int,
    ) -> bool:
        n = self._size
        for dr, dc in self._AXES:
            count = 1
            for step_sign in (1, -1):
                r, c = row + dr * step_sign, col + dc * step_sign
                while 0 <= r < n and 0 <= c < n and grid[r][c] == symbol:
                    count += 1
                    if count >= self._win_length:
                        return True
                    r += dr * step_sign
                    c += dc * step_sign
        return False

    def on_undo(self, symbol: str, row: int, col: int) -> None:
        # Stateless scanner reads directly from the updated grid.
        del symbol, row, col


class BotStrategy(Protocol):
    def choose_move(self, snapshot: BoardSnapshot, symbol: str) -> tuple[int, int]: ...


class FirstEmptyBot:
    """Deterministic bot that picks the first empty cell in row-major order."""

    def choose_move(self, snapshot: BoardSnapshot, symbol: str) -> tuple[int, int]:
        del symbol
        for r in range(snapshot.size):
            for c in range(snapshot.size):
                if snapshot.grid[r][c] is None:
                    return (r, c)
        raise GameOverError("no empty cells left")


MoveListener = Callable[[MoveResult], None]
ListenerErrorHook = Callable[[MoveListener, Exception], None]


# ---------------------------------------------------------------------------
# Game Engine
# ---------------------------------------------------------------------------


class TicTacToeGame:
    def __init__(
        self,
        players: list[Player],
        size: int = 3,
        win_length: int | None = None,
        detector: WinDetector | None = None,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        if isinstance(size, bool) or size < 3:
            raise InvalidConfigError("board size must be an integer >= 3")
        actual_win = size if win_length is None else win_length
        if isinstance(actual_win, bool) or not (3 <= actual_win <= size):
            raise InvalidConfigError("win_length must satisfy 3 <= win_length <= size")
        if len(players) < 2:
            raise InvalidConfigError("at least 2 players are required")
        ids = [p.player_id for p in players]
        symbols = [p.symbol for p in players]
        if any(not pid or not sym for pid, sym in zip(ids, symbols)):
            raise InvalidConfigError("player_id and symbol must be non-empty")
        if len(set(ids)) != len(ids) or len(set(symbols)) != len(symbols):
            raise InvalidConfigError("player IDs and symbols must be unique")

        self._size = size
        self._win_length = actual_win
        self._players: tuple[Player, ...] = tuple(players)
        self._player_by_id: dict[str, Player] = {p.player_id: p for p in self._players}
        self._grid: list[list[str | None]] = [[None] * size for _ in range(size)]
        self._history: list[MoveRecord] = []
        self._turn_idx = 0
        self._status = GameStatus.IN_PROGRESS
        self._winner_id: str | None = None
        self._detector: WinDetector = (
            detector
            if detector is not None
            else (
                CounterWinDetector(size)
                if actual_win == size
                else LineScanWinDetector(size, actual_win)
            )
        )
        # move_id -> (request_fingerprint, MoveResult | None). None means undone.
        self._seen_moves: dict[str, tuple[tuple[str, int, int], MoveResult | None]] = {}
        self._listeners: list[MoveListener] = []
        self._on_listener_error = on_listener_error
        self._lock = threading.Lock()

    def add_listener(self, listener: MoveListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def snapshot(self) -> BoardSnapshot:
        with self._lock:
            return self._snapshot_locked()

    def _snapshot_locked(self) -> BoardSnapshot:
        current = (
            self._players[self._turn_idx].player_id
            if self._status is GameStatus.IN_PROGRESS
            else None
        )
        return BoardSnapshot(
            size=self._size,
            win_length=self._win_length,
            grid=tuple(tuple(row) for row in self._grid),
            status=self._status,
            winner_id=self._winner_id,
            current_player_id=current,
            move_count=len(self._history),
        )

    def make_move(
        self,
        player_id: str,
        row: int,
        col: int,
        move_id: str | None = None,
    ) -> MoveResult:
        if isinstance(row, bool) or isinstance(col, bool):
            raise InvalidMoveError("row and col must be integers")
        fingerprint = (player_id, row, col)
        listeners_copy: list[MoveListener] = []

        with self._lock:
            if move_id is not None:
                if not move_id:
                    raise InvalidMoveError("move_id must be non-empty when provided")
                seen = self._seen_moves.get(move_id)
                if seen is not None:
                    prev_fp, prev_result = seen
                    if prev_fp != fingerprint:
                        raise IdempotencyConflictError(
                            f"move_id '{move_id}' already used with different coordinates/player"
                        )
                    if prev_result is None:
                        raise IdempotencyConflictError(
                            f"move_id '{move_id}' belonged to an undone move and cannot be replayed"
                        )
                    return prev_result

            if self._status is not GameStatus.IN_PROGRESS:
                raise GameOverError(f"game already ended with status {self._status.name}")
            if player_id not in self._player_by_id:
                raise NotYourTurnError(f"unknown player '{player_id}'")
            expected = self._players[self._turn_idx]
            if player_id != expected.player_id:
                raise NotYourTurnError(
                    f"expected turn for '{expected.player_id}', got '{player_id}'"
                )
            if not (0 <= row < self._size and 0 <= col < self._size):
                raise InvalidMoveError(f"cell ({row}, {col}) out of bounds for size {self._size}")
            if self._grid[row][col] is not None:
                raise CellOccupiedError(f"cell ({row}, {col}) is already occupied")

            # Commit state atomically under the same lock
            self._grid[row][col] = expected.symbol
            record = MoveRecord(
                seq=len(self._history) + 1,
                player_id=expected.player_id,
                symbol=expected.symbol,
                row=row,
                col=col,
                move_id=move_id,
            )
            self._history.append(record)

            try:
                won = self._detector.on_move(self._grid, expected.symbol, row, col)
            except Exception:
                self._grid[row][col] = None
                self._history.pop()
                raise

            if won:
                self._status = GameStatus.WON
                self._winner_id = expected.player_id
                next_pid: str | None = None
            elif len(self._history) == self._size * self._size:
                self._status = GameStatus.DRAW
                next_pid = None
            else:
                self._turn_idx = (self._turn_idx + 1) % len(self._players)
                next_pid = self._players[self._turn_idx].player_id

            result = MoveResult(
                move=record,
                status=self._status,
                winner_id=self._winner_id,
                next_player_id=next_pid,
            )
            if move_id is not None:
                self._seen_moves[move_id] = (fingerprint, result)
            listeners_copy = list(self._listeners)

        # Notify observers strictly outside the lock; isolate observer failures.
        for listener in listeners_copy:
            try:
                listener(result)
            except Exception as exc:
                if self._on_listener_error is not None:
                    try:
                        self._on_listener_error(listener, exc)
                    except Exception:
                        pass
        return result

    def play_bot_turn(
        self,
        player_id: str,
        strategy: BotStrategy,
        move_id: str | None = None,
    ) -> MoveResult:
        """Compute move from an immutable snapshot outside the lock, then commit atomically."""
        snap = self.snapshot()
        if snap.status is not GameStatus.IN_PROGRESS:
            raise GameOverError(f"game already ended with status {snap.status.name}")
        if player_id not in self._player_by_id:
            raise NotYourTurnError(f"unknown player '{player_id}'")
        if snap.current_player_id != player_id:
            raise NotYourTurnError(
                f"expected turn for '{snap.current_player_id}', got '{player_id}'"
            )
        symbol = self._player_by_id[player_id].symbol
        # User strategy executes without holding self._lock.
        row, col = strategy.choose_move(snap, symbol)
        return self.make_move(player_id, row, col, move_id=move_id)

    def undo(self) -> MoveRecord:
        with self._lock:
            if self._status is not GameStatus.IN_PROGRESS:
                raise GameOverError("cannot undo after game has ended")
            if not self._history:
                raise UndoError("no moves to undo")
            last = self._history.pop()
            self._grid[last.row][last.col] = None
            self._detector.on_undo(last.symbol, last.row, last.col)
            self._turn_idx = (self._turn_idx - 1) % len(self._players)
            if last.move_id is not None:
                # Mark move_id as undone so delayed retries cannot silently replay it.
                fp, _ = self._seen_moves[last.move_id]
                self._seen_moves[last.move_id] = (fp, None)
            return last


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


def _is_held_here(lock: threading.Lock) -> bool:
    """For the checks: does this thread hold `lock`? `lock.locked()` is also true for other threads."""
    if lock.acquire(timeout=1.0):
        lock.release()
        return False
    return True


if __name__ == "__main__":
    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    p1 = Player("alice", "X")
    p2 = Player("bob", "O")
    p3 = Player("carol", "Z")

    print("=== 1. Classic 3x3 win, idempotency, and post-game guard ===")
    events: list[MoveResult] = []
    listener_errors: list[Exception] = []
    game = TicTacToeGame([p1, p2], size=3, on_listener_error=lambda _l, e: listener_errors.append(e))

    def broken_listener(_res: MoveResult) -> None:
        assert not _is_held_here(game._lock), "listener must never run while holding game lock"
        raise RuntimeError("metrics sink unavailable")

    def healthy_listener(res: MoveResult) -> None:
        assert not _is_held_here(game._lock), "listener must never run while holding game lock"
        events.append(res)

    game.add_listener(broken_listener)
    game.add_listener(healthy_listener)

    r1 = game.make_move("alice", 0, 0, move_id="m-1")
    # Exact retry returns the same result, does not double-notify or fail
    assert game.make_move("alice", 0, 0, move_id="m-1") == r1
    assert len(events) == 1
    assert len(listener_errors) == 1  # broken listener was isolated, did not fail move
    # Reusing move_id with different params is rejected
    rejects(IdempotencyConflictError, lambda: game.make_move("alice", 0, 1, move_id="m-1"))
    rejects(NotYourTurnError, lambda: game.make_move("alice", 0, 1))

    game.make_move("bob", 1, 0)
    game.make_move("alice", 0, 1)
    game.make_move("bob", 1, 1)
    win = game.make_move("alice", 0, 2)
    assert win.status is GameStatus.WON and win.winner_id == "alice"
    assert win.next_player_id is None
    rejects(GameOverError, lambda: game.make_move("bob", 2, 2))
    rejects(GameOverError, lambda: game.undo())

    print("=== 2. Undo correctly reverts counters (no phantom win) and blocks zombie retries ===")
    g_undo = TicTacToeGame([p1, p2], size=3)
    rejects(UndoError, lambda: g_undo.undo())
    g_undo.make_move("alice", 0, 0, move_id="u-1")
    g_undo.make_move("bob", 1, 0)
    g_undo.make_move("alice", 0, 1, move_id="u-2")
    undone = g_undo.undo()
    assert undone.row == 0 and undone.col == 1
    # Delayed retry of undone move_id must be rejected, not replayed
    rejects(IdempotencyConflictError, lambda: g_undo.make_move("alice", 0, 1, move_id="u-2"))
    # Playing (0, 2) now must NOT trigger a phantom row-0 win (count is 2, not 3)
    res = g_undo.make_move("alice", 0, 2)
    assert res.status is GameStatus.IN_PROGRESS
    g_undo.make_move("bob", 1, 1)
    # Completing row 0 with (0, 1) now wins cleanly
    assert g_undo.make_move("alice", 0, 1).status is GameStatus.WON

    print("=== 3. Draw detection on 3x3 ===")
    g_draw = TicTacToeGame([p1, p2], size=3)
    draw_moves = [
        ("alice", 0, 0), ("bob", 0, 1), ("alice", 0, 2),
        ("bob", 1, 1), ("alice", 1, 0), ("bob", 1, 2),
        ("alice", 2, 1), ("bob", 2, 0), ("alice", 2, 2),
    ]
    last_res: MoveResult | None = None
    for pid, r, c in draw_moves:
        last_res = g_draw.make_move(pid, r, c)
    assert last_res is not None and last_res.status is GameStatus.DRAW and last_res.winner_id is None

    print("=== 4. N x N with K=3 players and M-in-a-row (3-in-a-row on 5x5 off-center diagonal) ===")
    g_big = TicTacToeGame([p1, p2, p3], size=5, win_length=3)
    g_big.make_move("alice", 1, 2)
    g_big.make_move("bob", 0, 0)
    g_big.make_move("carol", 4, 4)
    g_big.make_move("alice", 2, 3)
    g_big.make_move("bob", 0, 1)
    g_big.make_move("carol", 4, 3)
    win_big = g_big.make_move("alice", 3, 4)  # off-center diagonal (1,2)-(2,3)-(3,4)
    assert win_big.status is GameStatus.WON and win_big.winner_id == "alice"

    print("=== 5. Bot runs outside lock; failing bot leaves game intact for next call ===")
    g_bot = TicTacToeGame([p1, p2], size=3)

    class FailingBot:
        def choose_move(self, snapshot: BoardSnapshot, symbol: str) -> tuple[int, int]:
            del snapshot, symbol
            assert not _is_held_here(g_bot._lock), "bot strategy must run outside lock"
            raise TimeoutError("bot timed out thinking")

    class CheckingBot(FirstEmptyBot):
        def choose_move(self, snapshot: BoardSnapshot, symbol: str) -> tuple[int, int]:
            assert not _is_held_here(g_bot._lock), "bot strategy must run outside lock"
            return super().choose_move(snapshot, symbol)

    rejects(TimeoutError, lambda: g_bot.play_bot_turn("alice", FailingBot()))
    # Game is still healthy and it is still Alice's turn
    snap_after_fail = g_bot.snapshot()
    assert snap_after_fail.move_count == 0 and snap_after_fail.current_player_id == "alice"
    bot_res = g_bot.play_bot_turn("alice", CheckingBot())
    assert bot_res.move.row == 0 and bot_res.move.col == 0 and bot_res.next_player_id == "bob"

    print("=== 6. Concurrency: 50 threads race on the same turn & cell; exactly one succeeds ===")
    g_conc = TicTacToeGame([p1, p2], size=3)
    barrier = threading.Barrier(50)
    wins: list[MoveResult] = []
    wins_lock = threading.Lock()

    def race_move(idx: int) -> None:
        barrier.wait()
        try:
            r = g_conc.make_move("alice", 1, 1, move_id=f"race-{idx}")
            with wins_lock:
                wins.append(r)
        except (NotYourTurnError, CellOccupiedError):
            pass

    threads = [threading.Thread(target=race_move, args=(i,)) for i in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(wins) == 1
    assert g_conc.snapshot().move_count == 1
    assert g_conc.snapshot().current_player_id == "bob"

    print("=== 7. Concurrent identical move_id retries all return the single committed result ===")
    same_id_results: list[MoveResult] = []
    b2 = threading.Barrier(20)

    def retry_same_id() -> None:
        b2.wait()
        r = g_conc.make_move("bob", 0, 0, move_id="bob-m1")
        with wins_lock:
            same_id_results.append(r)

    t2 = [threading.Thread(target=retry_same_id) for _ in range(20)]
    for t in t2:
        t.start()
    for t in t2:
        t.join()
    assert len(same_id_results) == 20
    assert len({r.move.seq for r in same_id_results}) == 1
    assert g_conc.snapshot().move_count == 2

    print("Tic-Tac-Toe verified!")
