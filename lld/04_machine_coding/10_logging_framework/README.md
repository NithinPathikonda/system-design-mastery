# Machine Coding: Logging Framework (Log4j-lite)
**Difficulty**: `Medium` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: Write down everything that happens without slowing down the program.
- **Picture it**: A surgeon who says notes out loud while an assistant writes them into the file. The surgeon never stops to write. If the assistant cannot keep up, some notes are skipped, and the assistant counts how many.
- **Key idea**: The program only puts a record on a *bounded queue*. One writer thread takes records from it and does the slow work. Each handler in a chain decides by level whether it writes the record, and passes it on.
- **Why the simple way fails**: Write to the disk inside the log call. With *10 ms* per write, a request that logs 20 lines becomes 200 ms slower. If the disk hangs, the whole program hangs with it.
- **Remember**: "Logging must never block the program, so the queue has a limit, and dropped records are counted."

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

## 4. Edge Cases to Cover
- The queue is full: the call returns at once and the lost record is counted.
- One output fails: it is counted, and the other outputs still get the record.
- A user puts a line break in their name: it is escaped, so nobody can forge a log line.
- `close()` writes everything that is still queued.
- Records from one thread keep their order.
- A context key such as `level` or `ts` never replaces the real field.
- The same handler used twice, or a queue size of 0 (Python reads it as "no limit"), is refused.
- `flush()` waits only for what was logged before it, and gives up after its timeout, even if the queue is full.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Level`, `LogRecord`, `Sink` | Ask: may we lose a record, or must the caller wait? |
| 10–25 | `Handler` chain with a level each | It passes the record on, whether it writes or not |
| 25–40 | A bounded queue and one writer thread | The caller never waits for a disk |
| 40–50 | `flush()` and `close()` | A marker goes through the same queue |
| 50–60 | Text and JSON formats, tests | Test with a slow and with a broken output |

| Operation | Cost | Why |
|---|---|---|
| A log call | O(1) | It adds to a queue and returns |
| Writing | O(handlers) | On the writer thread. Memory is bounded by the queue size |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/10_logging_framework/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **The queue is full. Block or drop?**
   This code drops and counts, because logging must not stop the application. Audit logs are different: there you block or write directly, because losing one is worse than being slow.
2. **The process crashes. Which logs are lost?**
   Everything still in the queue or in a batch. Reduce the loss by flushing errors at once and closing cleanly on shutdown. A hard kill can still lose the last records.
3. **How do you follow one request through many services?**
   Create a request ID at the edge, pass it in headers, keep it in a context variable and add it to every record. Use structured (JSON) logs so it can be searched.
4. **What must never be logged?**
   Passwords, tokens, card numbers and personal data you do not need. Remove them in one place before the sink, because every caller will not remember.

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class Logger {
        +info(message)
        +error(message)
        +log(level, message)
    }
    class LogManager {
        +int dropped
        +get_logger(name) Logger
        +submit(level, name, message, context)
        +flush(timeout_s) bool
        +close()
    }
    class Handler {
        +int failures
        +set_next(handler) Handler
        +handle(record)
    }
    class Formatter {
        <<interface>>
        +format(record) str
    }
    class TextFormatter {
        +format(record) str
    }
    class JsonFormatter {
        +format(record) str
    }
    class Sink {
        <<interface>>
        +write(line)
        +flush()
        +close()
    }
    class ConsoleSink {
        +write(line)
    }
    class FileSink {
        +close()
    }
    class NetworkSink {
        -int _batch_size
        +write(line)
    }
    class LogRecord {
        +Level level
        +str message
        +Mapping context
    }
    Logger --> LogManager
    LogManager --> Handler : first in chain
    Handler --> Handler : next
    Handler --> Sink
    Handler --> Formatter
    Formatter <|.. TextFormatter
    Formatter <|.. JsonFormatter
    Sink <|.. ConsoleSink
    ConsoleSink <|-- FileSink
    Sink <|.. NetworkSink
    LogManager ..> LogRecord : queues
```

### From a log call to the sinks
```mermaid
sequenceDiagram
    participant A as App thread
    participant M as LogManager
    participant Q as Bounded queue
    participant W as Writer thread
    participant H as Handler chain
    A->>M: submit(level, name, message)
    alt queue has room
        M->>Q: add the record
    else full or closed
        Note over M: count it as dropped
    end
    M-->>A: returns at once
    W->>Q: take the next record
    W->>H: handle(record)
    Note over H: each handler checks its level, writes, passes it on
```

**Say while drawing:** The application never waits for a disk or a network. The price is that logs can be dropped, and the count shows it.
