# System Design: Multi-Channel Notification System

## The idea
- **Hard part**: getting a login code out in 5 seconds while a campaign of millions is running, and not sending anything twice.
- **Picture it**: a road with its own lane for ambulances. A long line of lorries with advertising may fill the other lanes, but it can never stand in front of an ambulance.
- **Key idea**: separate *queues and workers* for each priority and channel. An *outbox* and unique keys stop duplicates, and a send that timed out is marked *`UNKNOWN`* instead of being repeated blindly.
- **Why the simple way fails**: one queue for everything. A campaign of *5 million messages* at *5,000 per second* takes 1,000 seconds, about 17 minutes. A login code that arrives behind it waits just as long, and by then the user has given up.
- **Remember**: "Give urgent messages their own lane, and treat a timeout from the provider as unknown, not as failed."

---

## 1. Requirements & Scope
- **Functional**: send notifications across Push (APNs/FCM), Email, SMS, and In-App channels using versioned templates; respect per-user channel opt-outs, quiet hours, and frequency caps; track delivery receipts and click/open callbacks; support priority tiers (`CRITICAL` for OTP/security, `TRANSACTIONAL`, `MARKETING`).
- **Non-functional**: `CRITICAL` P99 < 5 seconds end-to-end; `MARKETING` may absorb minute-scale queueing; 99.95% ingestion availability; at-least-once delivery with strict deduplication on `idempotency_key` to prevent spam storms.
- **Out of scope**: ad targeting, real-time bidirectional chat, custom email marketing visual editors.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Daily volume | *50M push + 20M email + 5M SMS* | 75M notifications/day |
| Throughput | 75M ÷ 86,400 | ~870/s avg, ~17,400/s burst (*20×* flash campaign) |
| Delivery log storage | 75M/day × *1 KB/record* | 75 GB/day (~27.4 TB/year) |
| Preference cache | *100M users × 200 B* | 20 GB RAM |
| 24-hour dedup store | 75M keys × *64 B* | 4.8 GB RAM |

**Reading the numbers**: average QPS is modest (~870/s), so the real architectural challenge is **traffic isolation during 20× marketing bursts**, **third-party provider rate limits/outages**, and **preventing duplicate SMS/email sends** across retries.

---

## 3. API Contracts & Data Schema
- `POST /v1/notifications` `{user_id, channels[], template_id, params, priority, schedule_at?}` + `Idempotency-Key` → `202 {notification_id}`
- `GET /v1/notifications/{id}` → `{status_by_channel}`
- `PUT /v1/users/{id}/preferences` `{channel_opt_ins, quiet_hours, timezone}`
- `POST /v1/webhooks/{provider}` (delivery/bounce callbacks, signed with HMAC)

```sql
notifications(notification_id UUID PK, tenant_id TEXT, user_id BIGINT, idem_key TEXT,
              priority SMALLINT, template_id TEXT, payload JSONB, created_at TIMESTAMPTZ,
              UNIQUE (tenant_id, idem_key))
deliveries(delivery_id UUID PK, notification_id UUID, channel TEXT, status TEXT,
           provider TEXT, provider_msg_id TEXT, attempts INT, claimed_at TIMESTAMPTZ,
           updated_at TIMESTAMPTZ, UNIQUE (notification_id, channel))
-- Lets the sweeper find stuck sends without scanning every delivery:
CREATE INDEX idx_deliveries_sending ON deliveries (claimed_at) WHERE status = 'SENDING';
user_preferences(user_id BIGINT PK, opt_ins JSONB, quiet_start TIME, quiet_end TIME, tz TEXT)
device_tokens(user_id BIGINT, device_id TEXT, platform TEXT, token TEXT, active BOOL,
              PRIMARY KEY (user_id, device_id))
outbox(event_id BIGINT PK, topic TEXT, payload JSONB, published_at TIMESTAMPTZ)
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Prod[Upstream Services] --> API[Notification API: auth, dedup, outbox]
    API --> DB[(Notifications + Outbox DB)]
    DB --> Relay[Outbox Relay]
    Relay --> QCrit[Kafka: critical.push/sms/email]
    Relay --> QTxn[Kafka: transactional.push/sms/email]
    Relay --> QMkt[Kafka: marketing.push/sms/email]
    QCrit --> WPush[Push Workers]
    QCrit --> WSMS[SMS Workers]
    QTxn --> WEmail[Email Workers]
    QMkt --> WEmail
    WPush --> Prefs[(Prefs & Rate Limit Cache)]
    WSMS --> Prefs
    WEmail --> Prefs
    WPush --> APNS[FCM / APNs]
    WSMS --> SMSP[Primary / Fallback SMS Providers]
    WEmail --> MailP[Primary / Fallback Email Providers]
    SMSP -.->|delivery webhook| WH[Webhook Receiver] --> DB
    WSMS -->|exhausted| DLQ[Dead Letter Queue]
```

### Key flow
```mermaid
sequenceDiagram
    actor Prod as Upstream service
    participant API as Notification API
    participant DB as Notifications + Outbox DB
    participant K as Outbox relay + Kafka
    participant W as Channel worker
    participant Ven as SMS / email / push provider
    Prod->>API: POST /v1/notifications (Idempotency-Key)
    API->>DB: one transaction: notification + deliveries QUEUED + outbox
    API-->>Prod: 202 notification_id (a repeat gets the same id)
    DB--)K: relay to the topic for this priority and channel
    K->>W: deliver the event
    Note over W: check opt-out, quiet hours, frequency cap
    W->>DB: QUEUED to SENDING (0 rows = someone else has it)
    W->>Ven: send (delivery_id as the dedup key)
    alt accepted
        Ven-->>W: ok
        W->>DB: mark sent (a webhook reports delivery later)
    else permanent error (bad template)
        Ven-->>W: 4xx
        W->>DB: mark failed, message goes to the DLQ
    else no answer
        Ven--xW: timeout
        W->>DB: UNKNOWN
        Note over DB,Ven: a webhook or status query settles it
        Note over DB,Ven: policy may allow one fallback send for a critical OTP
    end
    Note over DB,W: worker died: a sweeper moves old SENDING rows to UNKNOWN
```

**Say while drawing:** Separate lanes keep a marketing burst away from OTPs. Marking `SENDING` before the call means a redelivered message does not send again, and a timeout becomes `UNKNOWN`, not failed.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Priority & channel isolation (preventing head-of-line blocking)
Never put OTP SMS and a 5-million-user promo blast in the same queue. Partition Kafka topics by `(priority, channel)` with dedicated worker pools per tier (`critical` workers never consume `marketing`). Apply per-tenant token-bucket rate limits at the ingestion API and per-provider rate limiters inside channel workers so a single marketing campaign cannot starve critical alerts or trigger provider throttling.

### Idempotent ingestion and safe provider retries
- **Ingestion**: `Notification API` writes `notifications`, per-channel `deliveries` rows (`status = 'QUEUED'`), and `outbox` in one ACID transaction with `UNIQUE (tenant_id, idem_key)`. Retries return `202 {notification_id}` without creating a second job, and the transactional outbox eliminates DB-vs-Kafka dual writes.
- **Provider send**: before calling an external vendor, the worker atomically transitions `deliveries` from `QUEUED` to `SENDING` (`WHERE delivery_id = :id AND status IN ('QUEUED', 'RETRYABLE')`) and passes `delivery_id` as the vendor's idempotency/dedup key where supported. If the vendor HTTP call **times out** (ambiguous outcome), mark `status = 'UNKNOWN'`: for `CRITICAL` OTPs, policy may allow one fallback send on a secondary provider; for `MARKETING`/non-idempotent SMS, hold for webhook/status reconciliation rather than spamming users.
- **Stuck sends**: a worker can die after claiming a row. Store `claimed_at`; a sweeper moves rows left in `SENDING` too long to `UNKNOWN` and applies the same rule, otherwise they are never retried or reported.

### User preferences, quiet hours, and frequency caps
Before sending, workers check `user_preferences` (cached in Redis with write-through invalidation):
- **Opt-out**: drop `MARKETING` immediately and mark `SUPPRESSED_OPT_OUT`; `CRITICAL` security/OTP alerts bypass marketing opt-outs.
- **Quiet hours**: compute the user's local time using their stored IANA timezone (`tz`). For non-critical notifications arriving during quiet hours, delay delivery by scheduling into a delayed-delivery store / timer queue set for `quiet_end`.
- **Frequency cap**: enforce sliding counters in Redis (e.g., max *3* marketing pushes per user per 24h) before invoking the vendor.

### Multi-provider failover and token hygiene
Wrap each vendor adapter in a **circuit breaker** tracking error rate, timeout rate, and delivery-receipt latency. When primary SMS provider A trips open, workers automatically shift traffic to secondary provider B (maintaining a small continuous canary percentage on B so credentials and templates stay verified). For push notifications, listen to APNs/FCM invalid-token responses and mark `device_tokens.active = false` so dead devices do not waste worker throughput.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Primary SMS/Email vendor outage | Circuit breaker opens; workers route to warm secondary vendor; non-critical traffic throttles if secondary nears quota |
| Marketing burst of 10M notifications | Isolated in `marketing` topics and worker pools; `critical` OTP lane stays < 5 s P99 |
| Worker crashes after provider call before DB update | The row stays `SENDING`, so a re-delivered message does not send again; the sweeper marks it `UNKNOWN` and the webhook or vendor status query settles it |
| Poison message (missing template parameter) | Permanent 4xx validation error skips retries and routes straight to DLQ with alert |
| Preference cache (Redis) unavailable | Fall back to read replica of `user_preferences` for `TRANSACTIONAL`/`MARKETING`; `CRITICAL` OTP bypasses marketing prefs and still sends |

---

## 6. Interview Checklist
- [ ] Daily volume, 20× burst QPS, and storage/cache arithmetic shown
- [ ] Separate queues and worker pools by `(priority, channel)` prevent OTP starvation
- [ ] Transactional outbox + `UNIQUE (tenant_id, idem_key)` + `UNIQUE (notification_id, channel)` prevent duplicates
- [ ] Ambiguous provider timeout handling vs. safe retry policy discussed
- [ ] User opt-outs, IANA-timezone quiet hours, and frequency caps enforced
- [ ] Circuit-breaker failover across warm multi-vendor adapters + dead push token cleanup
