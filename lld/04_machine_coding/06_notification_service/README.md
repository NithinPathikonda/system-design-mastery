# Machine Coding: Multi-Channel Notification Service
**Difficulty**: `Medium` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: Outside services fail in different ways, and a second try must not send the same message twice.
- **Picture it**: An assistant with a checklist who has to phone, email and text a customer. They write "calling now" *before* they pick up the phone. If a colleague gets the same task, the note stops them. If the line goes dead in a strange way, they write "not sure" and do not call again.
- **Key idea**: Every channel sits behind the same interface, and retry and rate limit are wrapped around it. An *idempotency key* is claimed before sending, for each channel. Short problems are tried again with longer and longer waits.
- **Why the simple way fails**: Repeat the whole request when something fails. The email went out, the text message did not, and the repeat sends the email a second time.
- **Remember**: "One result per channel, and the key is claimed before sending, so a retry never repeats what already worked."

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

## 4. Edge Cases to Cover
- A user opted out of one channel: the other channels still send.
- One provider fails with an unexpected error: the other channels are not affected.
- Two calls with the same key together: the second hears "in progress", not "sent".
- The same key with a different text is a conflict, and nothing is sent.
- A bad address is not tried again. A timeout is, with a longer wait each time.
- A missing template value fails before the first message leaves.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Channel`, `Status`, `User`, `Provider` | Ask: is at least once acceptable, and which messages are urgent? |
| 10–25 | `notify()` with templates and opt-outs | Build the text first, then send |
| 25–40 | `RetryingProvider`, `RateLimitedProvider` | Both look like a provider, so they can be stacked |
| 40–50 | Idempotency keys | Claim the key before the call, not after it |
| 50–60 | Tests with a fake provider, questions | Then describe queues for large volumes |

| Operation | Cost | Why |
|---|---|---|
| Notify | O(channels) | Plus the network time and the waits between tries |
| Memory for keys | O(keys) | Needs an expiry in production |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/06_notification_service/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **Does the idempotency key guarantee that a message is sent only once?**
   It stops two calls with the same key from both sending, and it refuses the key for a different message. It cannot cover a provider that sent the message and then timed out, because the retry sends again. Pass the key to the provider if it supports one.
2. **In which order should you wrap retry and rate limit?**
   `Retrying(RateLimited(provider))` makes every attempt use quota, which protects the provider. The other way round, retries are not counted. In this code a rate-limit error is not transient, so it is returned at once and not retried.
3. **How would you send 10 million marketing messages without delaying OTPs?**
   Put sends on queues and give OTPs their own queue and workers. One shared queue would make an OTP wait behind the campaign.
4. **The process restarts. What is lost?**
   The claimed keys and anything being sent, because they are in memory. In production, store a delivery row with a unique key first, send from a worker, and update its status.

---

## 8. Diagrams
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
