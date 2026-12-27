# Distributed Transactions: 2PC, Saga and Outbox

## In one minute
One database can change several rows atomically. Across several services there is no such built-in promise. Options, in the order to consider them:
1. **Avoid it**: keep data that changes together in one database.
2. **Saga**: a chain of local transactions, with an undo action for each.
3. **Two-phase commit (2PC)**: true atomicity, but everyone can be left waiting.

Whatever you choose, use an **outbox** so that saving data and sending an event cannot get out of step.

**Picture it**: a trip with a flight, a hotel and a car from three companies. *Saga*: book them one after another, and if the car fails, cancel the hotel and the flight. *Two-phase commit*: ask all three to hold a place, and confirm only when all say "ready". If you disappear after they said "ready", all three keep holding. *Outbox*: note the letter you must send in the same diary entry as the booking, so you cannot forget it.

**Where the picture stops**: Cancelling is not the same as "it never happened". While a saga runs, others can see the half-finished trip, and some steps, such as an email, cannot be taken back.

## How it works
**2PC**: the coordinator asks everyone "can you commit?" Each participant prepares and holds its locks. If all say yes, the coordinator orders commit. If the coordinator fails after the yes votes, participants must wait with locks held.

**Saga** for a trip booking:
```mermaid
graph LR
    A[Hold flight] --> B[Hold hotel] --> C[Charge card] --> D[Confirm]
    C -. fails .-> E[Release hotel] --> F[Release flight]
```
- **Orchestration**: one service directs the steps. Easy to follow and monitor.
- **Choreography**: services react to each other's events. Less coupling, but the flow is hard to see beyond a few steps.

**Outbox**: the problem is "save the order, then publish an event". A crash between the two loses the event.
1. In one local transaction, write the order **and** a row in an `outbox` table.
2. A relay reads the outbox, or the database's change log, and publishes.
3. It may publish twice after a crash, so consumers must ignore repeats.

**Idempotent consumer**: in one transaction, insert the event id into `processed_events` (unique) and make the change. If the insert fails, it was already done.

## Use cases
| Case | Choice | Why |
|---|---|---|
| Move money between accounts in one database | Local transaction | No distribution needed |
| Order → payment → stock → delivery | Orchestrated saga | Long steps, each can be undone |
| New user → welcome email, analytics | Outbox and events | Nothing to undo |
| One atomic change across shards of one database | 2PC inside the database | Short, and the database handles recovery |

## When not to use it
- **2PC across services you do not control**, or with steps that take minutes.
- **A saga when others must never see the middle**: money may be reserved while the order later fails. If that is unacceptable, keep the data together.
- **Any of these for work that can simply be retried until it succeeds.**

## Trade-offs
| | 2PC | Saga |
|---|---|---|
| Others see partial results | No, with proper isolation | Yes |
| While running | Locks held | No long locks |
| On failure | Roll back | Run undo actions you must write |
| Availability | All participants needed | Steps can wait and retry |

## What goes wrong
- **The undo action fails**. Fix: retry it until it succeeds, make it safe to repeat, and alert a person if it does not.
- **A step that cannot be undone**, such as an email. Fix: put it last.
- **Two sagas use the same item**. Fix: mark it as pending so others know.
- **The undo arrives before the action** because of a delay. Fix: record the cancel, and refuse the late action.
- **A saga stuck halfway**. Fix: save its state, set a time limit for each step, and monitor old ones.

## Interview questions
1. **Why not save to the database and then publish to Kafka?** A crash between them loses the event. Publishing first may announce something that was never saved. The outbox makes both one local transaction.
2. **What does "exactly once" mean here?** Delivery can repeat, but the *effect* happens once, because consumers remove duplicates.
3. **Payment succeeded but stock ran out. What do you do?** Refund automatically and tell the user. Better: reserve stock first, then charge.
4. **Orchestration or choreography?** Orchestration when the flow has several steps or needs clear status. Choreography for simple reactions.
5. **What is a pivot step?** The point of no return. Steps before it can be undone; steps after it must be retried until they succeed.
6. **How do you check money at the end?** Reconcile: regularly compare your ledger with the provider's records and investigate each difference.
