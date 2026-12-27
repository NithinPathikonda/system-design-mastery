# System Design: Payment Gateway (Stripe / Razorpay style)

## 1. Requirements & Scope
- **Functional**: merchants create payments; we call banks or card networks; refunds; webhooks; a ledger and daily settlement.
- **Non-functional**: never charge twice; never lose a recorded payment; every money movement can be audited; 99.99% availability; correctness is preferred over speed.
- **Out of scope**: fraud scoring ([see fraud detection](../../../ai_ml/hld/05_fraud_detection/design.md)), currency conversion.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Payments | *50M/day* ÷ 86,400 | ~580/s average |
| Peak | *sale events* | *10,000/s* |
| Ledger rows | 50M × *4 entries* × *200 B* | ~40 GB/day, ~15 TB/year |
| Requests in flight at peak | 10,000/s × *1 s provider call* | ~10,000 |

**Reading the numbers**: peak needs sharding (by merchant). Time is spent waiting for providers, so calls must be asynchronous and bounded.

---

## 3. API Contracts & Data Schema
- `POST /v1/payments` `{amount_minor, currency, payment_method_token}` + `Idempotency-Key`
- `GET /v1/payments/{id}`; `POST /v1/payments/{id}/refunds`
- Outgoing webhooks: `payment.succeeded`, `payment.failed`, signed

```sql
idempotency(merchant_id, idem_key, request_hash, payment_id, response, PRIMARY KEY (merchant_id, idem_key))
payments(payment_id PK, merchant_id, amount_minor BIGINT, currency, status, version, provider_ref)
ledger_txns(txn_id PK, source_id, event_type, UNIQUE (source_id, event_type))   -- post each event once
ledger_entries(txn_id, leg_no, account_id, amount_minor BIGINT, currency, created_at,
               PRIMARY KEY (txn_id, leg_no))                                      -- append only
outbox(event_id PK, payload, published_at)
```
Money is an integer in the smallest unit, with its currency. Never a float.

---

## 4. High-Level System Architecture
```mermaid
graph TD
    M[Merchant] --> API[Payment API]
    API --> DB[(Payments, ledger, idempotency, outbox)]
    API --> Vault[Card vault: tokens]
    API --> O[Payment orchestrator]
    O --> P[Provider adapters] --> Bank[Banks and card networks]
    Bank -.->|callback| O
    O --> DB
    DB --> Relay[Outbox relay] --> WH[Webhook sender] --> M
    Recon[Reconciliation job] --> DB
    Recon --> Bank
```

### Key flow
```mermaid
sequenceDiagram
    actor M as Merchant
    participant API as Payment API
    participant DB as Payments + Ledger + Outbox DB
    participant O as Orchestrator
    participant Bank as Provider / Bank
    M->>API: POST /payments (Idempotency-Key, token, amount)
    API->>DB: insert payment (CREATED) + idempotency key
    alt duplicate key with same body
        DB-->>API: return stored payment result
        API-->>M: existing payment response
    else new payment
        API->>O: process payment
        O->>DB: mark SENDING (before network call)
        O->>Bank: authorize/charge (provider idempotency key)
        alt approved
            Bank-->>O: approved
            O->>DB: commit SUCCEEDED + double-entry ledger + outbox webhook
            O-->>M: 200 SUCCEEDED (plus async webhook)
        else declined
            Bank-->>O: declined
            O->>DB: mark FAILED + outbox webhook
            O-->>M: declined
        else timeout / no answer
            Bank--xO: timeout
            O->>DB: mark UNKNOWN (never route to a second provider)
            O-->>M: 202 PENDING
            Note over O,Bank: status query / callback / reconciliation settles outcome
        end
    end
```

**Say while drawing:** Record the payment and idempotency key before calling the bank; on a timeout the payment moves to `UNKNOWN` and is reconciled rather than retried on a second provider.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Idempotency
Insert `(merchant_id, key)` under a unique constraint in the same transaction that creates the payment. A duplicate insert fails, so the second request reads the first one's state: still processing → `409`; finished → the saved response; same key with different body → reject. Put the guarantee in the database. A cache lock alone can expire or be lost.

### The unknown outcome
The provider call times out: did the charge happen? **Unknown.** Mark the payment `PENDING`, then ask the provider for its status using our reference, or wait for its callback. Retry only with an idempotency key the provider supports. Never start a fresh charge, and never tell the merchant it failed on a guess.

`CREATED → PROCESSING → SUCCEEDED | FAILED`, with `PENDING` while unknown. Every transition checks the current `version`, so a late callback cannot overwrite a final state. Refunds are separate records.

### Double-entry ledger
Every transaction writes entries that sum to zero per currency. A card payment of ₹100 with a ₹2 fee: card receivable +10000, merchant payable −9800, fee income −200 (paise). Entries are never changed; a mistake is corrected with new entries.

Keep the ledger in the **same database** as payments and write the status change and the entries in **one transaction**. With two stores, a crash in between leaves a successful payment with no entries. `UNIQUE (source_id, event_type)` (the payment or refund id) stops a repeated callback from posting twice. If the ledger must be a separate service, feed it through the outbox and keep the same unique key there. Balances are derived, with stored snapshots for speed.

### Coordinating steps
Banks do not join our transactions, so there is no 2PC with them. Use a saga: authorise → capture → record → notify, with a compensating action (void or refund) where one exists. Publish events through the outbox.

### Reconciliation
Compare our records with each provider's report every day. Differences (charged but recorded as failed, or the reverse) go to a queue and are fixed with new ledger entries. This is the safety net when everything else fails.

### Security
Card numbers go from the browser to a certified vault and come back as a token, keeping most systems outside PCI scope. Encrypt in transit and at rest, limit who can issue refunds, and keep an audit log. Sign webhooks with a timestamp; merchants must ignore repeats.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Provider down | Circuit breaker; route to another provider only for payments not yet sent |
| Crash after provider success | Status query and reconciliation recover it |
| Webhook endpoint down | Retry with growing delays, then let the merchant query |
| Database primary lost | Synchronous replica takes over; block the old primary |
| Retry storm from a merchant | Rate limit; idempotency makes repeats cheap |

---

## 6. Interview Checklist
- [ ] Idempotency enforced by a unique constraint
- [ ] Timeout treated as unknown, not failed
- [ ] Double-entry, append-only ledger with integer amounts
- [ ] Reconciliation with providers
- [ ] Card data kept out of our systems
