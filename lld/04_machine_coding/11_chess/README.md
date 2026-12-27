# Machine Coding: Chess Game Engine
**Difficulty**: `Hard` | **Language**: `Python 3.15`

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

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/11_chess/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **How do you check that a move does not leave your king in check?**
   Play the move, test whether the king is attacked, then undo it. It is simple and correct, and it covers special cases such as pins and en passant.
2. **Why does `MoveCommand` store more than the two squares?**
   Undo must also restore the captured piece, castling rights, the en passant square and a promoted pawn. Forgetting one gives rare bugs many moves later.
3. **How do you test a move generator?**
   With perft: count all positions to a fixed depth and compare with published numbers. One wrong rule changes the count.
4. **How would you add draw by repetition?**
   Keep a count per position after each move. The key needs the board, the side to move, castling rights and the en passant option. Undo must reduce the count again.

---

## 6. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class Game {
        +Color turn
        +legal_moves() List
        +status() Status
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
