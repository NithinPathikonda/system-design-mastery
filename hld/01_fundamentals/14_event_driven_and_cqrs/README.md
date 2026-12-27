# Event-Driven Architecture, CQRS and Event Sourcing

## In one minute
- **Event-driven**: a service announces "OrderPlaced" and others react. The sender does not know who listens.
- **CQRS**: use one model to change data and another to read it.
- **Event sourcing**: store every change as the source of truth, and compute the current state from them.

They are separate ideas. You can use any one without the others.

**Picture it**: a hospital. "New patient in bed 4" is written on the ward board. The pharmacy, the kitchen and the cleaning team all read it, and whoever wrote it does not need to know who looks (*event-driven*). A nurse changes a patient's file only by strict rules, while a screen in the corridor shows a short overview that is copied from the files and is only for reading (*CQRS*). The file never says just "better now". It keeps every entry, and reading them in order tells you how the patient is today (*event sourcing*).

**Where the picture stops**: people notice when they read the same line twice. An event can arrive twice, late or in the wrong order, and each listener must handle that itself. The overview can also be a little behind the files, so do not make a strict decision from it.

## How it works
| Message type | Meaning | Example |
|---|---|---|
| Command | "Please do this", to one receiver, may be refused | `ReserveStock` |
| Event | "This happened", to anyone, a fact | `StockReserved` |

```mermaid
graph LR
    C[Command] --> W[Write model: checks rules]
    W --> DB[(Orders database)]
    DB --> O[Outbox / change stream]
    O --> R1[(Search view)]
    O --> R2[(Seller dashboard view)]
    Q[Queries] --> R1
    Q --> R2
```

**Event sourcing example**: an account holds `Opened`, `Deposited 100`, `Withdrew 30`. The balance, 70, is calculated. For long histories, save a **snapshot** now and then and replay only what follows.

**What goes in an event?** Either just an id, and readers call back for details, or the full data, and readers need no call. Full data is more independent but creates more copies.

## Use cases
| Case | Choice | Why |
|---|---|---|
| Order placed → email, analytics, loyalty points | Events | Add listeners without changing the order service |
| Complex checkout with fast dashboards | CQRS | Each side gets the shape it needs |
| Bank ledger | Event sourcing | History is the product, and audits need it |
| Undo in an editor | Event sourcing | Changes can be replayed |

## When not to use it
- **Simple create-and-edit apps**: CQRS and event sourcing add work with little return.
- **When the caller needs the answer now**: use a direct call.
- **Event sourcing with frequent deletion of personal data**: possible, for example by encrypting each person's data and destroying the key, but it needs planning.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Events over direct calls | Services fail and deploy separately | Harder to trace; results arrive later |
| CQRS | Fast, simple reads | Read side lags; two models to maintain |
| Event sourcing | Full history, rebuild any view | Old event formats must work forever |

## What goes wrong
- **User sees old data after saving**. Fix: show the saved result directly, or wait for that version.
- **Events handled out of order**. Fix: use the entity id as the partition key, and a version number to spot gaps.
- **Event format changed and readers break**. Fix: only add optional fields, and check compatibility before release.
- **Replaying events sends emails again**. Fix: separate building views from actions in the outside world.
- **Nobody knows the full flow**. Fix: pass a correlation id through every message.

## Interview questions
1. **Event or command?** An event states a past fact and has any number of listeners. A command asks one service to act and can fail.
2. **Does CQRS need two databases?** No. It can be two models over one database. Separate stores are an option when the needs differ greatly.
3. **How do you fix a bug in a read view?** Correct the code, rebuild the view from the events beside the old one, then switch.
4. **How is event sourcing different from an audit log?** In event sourcing the events *are* the data. An audit log is a side record and can miss changes.
5. **How do you guarantee ordering?** Only per key, by sending one entity's events to one partition. Global order would limit you to one line of processing.
6. **When would you refuse to use events?** When a step must finish before you answer the user, such as checking the password at login.
