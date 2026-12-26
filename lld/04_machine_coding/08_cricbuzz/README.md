# Machine Coding: Cricbuzz / Live Score Tracker
**Difficulty**: `Hard` | **Language**: `Python 3.10+`

---

## 1. Functional Requirements (FR)
- Ball-by-ball commentary and score update.
- Support match types (T20, ODI, Test) and innings state.
- Calculate bowler economy, batsman strike rates, and team totals.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Observer Pattern pushing real-time score events to subscribers.
- State Machine validating legal vs illegal deliveries (No-ball, Wide, Wicket).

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
python3 lld/04_machine_coding/08_cricbuzz/solution.py
```
