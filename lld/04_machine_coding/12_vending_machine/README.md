# Machine Coding: Vending Machine System
**Difficulty**: `Medium` | **Language**: `Python 3.10+`

---

## 1. Functional Requirements (FR)
- Select product by item code.
- Insert coins/cash (1, 5, 10, 20).
- Dispense item and return optimal change.
- Cancel transaction and refund inserted money.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- State Pattern (IdleState, HasMoneyState, DispenseState, SoldOutState).
- Greedy change dispensing algorithm.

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
python3 lld/04_machine_coding/12_vending_machine/solution.py
```
