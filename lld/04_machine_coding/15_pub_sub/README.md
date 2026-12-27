# Machine Coding: In-Memory Pub-Sub Messaging Broker
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: Many readers want the same messages, and each one reads at a different speed.
- **Picture it**: A series on a streaming service. The episodes stay where they are. Each household only remembers which episode comes next. A slow household does not hold up the others, and a new one can start from the first episode.
- **Key idea**: Messages are added to a *log* and never changed. Each group stores only a position in it. Inside a group, a message is given to one member. A message that keeps failing is moved aside, so the next one can go on.
- **Why the simple way fails**: Call every reader inside `publish()`. If one reader needs *1 second*, every publish takes at least a second, and one broken reader disturbs all the others.
- **Remember**: "One shared log, one position per group, and handlers that can safely see a message twice."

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

## 4. Edge Cases to Cover
- Two groups each get all messages. Inside one group, no message goes to two members.
- A message fails three times: it goes to the dead letters and the next one continues.
- Message 5 is still running and 6 is done: the saved position stays before 5.
- A slow group does not slow down publishing.
- A new group can start from the beginning or from now. An old one continues where it was.
- Close finishes the waiting messages and refuses new ones.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Message`, topic as a list | Ask: must order be kept, and may a message repeat? |
| 10–25 | `publish()` and one position per group | The log is shared, only positions differ |
| 25–40 | A worker per member | Take under the lock, run the handler outside it |
| 40–50 | Retries and dead letters | One bad message must not block a group |
| 50–60 | Lag, close, questions | Lag is the number to alert on |

| Operation | Cost | Why |
|---|---|---|
| Publish | O(1 + waiting workers) | Add to the list and wake every waiting worker |
| Finish a message | O(1 + waiting workers) on average | The position moves past each message once, then the others are woken |
| Memory | O(all messages) for the log | This version never deletes. Dead letters come on top, for each group. Say how you would delete |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/15_pub_sub/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **Which delivery guarantee is this?**
   At least once: a message counts as done only after the handler returns, so a crash in between can repeat it. Handlers must be idempotent. Marking it done first would be at most once.
2. **Why is order not guaranteed inside a group?**
   Members take messages in parallel, so message 6 can finish before message 5. For order per customer, split the topic into partitions by customer and give each partition to one member at a time.
3. **Message 5 is slow but 6 and 7 are done. What is committed?**
   Only up to 4. The position never passes unfinished work, so a restart repeats 6 and 7 but does not lose 5.
4. **The log grows for ever. What do you do?**
   Keep messages for a fixed time or size and delete old segments. A group that is further behind than that loses messages, so alert on lag early.

---

## 8. Diagrams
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
