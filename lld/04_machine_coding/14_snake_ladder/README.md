# Machine Coding: Snake and Ladder Game
**Difficulty**: `Medium` | **Language**: `Python 3.15`

---

## 1. Functional Requirements (FR)
- Configurable board (e.g., 100 cells) with customizable snakes and ladders.
- N players take turns rolling a dice.
- First player reaching exact cell 100 wins.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Strategy Pattern for Dice (Normal 1-6, Crooked even-only, Multi-dice).
- Cycle detection preventing infinite loops during board configuration.

---

## 3. Recommended Design Patterns
- Strategy: dice are pluggable and use an injected random source
- Composite: `MultiDice` adds up any dice
- Jump chains are resolved when the board is built

---

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/14_snake_ladder/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **Why reject a loop when the board is built?**
   A snake to a ladder that leads back would trap a player for ever. Checking once at the start gives a clear error and makes every turn O(1).
2. **Can a game never end even without a loop?**
   Yes. With even-only dice, a player on 99 can never roll exactly 1. The turn limit stops it.
3. **How do you test something random?**
   Inject the dice. A scripted dice gives exact turns, and a seeded one can replay a game.
4. **How would you add a rule such as "three sixes lose the turn"?**
   Put turn rules behind an interface that receives the roll history and decides what happens. Keep `Board` unchanged, because it only knows about jumps.

---

## 6. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class Game {
        +str winner
        +Dict positions
        +play_turn() Turn
        +play(max_turns) str
    }
    class Board {
        +int size
        +land_on(cell) int
    }
    class Dice {
        <<interface>>
        +roll() int
    }
    class NormalDice {
        +roll() int
    }
    class CrookedDice {
        +roll() int
    }
    class MultiDice {
        +roll() int
    }
    class Turn {
        +str player
        +int rolled
        +int start
        +int end
    }
    Game --> Board
    Game --> Dice
    Dice <|.. NormalDice
    NormalDice <|-- CrookedDice
    Dice <|.. MultiDice
    MultiDice o-- Dice : adds up
    Game ..> Turn : returns
```

### One turn
```mermaid
flowchart TD
    A["play_turn()"] --> B["first player in the queue rolls"]
    B --> C{"past the last cell?"}
    C -->|yes| D["stay where you are"]
    C -->|no| E["land_on(cell): follow snakes and ladders"]
    D --> F{"on the last cell?"}
    E --> F
    F -->|yes| G["this player wins"]
    F -->|no| H["move the player to the back of the queue"]
```

**Say while drawing:** The board resolves chains of jumps once, when it is built, so every turn is a simple lookup.
