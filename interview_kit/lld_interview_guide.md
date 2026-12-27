# LLD Machine Coding Interview Guide

For a 60 to 90 minute round. Ask early whether they want running code, a class diagram, or both.

## Time plan (90 minutes)

| Minutes | Step | Say or produce |
|---|---|---|
| 0–10 | Requirements | 4 to 6 features, what is out of scope, concurrency yes or no |
| 10–20 | Model | Entities, their responsibilities, one class diagram |
| 20–25 | Interfaces | Method signatures and the errors they raise |
| 25–65 | Code | The main flow working end to end first |
| 65–80 | Edge cases and tests | Run it; show a failure case and a concurrency case |
| 80–90 | Extensions | What changes for their new requirement |

For 60 minutes, cut extensions and keep a working main flow.

## Questions to ask first
- Which operations matter most?
- Many threads or one? One process or several?
- Is data in memory only?
- What happens when something runs out (seats, stock, spots)?
- Are external calls involved (payment, notification)? What if one times out?

## From words to classes
- Nouns become candidate classes; verbs become methods.
- A method goes on the class that owns the data it changes.
- An `Enum` for a fixed set of states; a frozen dataclass for values such as money or an address.
- An interface only where you expect a second implementation or need a fake in tests.

## Class diagram example
A small sketch like this is enough. See the [drawing guide](./drawing_guide.md) for the other diagrams, and section 6 or 7 of each [coding problem](../lld/04_machine_coding/01_parking_lot/README.md) for one that matches real code.

```mermaid
classDiagram
    class ParkingLot {
        +park(vehicle) Ticket
        +leave(ticket_id) Money
    }
    class Spot {
        +SpotSize size
        +bool free
    }
    class Ticket {
        +str ticket_id
        +datetime entered_at
    }
    class PricingStrategy {
        <<interface>>
        +price(ticket, now) Money
    }
    ParkingLot "1" *-- "many" Spot
    ParkingLot "1" o-- "many" Ticket
    ParkingLot --> PricingStrategy
    Ticket --> Spot
```

`*--` is composition (the part lives and dies with the whole), `o--` aggregation, `-->` a reference.

## Shape of the code
1. Errors: one base class per problem, specific subclasses.
2. Values and enums.
3. Interfaces for outside services (`Protocol`).
4. The service class that holds state and the lock.
5. A `__main__` block that asserts the behaviour.

Start from the [template](../templates/lld_template.py) and compare with [BookMyShow](../lld/04_machine_coding/07_bookmyshow/solution.py).

## Thread safety in one pass
- Which data is shared and changed? Guard exactly that.
- Make check-then-act one step under the lock.
- Release the lock before any external call or callback. Mark the item as "in progress" first, so no one else takes it, then settle the result under the lock again.
- Snapshot the listener list under the lock, notify outside it.

## Testing checklist
- Normal flow.
- Invalid input raises your error, not `KeyError`.
- Full or empty (no seats, no stock).
- The same request twice.
- Two threads racing for the last item: exactly one wins.
- External call declines, and times out.
- State is unchanged after a failed operation.

## Common ways to lose marks
- Coding before agreeing on requirements.
- One class that does everything.
- Patterns added with no reason.
- Nothing runs.
- `float` for money.
- Silence: say what you are doing and why.
