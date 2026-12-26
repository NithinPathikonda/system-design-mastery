# Machine Coding: Logging Framework (Log4j-lite)
**Difficulty**: `Medium` | **Language**: `Python 3.15`

---

## 1. Functional Requirements (FR)
- Support log levels: DEBUG, INFO, WARN, ERROR, FATAL.
- Support log formatting (Timestamp, Thread ID, Level, Message).
- Multiple sinks: Console, File, Network.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Asynchronous queue: `logger.info()` returns immediately without blocking on I/O.
- Chain of Responsibility for log level threshold filtering.

---

## 3. Recommended Design Patterns
- Producer-consumer: callers only add to a queue, one thread does the I/O
- Chain of Responsibility: each handler checks its own level, then passes the record on
- Strategy: pluggable sinks and formatters

---

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/10_logging_framework/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **The queue is full. Block or drop?**
   This code drops and counts, because logging must not stop the application. Audit logs are different: there you block or write directly, because losing one is worse than being slow.
2. **The process crashes. Which logs are lost?**
   Everything still in the queue or in a batch. Reduce the loss by flushing errors at once and closing cleanly on shutdown. A hard kill can still lose the last records.
3. **How do you follow one request through many services?**
   Create a request ID at the edge, pass it in headers, keep it in a context variable and add it to every record. Use structured (JSON) logs so it can be searched.
4. **What must never be logged?**
   Passwords, tokens, card numbers and personal data you do not need. Remove them in one place before the sink, because every caller will not remember.
