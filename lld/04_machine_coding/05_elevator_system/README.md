# Machine Coding: Elevator Control Dispatcher
**Difficulty**: `Hard` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: Deciding where to go next while new calls keep coming in.
- **Picture it**: A bus on one long road. It does not turn round for each passenger. It drives on as long as somebody ahead needs it, and only then goes back.
- **Key idea**: This rule is called *LOOK*: continue in one direction while there is work ahead, then turn. A separate part, the dispatcher, decides which car answers a call, so you can change that rule without touching the car.
- **Why the simple way fails**: Serve the buttons in the order they were pressed. A car on floor 5 with the buttons 9, 2, 8 and 3 travels 22 floors. With LOOK it stops at 3, 2, 8 and 9, and travels 10.
- **Remember**: "Keep going while there is work ahead, then turn. Moving a car and choosing a car are two different jobs."

---

## 1. Functional Requirements (FR)
- Multiple elevators across multiple floors.
- Internal panel (destination floor) and External panel (Up/Down call).
- Elevator moves, stops at requested floors, opens doors.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Efficient dispatch algorithm (LOOK / SCAN) to minimize wait times.
- Clear car states (IDLE, UP, DOWN) and a maintenance mode that hands calls to other cars.

---

## 3. Recommended Design Patterns
- Strategy: `Dispatcher` picks a car from read-only snapshots
- State machine: IDLE, UP, DOWN, plus an out-of-service flag
- LOOK: keep the direction while there is work ahead, then turn

---

## 4. Edge Cases to Cover
- A car going up passes someone who wants to go down, unless that floor is its last stop.
- Two people press the same hall button: one car comes, not two.
- Up on the top floor, down on the ground floor and floor 2.5 are refused.
- A car leaves service: it still delivers its passengers, and other cars take its hall calls.
- The dispatcher fails while calls are being moved: no call is lost.
- The last car in service cannot be switched off while hall calls wait for it.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Direction`, hall call and car button | Ask: how many cars, and what should be shortest, waiting or travel? |
| 10–30 | One car: `step()` with the LOOK rule | Keep going while there is work ahead, then turn |
| 30–45 | `Dispatcher` and `call()` | It sees read-only copies, so it cannot change a car |
| 45–55 | Out of service | Move the calls first, then report success |
| 55–60 | A test that every call is served once | Simulated steps, no sleeping |

| Operation | Cost | Why |
|---|---|---|
| One step of one car | O(stops) | It looks for work ahead |
| Dispatch a call | O(cars + all their stops) | One estimate per car, and each looks at that car's stops |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/05_elevator_system/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **What is the difference between SCAN and LOOK?**
   SCAN always travels to the last floor before turning. LOOK turns as soon as no request is left ahead, so it wastes less travel.
2. **Why must a hall call carry a direction?**
   So a car going up does not stop for someone who wants to go down. That person would ride the wrong way and the car would stop twice. The exception is the car's last stop, where it turns around.
3. **Could a request wait forever?**
   Not with LOOK once a car owns it: the car finishes one direction, turns, and passes every pending floor. A rule that always serves the nearest call first can starve far floors.
4. **A car breaks down with calls assigned to it. What happens?**
   `set_in_service(car, False)` moves its hall calls to other cars and refuses new buttons. For a real fault passengers cannot be delivered, so you would also raise an alarm and need a separate stuck state.

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class ElevatorSystem {
        +call(floor, direction) int
        +press(car_id, floor)
        +set_in_service(car_id, in_service)
        +step() dict
        +view(car_id) CarView
    }
    class _Car {
        +int floor
        +Direction direction
        +bool in_service
        +set buttons
        +dict calls
        +step() int
    }
    class Dispatcher {
        <<interface>>
        +choose(cars, floor, direction) int
    }
    class ShortestTravelDispatcher {
        +choose(cars, floor, direction) int
    }
    class CarView {
        +int car_id
        +int floor
        +Direction direction
        +frozenset stops
    }
    class Direction {
        <<enumeration>>
        UP
        DOWN
        IDLE
    }
    ElevatorSystem "1" *-- "many" _Car
    ElevatorSystem --> Dispatcher
    Dispatcher <|.. ShortestTravelDispatcher
    Dispatcher ..> CarView : reads
    _Car --> Direction
```

### Direction of one car (LOOK)
```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> UP: work above, or an up call here
    IDLE --> DOWN: work below, or a down call here
    UP --> UP: work still above
    DOWN --> DOWN: work still below
    UP --> DOWN: nothing left above
    DOWN --> UP: nothing left below
    UP --> IDLE: last stop served
    DOWN --> IDLE: last stop served
```

**Say while drawing:** A car turns only when nothing is left ahead. Out of service is a separate flag, because such a car still delivers its passengers.
