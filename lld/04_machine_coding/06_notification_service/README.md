# Machine Coding: Multi-Channel Notification Service
**Difficulty**: `Medium` | **Language**: `Python 3.10+`

---

## 1. Functional Requirements (FR)
- Send notifications via SMS, Email, and Push.
- Support user notification preferences and opt-outs.
- Support message templates with variable interpolation.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Decorator pattern for retries with exponential backoff and rate limiting.
- Pluggable provider strategies (Twilio, SendGrid, FCM).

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
python3 lld/04_machine_coding/06_notification_service/solution.py
```
