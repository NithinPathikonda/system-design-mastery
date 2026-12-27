# Machine Coding: Chess Game Engine
**Difficulty**: `Hard` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: A move that fits the piece can still be illegal, because it leaves your own king under attack.
- **Picture it**: What you do at a real board: slide the piece with your finger still on it, look at your king, and slide it back if the king is in danger. Everything must return to exactly where it was.
- **Key idea**: Each piece lists the squares it could go to. For each candidate, play it, test the king, and undo it. A *command* object remembers only what the move changed, so undo is fast and exact.
- **Why the simple way fails**: Check only how the piece moves. White has a king on e1 and a bishop on e2, and a black rook stands on e8 with nothing between. Moving the bishop to d3 fits the bishop's rule, but now the rook attacks the king.
- **Remember**: "Make the move, test the king, take it back. Undo must also restore castling and en passant rights."

---

## 1. Functional Requirements (FR)
- Standard 8x8 chessboard with standard pieces.
- Validate legal moves for Pawn, Knight, Bishop, Rook, Queen, King.
- Detect check, checkmate, castling, and stalemate.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Command Pattern for move execution with full Undo/Redo history stack.
- Polymorphic Piece classes with clear boundary validation.

---

## 3. Recommended Design Patterns
- Polymorphism: each piece creates its own moves
- Command: `MoveCommand` runs and exactly undoes a move
- Attack detection is separate from legal moves, which avoids endless recursion

---

## 4. Edge Cases to Cover
- A pinned piece may not move away and open its own king to attack.
- Castling is refused in check, through an attacked square, or after the king or rook has moved.
- En passant is possible only directly after the double step.
- A pawn on the last rank must say what it becomes.
- No legal move: checkmate if the king is attacked, stalemate if not.
- Undo restores everything, also the rights lost when a rook was captured.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Square`, `Move`, `Piece`, board as a map | Ask: which special moves are in scope? |
| 10–25 | Moves of rook, bishop, queen, knight, king | Two kinds: those that slide and those that step |
| 25–35 | Pawns | Their moves and their attacks are different |
| 35–45 | `MoveCommand` with undo | Store what changed, not a copy of the board |
| 45–60 | Check test, then mate and stalemate | Play the move, look at the king, take it back |

| Operation | Cost | Why |
|---|---|---|
| Moves of one side | O(m × a) | `m` candidate moves, each with one attack test `a` |
| Undo or redo | O(1) | A few squares and flags |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/11_chess/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **How do you check that a move does not leave your king in check?**
   Play the move, test whether the king is attacked, then undo it. It is simple and correct, and it covers special cases such as pins and en passant.
2. **Why does `MoveCommand` store more than the two squares?**
   Undo must also restore the captured piece, castling rights, the en passant square and a promoted pawn. Forgetting one gives rare bugs many moves later.
3. **How do you test a move generator?**
   With perft: count all positions to a fixed depth and compare with published numbers. One wrong rule changes the count.
4. **How would you add draw by repetition?**
   Keep a count per position after each move. The key needs the board, the side to move, castling rights and the en passant option. Undo must reduce the count again.

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class Game {
        +Color turn
        +legal_moves() List
        +Status status
        +play(text) Status
        +undo() bool
        +redo() bool
    }
    class Board {
        +Dict pieces
        +FrozenSet castling
        +Square en_passant
        +is_attacked(square, by) bool
        +in_check(color) bool
    }
    class MoveCommand {
        +Move move
        +execute()
        +undo()
    }
    class Piece {
        <<abstract>>
        +Color color
        +attacks(board, at) Iterator
        +moves(board, at) Iterator
    }
    class SlidingPiece {
        <<abstract>>
        +attacks(board, at) Iterator
    }
    class SteppingPiece {
        <<abstract>>
        +attacks(board, at) Iterator
    }
    class Rook
    class Bishop
    class Queen
    class Knight
    class King {
        +moves(board, at) Iterator
    }
    class Pawn {
        +attacks(board, at) Iterator
        +moves(board, at) Iterator
    }
    Game *-- Board
    Game o-- MoveCommand : undo and redo stacks
    MoveCommand --> Board
    Board o-- Piece
    Piece <|-- SlidingPiece
    Piece <|-- SteppingPiece
    Piece <|-- Pawn
    SlidingPiece <|-- Rook
    SlidingPiece <|-- Bishop
    SlidingPiece <|-- Queen
    SteppingPiece <|-- Knight
    SteppingPiece <|-- King
```

### Playing a move
```mermaid
flowchart TD
    A["play(text)"] --> B["ask every own piece for its moves"]
    B --> C["for each move: execute, is my king attacked?, undo"]
    C --> D{"any legal move left?"}
    D -->|no| X["GameOverError"]
    D -->|yes| E{"is this move one of them?"}
    E -->|no| Y["IllegalMoveError"]
    E -->|yes| F["execute, push on the undo stack, clear redo, switch turn"]
    F --> G["return the status for the other side"]
```

**Say while drawing:** Pieces know how they move. Only the game knows whether a move leaves the king in check.
