# Machine Coding: Multi-Channel Notification Service
**Difficulty**: `Medium` | **Language**: `Python 3.15`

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
- Strategy: one `Provider` per channel
- Decorator: `RetryingProvider` and `RateLimitedProvider` wrap any provider
- Idempotency key per user and channel

---

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/06_notification_service/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **Does the idempotency key guarantee that a message is sent only once?**
   It stops two calls with the same key from both sending, and it refuses the key for a different message. It cannot cover a provider that sent the message and then timed out, because the retry sends again. Pass the key to the provider if it supports one.
2. **In which order should you wrap retry and rate limit?**
   `Retrying(RateLimited(provider))` makes every attempt use quota, which protects the provider. The other way round, retries are not counted. In this code a rate-limit error is not transient, so it is returned at once and not retried.
3. **How would you send 10 million marketing messages without delaying OTPs?**
   Put sends on queues and give OTPs their own queue and workers. One shared queue would make an OTP wait behind the campaign.
4. **The process restarts. What is lost?**
   The claimed keys and anything being sent, because they are in memory. In production, store a delivery row with a unique key first, send from a worker, and update its status.

---

## 6. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class NotificationService {
        +add_user(user)
        +set_opt_out(user_id, channel, opted_out)
        +notify(user_id, template, variables, channels, idempotency_key) List
    }
    class TemplateStore {
        +register(name, text)
        +render(name, variables) str
    }
    class Provider {
        <<interface>>
        +send(message)
    }
    class RetryingProvider {
        -int _max_attempts
        +send(message)
    }
    class RateLimitedProvider {
        -int _capacity
        +send(message)
    }
    class OutboundMessage {
        +str address
        +str body
    }
    class DeliveryResult {
        +Channel channel
        +Status status
        +str detail
    }
    NotificationService --> TemplateStore
    NotificationService "1" o-- "many" Provider : one per channel
    Provider <|.. RetryingProvider
    Provider <|.. RateLimitedProvider
    RetryingProvider --> Provider : wraps
    RateLimitedProvider --> Provider : wraps
    NotificationService ..> DeliveryResult : returns
    Provider ..> OutboundMessage
```

### One channel, with an idempotency key
```mermaid
sequenceDiagram
    participant C as Client
    participant N as NotificationService
    participant P as Provider
    C->>N: notify(user, template, key)
    Note over N: lock, look up the key
    alt key already used, same message
        N-->>C: DUPLICATE, IN_PROGRESS or the saved FAILED (outcome unknown)
    else key already used, different message
        N-->>C: KEY_CONFLICT
    else new key
        Note over N: save the key as IN_PROGRESS, unlock
        N->>P: send(message)
        alt sent
            P-->>N: ok
            N-->>C: SENT, a repeat gets DUPLICATE
        else known failure
            P--xN: NotificationError
            N-->>C: FAILED, the key is free again
        else unexpected error
            P--xN: any other error
            N-->>C: FAILED, outcome unknown, saved for repeats
        end
    end
```

**Say while drawing:** The key is claimed before sending, so two parallel calls cannot both send. Retry and rate limit wrap the provider, so the service does not know about them.
