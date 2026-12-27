# Machine Coding: Tic-Tac-Toe (N x N, K Players)
**Difficulty**: `SDE-II / SDE-III` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: checking for a winner quickly on any board size while keeping turns, undo, and bots safe under concurrent calls.
- **Picture it**: a bowling tally sheet that adds points to each lane's running total after every ball instead of walking down the lane to recount every pin from frame one.
- **Key idea**: keep *row, column, and diagonal counters* per player so each `N`-in-a-row check updates at most four numbers, and let bots think outside the lock on an immutable snapshot.
- **Why the simple way fails**: scanning the full board after every move takes `N × N` checks; on a 1,000 × 1,000 board, one move does 1,000,000 cell reads instead of 4 counter updates.
- **Remember**: "Count each player's rows, columns, and diagonals for O(1) win checks, and keep bot thinking and listeners outside the game lock."

---

## 1. Functional Requirements (FR)
- Support an `N x N` board (`N >= 3`) with `K >= 2` players using distinct symbols.
- Enforce turn order, bounds checking, and rejection of moves on already-occupied cells.
- Detect wins across rows, columns, and both diagonals in `O(1)` time for standard `N`-in-a-row games, and support configurable `M`-in-a-row win detection (`3 <= M <= N`) via a pluggable strategy.
- Detect draws immediately when all `N * N` cells are filled with no winner.
- Support `undo()` while a game is in progress, restoring the board, turn pointer, and win-detector counters.
- Support idempotent move submission via `move_id` so network retries do not fail with false turn/occupied errors or double-apply moves.
- Emit move and game-over events to observers (UI, audit log, metrics) without letting observer failures break gameplay.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Atomic check-and-update**: verifying game status, turn ownership, cell availability, and updating the board and win counters must happen inside a single locked critical section.
- **No user code under lock**: bot strategies and event observers must execute outside the game lock so a slow or re-entrant callback cannot deadlock or stall the game.
- **Fault-isolated observers**: an exception in a metrics or notification listener must never roll back or fail a committed move.
- **Immutable snapshots**: exposing board state returns an immutable tuple-of-tuples so callers cannot corrupt internal board memory.

---

## 3. Recommended Design Patterns
- **Strategy Pattern**: `WinDetector` (`CounterWinDetector` in `O(1)` vs `LineScanWinDetector` for `M`-in-a-row) and `BotStrategy` for automated players.
- **Command / History Stack**: each committed move is recorded as an immutable `MoveRecord` so `undo()` cleanly reverses both board cells and win-detector counters.
- **Observer Pattern**: decoupled listeners notified after state commit and outside the lock.

---

## 4. Edge Cases to Cover
- Concurrent threads racing to claim the same cell or play on the same turn: exactly one succeeds.
- Retrying a move with the same `move_id` returns the original `MoveResult`; reusing a `move_id` with different `(player_id, row, col)` raises `IdempotencyConflictError`.
- Undoing a move must decrement `CounterWinDetector` row/column/diagonal counts so a later move cannot trigger a phantom win.
- Undoing on an empty history or after the game has ended raises a domain error.
- Bot strategy raising an error leaves the game state intact and unlocked for subsequent turns.
- Listener raising an exception does not prevent remaining listeners from running or fail `make_move()`.
- `N x N` board with `M < N` win length (e.g., 3-in-a-row on a 5x5 board) detects off-center diagonals.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Player`, `MoveRecord`, `GameStatus`, `BoardSnapshot` | Ask: is `win_length` always `N`, or can it be smaller than `N`? |
| 10–25 | `CounterWinDetector` and `TicTacToeGame.make_move()` under one lock | Check turn, bounds, occupancy, and win in one atomic step |
| 25–35 | `undo()` and `LineScanWinDetector` for `M < N` | Counters work for `M == N`; line scanning handles any `M <= N` |
| 35–48 | `play_bot_turn()` outside the lock and idempotent `move_id` | Mark undone `move_id`s so delayed retries cannot replay them |
| 48–60 | Fault-isolated listeners and concurrent turn-race tests | Test listener errors and two threads playing the same turn |

| Operation | Cost | Why |
|---|---|---|
| Make a move | O(1 + listeners) or O(win_length + listeners) | `CounterWinDetector` updates up to 4 counts; `LineScanWinDetector` scans 4 axes when `win_length < N`, then notifies listeners outside the lock |
| Undo | O(1) | Pops last move, clears cell, decrements counters, and marks `move_id` undone |
| Snapshot or bot turn (`FirstEmptyBot`) | O(N² + listeners) | Copies the `N × N` grid into immutable tuples and scans for the first open cell |
| Memory | O(N² + players × N + moves) | Grid, per-player counter arrays, move history, and `_seen_moves` map |

---

## 6. Follow-Up Interview Questions
1. **How does `O(1)` win detection work, and when does it break?**
   Keep per-player counts for each row, each column, the main diagonal (`row == col`), and the anti-diagonal (`row + col == N - 1`). Increment on move and check `count == N`. It breaks when `win_length < N` because pieces must be contiguous, not just anywhere on the same line—which is why a `LineScanWinDetector` scans the 4 axes around `(row, col)` in `O(win_length)` time.
2. **What happens if `undo()` is called after an idempotent `move_id` was recorded?**
   If you delete the `move_id` on undo, a delayed network retry of the undone move could unexpectedly re-apply it. Keeping the `move_id` marked as undone (or rejecting reuse) prevents zombie retries from replaying undone moves.
3. **Why must bot strategies run outside the lock?**
   A bot running Minimax or calling an external model can take seconds or re-enter read methods on the game. Holding the lock during computation blocks spectators and risks deadlock; instead, take an immutable snapshot, compute the move outside the lock, and submit atomically via `make_move()`.
4. **How would you extend this to millions of concurrent online games?**
   Partition games by `game_id` across stateless game servers (or actors pinned by consistent hashing), store move logs durably with `(game_id, move_seq)` as primary key plus `UNIQUE (game_id, move_id)` for idempotency, and reconstruct in-memory boards from the move log on failover.

---

## 7. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/16_tic_tac_toe/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class TicTacToeGame {
        +make_move(player_id, row, col, move_id) MoveResult
        +play_bot_turn(player_id, strategy, move_id) MoveResult
        +undo() MoveRecord
        +snapshot() BoardSnapshot
        +add_listener(listener)
    }
    class WinDetector {
        <<interface>>
        +on_move(grid, symbol, row, col) bool
        +on_undo(symbol, row, col)
    }
    class CounterWinDetector {
        +on_move(grid, symbol, row, col) bool
    }
    class LineScanWinDetector {
        +on_move(grid, symbol, row, col) bool
    }
    class BotStrategy {
        <<interface>>
        +choose_move(snapshot, symbol) tuple
    }
    class FirstEmptyBot {
        +choose_move(snapshot, symbol) tuple
    }
    class Player {
        +str player_id
        +str symbol
    }
    class MoveRecord {
        +int seq
        +int row
        +int col
    }
    class MoveResult {
        +GameStatus status
        +str winner_id
    }
    TicTacToeGame --> WinDetector
    WinDetector <|.. CounterWinDetector
    WinDetector <|.. LineScanWinDetector
    TicTacToeGame ..> BotStrategy : play_bot_turn
    BotStrategy <|.. FirstEmptyBot
    TicTacToeGame "1" o-- "many" Player
    TicTacToeGame "1" *-- "many" MoveRecord : history
    TicTacToeGame ..> MoveResult : returns
```

### One move
```mermaid
flowchart TD
    A["make_move(player, row, col, move_id), under the lock"] --> B{"move_id seen before?"}
    B -->|same move| R["return the saved result"]
    B -->|different or undone move| X["IdempotencyConflictError"]
    B -->|no| C{"game open, your turn, cell free?"}
    C -->|no| Y["error, nothing changed"]
    C -->|yes| D["place the symbol, ask the win detector"]
    D --> E{"won?"}
    E -->|yes| W["WON"]
    E -->|no| F{"board full?"}
    F -->|yes| G["DRAW"]
    F -->|no| H["next player's turn"]
```

**Say while drawing:** The counter detector checks a win in O(1) by counting symbols per row, column and diagonal instead of scanning the board.
