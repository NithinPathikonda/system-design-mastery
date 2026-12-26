# Machine Coding: Multilevel Parking Lot System
**Difficulty**: `Hard` | **Language**: `Python 3.10+`

---

## 1. Functional Requirements (FR)
- Multi-floor parking lot with different spot types (Compact, Large, Motorcycle, EV).
- Vehicle entry gives ticket with timestamp and allocated spot.
- Vehicle exit calculates fee based on duration and vehicle type.
- Support multiple entry and exit gates.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Thread-safe spot allocation under concurrent entry gates.
- Extensible fee calculation strategies (Flat, Hourly, Peak hour).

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
python3 lld/04_machine_coding/01_parking_lot/solution.py
```
