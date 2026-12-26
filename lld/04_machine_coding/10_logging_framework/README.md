# Machine Coding: Logging Framework (Log4j-lite)
**Difficulty**: `Medium` | **Language**: `Python 3.10+`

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
- Strategy Pattern for pluggable policies
- Factory Pattern for object instantiation
- Thread-safe repository / state handling

---

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/10_logging_framework/solution.py
```
