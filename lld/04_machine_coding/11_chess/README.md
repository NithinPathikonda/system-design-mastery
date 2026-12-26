# Machine Coding: Chess Game Engine
**Difficulty**: `Hard` | **Language**: `Python 3.10+`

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
- Strategy Pattern for pluggable policies
- Factory Pattern for object instantiation
- Thread-safe repository / state handling

---

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/11_chess/solution.py
```
