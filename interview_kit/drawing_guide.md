# How to Draw in an Interview

A drawing helps the interviewer follow you. It does not need to be pretty. It needs clear names, arrows with a meaning, and you talking while you draw.

## Which diagram, when

| Diagram | Answers | Use it in | Example here |
|---|---|---|---|
| Architecture (boxes and arrows) | What are the parts, and who talks to whom? | Every system design round | [TinyURL](../hld/03_case_studies/01_tinyurl/design.md) |
| Class | Which classes exist and what does each one own? | Every LLD round | [Parking Lot](../lld/04_machine_coding/01_parking_lot/README.md) |
| Sequence | In what order do things happen, and what if a step fails? | Payments, bookings, retries, any outside call | [BookMyShow](../lld/04_machine_coding/07_bookmyshow/README.md) |
| State | Which states can one thing be in, and what moves it? | Orders, rides, elevators, vending machines, ATMs | [Food Delivery](../lld/04_machine_coding/20_food_delivery/README.md) |

A flowchart shows the decisions inside one method, like [LRU put](../lld/04_machine_coding/04_lru_lfu_cache/README.md). Two diagrams are usually enough for one round.

## 1. Architecture

Draw in this order:
1. The user on the left (or top), then the entry point: load balancer or API gateway.
2. The service that does the main job, then its database.
3. **Stop and walk one request through it.** Now you have a working design.
4. Add a part only when a requirement needs it, and say which one: "Reads are far more than writes, so I add a cache."
5. Add queues and workers for work the user does not wait for.
6. Mark what happens when one box dies.

```mermaid
flowchart LR
    U[User] -->|1 request| G[API gateway]
    G -->|2| S[Order service]
    S -->|3 save| D[(Orders DB)]
    S -->|4 read first| C[(Cache)]
    S -.->|5 later| Q[[Queue]]
    Q -.-> W[Email worker]
```

Solid arrow: the caller waits. Dashed arrow: it does not wait. Numbers show the order.

## 2. Class diagram

Draw in this order:
1. The one class that callers use, with its 3 to 5 public methods.
2. The things it owns.
3. Interfaces, only where something can change or must be faked in tests.
4. The arrows. Then say who holds the lock.

| Arrow | Read it as | Example |
|---|---|---|
| `*--` filled diamond | owns, and it cannot live alone | a show owns its seat map |
| `o--` empty diamond | groups, but it can live alone | a team and its players |
| `-->` | keeps a reference to | the service and its pricing rule |
| `..>` dashed | only uses or returns | a method that returns a receipt |
| `<\|--` triangle | is a kind of | a pawn is a piece |
| `<\|..` dashed triangle | implements | hourly fee implements the fee interface |

The diamond sits on the owner's side. The triangle points at the parent. If you forget the exact arrow, draw a plain line and write the word on it.

Leave out getters, private helpers and most fields. Show a field only if it matters to your explanation, such as `state` or `version`.

## 3. Sequence diagram

Draw in this order:
1. One column per part: user, service, outside system. Four or five at most.
2. The normal flow, from top to bottom.
3. **The failure.** Box the step that can fail and show three results: yes, no, and no answer.
4. Mark where the lock is taken and released. No arrow to an outside system may leave while you hold it.

```mermaid
sequenceDiagram
    actor U as User
    participant S as Service
    participant P as Payment provider
    U->>S: pay, with a key
    Note over S: save as PAYING
    S->>P: charge, same key
    alt yes
        P-->>S: paid
        S-->>U: confirmed
    else no
        P-->>S: declined
        S-->>U: declined
    else no answer
        P--xS: timeout
        S-->>U: still checking
        Note over S: ask the provider later, do not charge again
    end
```

This one flow fits most payment questions. Learn to draw it from memory.

## 4. State diagram

Draw in this order:
1. The start, then the states of the normal path in a line.
2. An arrow for every move, labelled with the method or event.
3. The failure states: declined, expired, cancelled, **unknown**.
4. Check each state: how do I leave it? If you cannot and it is not a final state, something gets stuck.

Then say: "Any move that is not on this drawing raises an error."

## What to say while drawing
- Before: "I'll draw the main flow first, then we can go deeper where you like."
- Each box: what it does, in one sentence.
- Each arrow: what is sent, and whether the caller waits.
- After: "Let me walk one write and one read through this." Then: "What if this part is down?"
- Changing it: "I'd move this", and cross it out. Changing your mind for a reason is a good sign.

## Common mistakes
- Drawing for five minutes in silence.
- Ten boxes before one request works.
- Lines with no direction and no label.
- A box named "Service" or "Manager".
- A cache, queue or shard that no requirement asked for.
- Only the happy path.
- One database icon with no word on what it stores.

## Tools
Ask before the round which tool you will use, and practise in that one. On paper or a whiteboard, use plain boxes. A database can be a box with "DB" on it.

In this repo the diagrams are written in Mermaid, which GitHub shows as a picture. You do not need to learn Mermaid for interviews.

## Practise
Reading a diagram is not the same as drawing one. Use the [drawing drills](./mock_interviews.md#drawing-drills): draw from memory, then compare.
