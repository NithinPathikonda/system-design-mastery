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
