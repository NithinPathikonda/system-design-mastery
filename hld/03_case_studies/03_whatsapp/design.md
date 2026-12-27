# System Design: Chat (WhatsApp / Slack style)

## The idea
- **Hard part**: never losing a message and keeping one order for everybody, while phones go offline all the time.
- **Picture it**: the shift book in a factory. Every note gets the next number and is written down before the writer hears "noted". A worker who comes back from holiday says "I have read up to 57" and reads everything after that.
- **Key idea**: *store first, then confirm*. One owner per conversation gives each message a rising number (`seq`). Each device remembers the last number it has and asks for the rest when it reconnects.
- **Why the simple way fails**: copying a message into every inbox turns one message in a group of 1,000 into 1,000 writes. Storing it once and keeping a "read up to" number per member needs one. And if the server says "sent" before it stores the message, a crash in between loses it for good.
- **Remember**: "Store first, then say sent. Number the messages in each conversation, and let every device ask for what comes after its last number."

---

## 1. Requirements & Scope
- **Functional**: one-to-one and group messages (*up to 1,000 members*); sent, delivered and read receipts; offline delivery; online status; media.
- **Non-functional**: delivery P99 < 500 ms when both are online; no acknowledged message is lost; messages appear in the same order for everyone in a conversation; 99.99% availability.
- **Out of scope**: voice and video calls, search.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Messages | *500M daily users × 40* | 20B/day, ~230,000/s avg, ~700,000/s peak (×3) |
| Text storage | 20B × *300 B* with metadata | ~6 TB/day before copies |
| Open connections | *100M at once* ÷ *200,000 per gateway* | ~500 gateway servers |
| Media | 20B × *5%* × *200 KB* | ~200 TB/day to object storage |

**Reading the numbers**: a wide-column store handles the message writes; connections set the number of gateway servers; media must bypass the chat servers.

---

## 3. API Contracts & Data Schema
WebSocket frames:
- client → server: `send {client_msg_id, conversation_id, ciphertexts per device}`, `ack {conversation_id, upto_seq, type: delivered|read}`
- server → client: `sent {client_msg_id, seq}`, `message {conversation_id, seq, sender_id, ciphertext}`, `receipt`
- `GET /v1/conversations/{id}/messages?after_seq=...`
- `POST /v1/media` → signed upload URL

```sql
messages(conversation_id, bucket, seq, sender_id, client_msg_id, group_ciphertext, created_at,
         PRIMARY KEY ((conversation_id, bucket), seq))
device_ciphertexts(conversation_id, bucket, seq, recipient_device_id, ciphertext,   -- one-to-one
         PRIMARY KEY ((conversation_id, bucket), seq, recipient_device_id))
send_dedup(conversation_id, sender_device_id, client_msg_id, seq,
         PRIMARY KEY ((conversation_id, sender_device_id, client_msg_id)))
members(conversation_id, user_id, delivered_seq, read_seq)
user_conversations(user_id, conversation_id, last_seq)
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    A[Sender] -->|WebSocket| G1[Gateway 1]
    G1 --> Chat[Chat service: partitioned by conversation]
    Chat --> Store[(Message store)]
    Chat --> Reg[(Session registry)]
    Chat --> G2[Gateway 2] --> B[Recipient]
    Chat -->|offline| Push[Push notification service]
    A -.->|media| Obj[(Object storage)]
```

### Key flow
```mermaid
sequenceDiagram
    actor A as Sender
    participant C as Chat service
    participant DB as Message store
    participant G2 as Gateway 2
    participant P as Push service
    actor B as Recipient
    A->>C: send (client_msg_id, conversation_id, ciphertexts)
    C->>DB: reserve client_msg_id and seq in send_dedup (if not exists)
    C->>DB: write the message at that seq
    alt store fails or does not answer
        DB--xC: error / timeout
        Note over A,C: no "sent" reply, so the client retries with the same client_msg_id
    else stored
        DB-->>C: ok
        C-->>A: sent (client_msg_id, seq)
        alt recipient is connected
            C->>G2: message (seq, ciphertext)
            G2->>B: message over WebSocket
            B-->>C: ack (upto_seq, delivered)
            C-->>A: receipt: delivered
        else recipient is offline
            C--)P: send a push notification
            Note over B: on reconnect, fetch messages after the last seq
        end
    end
```

**Say while drawing:** Never reply `sent` before the message is stored. A retry finds the `seq` already reserved for its `client_msg_id`, so it writes the same rows again, and offline users catch up by `seq`.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Routing to a connected user
Gateways only hold connections. A registry maps `user_id + device_id → gateway` with a short expiry refreshed by heartbeats. If the entry is stale, delivery fails harmlessly: the message is already stored, and the device fetches it on reconnect.

### Never lose, never duplicate
1. The client creates `client_msg_id` and keeps the message until it gets `sent`.
2. The server **stores first**, then replies `sent`.
3. A wide-column store has no cross-table transaction, so first **reserve** `client_msg_id → seq` in `send_dedup` with a conditional insert (`IF NOT EXISTS`), then write the message at that `seq`. A retry finds the reserved `seq` and writes the same rows again, which is harmless. A crash between the steps can leave a gap in `seq` until the retry, so clients must not wait forever for a missing number. Conditional inserts are slower than normal writes, so include that cost when sizing.
4. Recipients acknowledge; on reconnect they ask for everything after their last `seq`.

Delivery can repeat, and the client removes duplicates by `seq`. Claim "no loss and no visible duplicates", not "exactly-once delivery".

### Ordering
Device clocks are unreliable, so the server gives each conversation a rising `seq`. All writes for one conversation go to one owner (by partition), which assigns the number. If ownership moves, the new owner reads the highest stored number first, and the store rejects an old owner (version or fencing check).

### Groups
For small groups, store the message once and push it to each online member. Do not copy it into 1,000 inboxes: keep a per-member `delivered_seq`/`read_seq` cursor. Very large channels should let clients pull on open and send only a light notification.

### Receipts and presence
Receipts are cursors ("read up to 57"), not one row per message. Presence changes constantly and can be lost, so keep it in memory with an expiry and send it only to people who are viewing that contact.

### End-to-end encryption
With the Signal protocol, devices hold the keys and the server stores ciphertext. In a one-to-one chat each device has its own session, so the sender encrypts **a separate copy for every recipient device and each of their own other devices**. Groups use *Sender Keys* to encrypt once for all members ([WhatsApp security whitepaper](https://www.whatsapp.com/security/WhatsApp-Security-Whitepaper.pdf)). The per-device copies add to storage and fan-out. Consequences to state: the server cannot search or moderate content, each device of a user needs its own session, and history on a new device needs a transfer from another device or an encrypted backup.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Gateway dies | Clients reconnect with random delay and fetch from their last `seq` |
| Message store slow | Do not send `sent`; the client retries |
| Push provider down | Messages wait in the store; delivered on next open |
| Hot group | Separate partition, batched delivery, rate limit per sender |

---

## 6. Interview Checklist
- [ ] Stored before acknowledging
- [ ] Duplicate sends removed by client message id
- [ ] Server-assigned order per conversation
- [ ] Offline and reconnect path explained
- [ ] Media sent through object storage
- [ ] Effects of end-to-end encryption stated
