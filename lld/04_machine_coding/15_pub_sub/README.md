# Machine Coding: In-Memory Pub-Sub Messaging Broker
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15`

---

## 1. Functional Requirements (FR)
- Publishers publish messages to named Topics.
- Consumers subscribe to Topics as part of a Consumer Group.
- Messages dispatched to all consumer groups; within a group, load-balanced.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Thread-safe offset tracking per consumer group.
- Non-blocking publish with async subscriber workers.

---

## 3. Recommended Design Patterns
- Append-only log per topic; each consumer group has its own position
- Worker thread per member, sleeping on a condition variable
- Retry, then dead letters for messages that keep failing

---

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/15_pub_sub/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **Which delivery guarantee is this?**
   At least once: a message counts as done only after the handler returns, so a crash in between can repeat it. Handlers must be idempotent. Marking it done first would be at most once.
2. **Why is order not guaranteed inside a group?**
   Members take messages in parallel, so message 6 can finish before message 5. For order per customer, split the topic into partitions by customer and give each partition to one member at a time.
3. **Message 5 is slow but 6 and 7 are done. What is committed?**
   Only up to 4. The position never passes unfinished work, so a restart repeats 6 and 7 but does not lose 5.
4. **The log grows for ever. What do you do?**
   Keep messages for a fixed time or size and delete old segments. A group that is further behind than that loses messages, so alert on lag early.

---

## 6. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class Broker {
        +create_topic(name)
        +publish(topic_name, payload) int
        +subscribe(topic_name, group_name, handler, start) Subscription
        +lag(topic_name) Dict
        +close()
    }
    class _Topic {
        +List log
        +Condition cond
    }
    class _Group {
        +int next_offset
        +int committed
        +Set finished
        +complete(offset)
    }
    class Subscription {
        +unsubscribe()
    }
    class Message {
        +str topic
        +int offset
        +object payload
    }
    class DeadLetter {
        +Message message
        +str group
        +str error
    }
    Broker "1" *-- "many" _Topic
    _Topic "1" *-- "many" Message : append only
    _Topic "1" *-- "many" _Group
    Subscription --> _Topic
    Subscription --> _Group : member of
    Broker o-- DeadLetter
```

### Delivering one message
```mermaid
sequenceDiagram
    participant P as Publisher
    participant T as Topic log
    participant S as Subscription thread
    participant H as Handler
    P->>T: publish(topic, payload)
    T-->>P: offset
    T->>S: wake up
    Note over S,T: lock, claim next_offset, unlock
    loop until it works or attempts run out
        S->>H: message
    end
    alt handler worked
        S->>T: complete(offset)
    else every attempt failed
        S->>T: save a dead letter, complete(offset)
    end
    Note over T: committed moves up to the first unfinished offset
```

**Say while drawing:** Each group has its own position in the same log. A message counts as done only after the handler, so delivery is at least once.
