# Machine Coding: Elevator Control Dispatcher
**Difficulty**: `Hard` | **Language**: `Python 3.15`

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

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/05_elevator_system/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **What is the difference between SCAN and LOOK?**
   SCAN always travels to the last floor before turning. LOOK turns as soon as no request is left ahead, so it wastes less travel.
2. **Why must a hall call carry a direction?**
   So a car going up does not stop for someone who wants to go down. That person would ride the wrong way and the car would stop twice. The exception is the car's last stop, where it turns around.
3. **Could a request wait forever?**
   Not with LOOK once a car owns it: the car finishes one direction, turns, and passes every pending floor. A rule that always serves the nearest call first can starve far floors.
4. **A car breaks down with calls assigned to it. What happens?**
   `set_in_service(car, False)` moves its hall calls to other cars and refuses new buttons. For a real fault passengers cannot be delivered, so you would also raise an alarm and need a separate stuck state.

---

## 6. Diagrams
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
