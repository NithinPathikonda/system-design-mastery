# Machine Coding: Cricbuzz / Live Score Tracker
**Difficulty**: `Hard` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: One ball changes many numbers, and each kind of ball changes different ones.
- **Picture it**: A printed form for the scorer. There is one row for each kind of ball, with ticks in the columns "team", "batter", "bowler" and "counts as a ball". The scorer finds the row and follows the ticks.
- **Key idea**: Write the rules as *data*, one row per kind of extra. Check the whole ball first, then update all totals together, then tell the listeners.
- **Why the simple way fails**: Write an `if` in every place that counts something. A wide gives the team a run, but it is not a ball for the over or for the batter. Forget that in one place and an over with two wides ends after 6 deliveries instead of 8.
- **Remember**: "The rules are a table, and a ball is checked completely before any number changes."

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

## 4. Edge Cases to Cover
- A wide adds a run, but not a ball for the over or for the batter.
- Four runs off a no-ball: five for the team, four for the batter.
- Byes go to the team, but not into the bowler's figures.
- A run out is not credited to the bowler.
- A batter cannot be bowled off a wide, and the ball is refused without any change.
- Strike changes on odd runs and again at the end of the over.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Delivery`, `Extra`, `Wicket`, `Team` | Ask: which formats, and which rare rules can we skip? |
| 10–30 | `Innings.bowl()` | Check the ball first, then change the score |
| 30–40 | A table of rules for extras | One row per extra and no nested `if` |
| 40–50 | `Match`: innings change, target, result | An innings knows nothing about winning |
| 50–60 | Subscribers, test one over by hand | A broken subscriber must not stop scoring |

| Operation | Cost | Why |
|---|---|---|
| One ball | O(1 + subscribers) | All totals are kept up to date |
| Score or strike rate | O(1) | No replay is needed |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/08_cricbuzz/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **A scorer enters a wrong ball. How do you correct it?**
   This solution keeps only running totals, so it would need a change. Keep the balls as a list of events and calculate the score from them. To correct one, replace the event and replay the innings. Then publish a correction, because subscribers already saw the old score.
2. **How do you send one ball to millions of viewers?**
   The scoring service publishes one event. A separate layer of push servers, or a cached score behind a CDN, fans it out. Scoring must never wait for viewers.
3. **Two scorers send the same ball after a network retry. What do you do?**
   Give each ball a client ID or an expected sequence number, for example "ball 47". Reject or ignore it if that ball is already recorded.
4. **Why use a table for wides and no-balls?**
   Each extra differs in a few facts: is it a legal ball, does the batter face it, is it charged to the bowler. A table keeps them side by side, and a new kind needs a row and no new branches.

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class Match {
        +str result
        +bowl(ball) ScoreEvent
        +declare()
        +subscribe(subscriber) Callable
    }
    class Innings {
        +int runs
        +int wickets
        +int legal_balls
        +bool is_closed
        +bowl(ball) ScoreEvent
        +declare()
    }
    class Delivery {
        +str bowler
        +int runs
        +Extra extra
        +Wicket wicket
    }
    class ExtraRule {
        +int penalty
        +bool is_legal
        +bool is_faced
    }
    class MatchFormat {
        +str name
        +int overs
        +int innings_per_side
    }
    class BatterStats {
        +int runs
        +int balls
    }
    class BowlerStats {
        +int runs
        +int wickets
    }
    class Team {
        +str name
        +Sequence players
    }
    class ScoreEvent {
        +str score
        +str overs
        +str commentary
    }
    Match "1" *-- "many" Innings
    Match --> MatchFormat
    Innings --> Team
    Innings "1" *-- "many" BatterStats
    Innings "1" *-- "many" BowlerStats
    Innings ..> Delivery
    Delivery ..> ExtraRule : by extra type
    Match ..> ScoreEvent : sends to subscribers
```

### Life of a match
```mermaid
stateDiagram-v2
    state "Innings open" as Open
    state "Innings closed" as Closed
    state "Match over" as Over
    [*] --> Open
    Open --> Open: bowl()
    Open --> Closed: all out, overs done, target reached or declare()
    Closed --> Open: more innings to play
    Closed --> Over: last innings done, or won by an innings
    Over --> [*]
```

**Say while drawing:** One innings knows nothing about winning. The match decides what comes after it closes.
