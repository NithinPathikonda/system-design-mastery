# Machine Coding: Cricbuzz / Live Score Tracker
**Difficulty**: `Hard` | **Language**: `Python 3.15`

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
- Observer: subscribers receive every ball
- State machine: an innings or match refuses balls once it is over
- Rule table for extras instead of `if/elif`

---

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/08_cricbuzz/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **A scorer enters a wrong ball. How do you correct it?**
   This solution keeps only running totals, so it would need a change. Keep the balls as a list of events and calculate the score from them. To correct one, replace the event and replay the innings. Then publish a correction, because subscribers already saw the old score.
2. **How do you send one ball to millions of viewers?**
   The scoring service publishes one event. A separate layer of push servers, or a cached score behind a CDN, fans it out. Scoring must never wait for viewers.
3. **Two scorers send the same ball after a network retry. What do you do?**
   Give each ball a client ID or an expected sequence number, for example "ball 47". Reject or ignore it if that ball is already recorded.
4. **Why use a table for wides and no-balls?**
   Each extra differs in a few facts: is it a legal ball, does the batter face it, is it charged to the bowler. A table keeps them side by side, and a new kind needs a row and no new branches.
