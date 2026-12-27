# Machine Coding: Snake and Ladder Game
**Difficulty**: `Medium` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: The game is easy. The skill is to keep the rules apart, so that they can be tested and changed.
- **Picture it**: Signposts on a path. "If you stand on 14, go to 4." A snake and a ladder are the same signpost, one pointing down and one pointing up.
- **Key idea**: Keep one map from a cell to the cell where you finally end up. Follow chains of signposts once, when the board is built, and refuse a board with a loop. The dice are passed in from outside, so a test can decide every roll.
- **Why the simple way fails**: Follow the signposts during the game. With a snake from 14 to 4 and a ladder from 4 to 14, the player moves for ever and the program never answers.
- **Remember**: "Snakes and ladders are one map, checked when the board is built, and the dice are injected."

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

## 4. Edge Cases to Cover
- A snake and a ladder that form a loop are refused when the board is built.
- A ladder that ends at the foot of another one: the player goes all the way in one turn.
- The roll goes past the last cell: the player stays.
- Two jumps from one cell, a "snake" that goes up or a jump from the last cell are refused.
- Even-only dice can leave a player stuck on 99, so a game needs a turn limit.
- After somebody has won, another turn is refused.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Board` with one map of jumps | A snake and a ladder are the same thing: from, to |
| 10–20 | Follow chains and find loops at the start | Then each turn is one lookup |
| 20–35 | `Dice` interface and `Game.play_turn()` | Ask: exact roll to win? Another turn after a six? |
| 35–45 | `ScriptedDice` and a full test game | Never test with real randomness |
| 45–60 | New rules, many games at once | Rules go beside the board, not into it |

| Operation | Cost | Why |
|---|---|---|
| One turn | O(1) | Chains were resolved before |
| Build the board | O(j²) at worst | `j` jumps in one long chain. It runs once, and boards are small |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/14_snake_ladder/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **Why reject a loop when the board is built?**
   A snake to a ladder that leads back would trap a player for ever. Checking once at the start gives a clear error and makes every turn O(1).
2. **Can a game never end even without a loop?**
   Yes. With even-only dice, a player on 99 can never roll exactly 1. The turn limit stops it.
3. **How do you test something random?**
   Inject the dice. A scripted dice gives exact turns, and a seeded one can replay a game.
4. **How would you add a rule such as "three sixes lose the turn"?**
   Put turn rules behind an interface that receives the roll history and decides what happens. Keep `Board` unchanged, because it only knows about jumps.

---

## 8. Diagrams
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
