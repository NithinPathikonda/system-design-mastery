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

---

## 6. Diagrams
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
