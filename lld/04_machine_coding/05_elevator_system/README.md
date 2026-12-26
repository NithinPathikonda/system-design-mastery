# Machine Coding: Elevator Control Dispatcher
**Difficulty**: `Hard` | **Language**: `Python 3.10+`

---

## 1. Functional Requirements (FR)
- Multiple elevators across multiple floors.
- Internal panel (destination floor) and External panel (Up/Down call).
- Elevator moves, stops at requested floors, opens doors.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Efficient dispatch algorithm (LOOK / SCAN) to minimize wait times.
- State Pattern for elevator states (IDLE, UP, DOWN, MAINTENANCE).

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
python3 lld/04_machine_coding/05_elevator_system/solution.py
```
