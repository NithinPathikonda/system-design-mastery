# System Design: Email Service (Gmail)

## The idea
- **Hard part**: receiving 6B emails per day without losing one that was accepted, and opening an inbox in under 300 ms.
- **Picture it**: a dry cleaner. The small ticket is in a drawer, and the coat hangs in the back. You get your receipt only after the coat is on its hanger. And it leaves the shop 10 seconds late, in case you change your mind.
- **Key idea**: *split* each email. The small part (sender, subject, labels) goes to a database, divided by `user_id`. The text and the attachments go to object storage. Answer `250` only after the content and an entry in a durable queue are saved. Each outside domain has its own queue.
- **Why the simple way fails**: put everything in one database. It would grow by 903 TB per day instead of 3 TB, about 300 times more. If you answer `250` too early, a crash loses the mail. And with one queue for 11,600 sent emails per second, one slow domain holds up all the others.
- **Remember**: "Small data in the database, big data in object storage, and never say `250` before the mail is safe."

---

## 1. Requirements & Scope
- **Functional**: send, receive, reply and forward; attachments up to *25 MB*; labels, read/unread, conversations; search in your own mail; filter spam; keep several devices in sync; undo a send for *10 s*.
- **Non-functional**: an accepted message is **never lost**; opening the inbox P99 *< 300 ms*; mail within the service arrives in *< 5 s*, and mail to others depends on their server; new mail is searchable within *30 s*; 99.99% availability for reading.
- **Out of scope**: calendar, chat, mailing-list software, end-to-end encryption.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Received | *200M users × 30/day* = 6B/day ÷ 86,400 | ~69,000/s avg, ~208,000/s peak (*3×*) |
| Sent | *200M users × 5/day* = 1B/day ÷ 86,400 | ~11,600/s avg |
| Message details | 6B × *500 B* | 3 TB/day (~1.1 PB/year) |
| Bodies | 6B × *50 KB* | 300 TB/day |
| Attachments | 6B × *10%* × *1 MB* | 600 TB/day |
| Bodies + attachments per year | 900 TB × 365 | ~329 PB/year before copies |

**Reading the numbers**: message details are small, need transactions, and are read all the time. Content (bodies and attachments) is about 300 times larger and never changes. So details go to a sharded database, and content goes to object storage. *Spam rejected at the door is not counted here.*

---

## 3. API Contracts & Data Schema
- `POST /v1/messages` (`Idempotency-Key`) `{to[], cc[], bcc[], subject, body, attachment_ids[]}` → `202 {message_id, status: QUEUED, undo_until}`
- `POST /v1/messages/{id}/cancel` → `200`, or `409` when sending has started for any recipient
- `GET /v1/messages?label=inbox&cursor=…` → `200 {messages[], next_cursor}`
- `PATCH /v1/messages/{id}` `{add_labels[], remove_labels[], read}` → `200 {change_no}`
- `GET /v1/changes?since={change_no}` → `200 {changes[], latest}`, or `410` when `since` is too old (then sync fully)
- `POST /v1/attachments` → `201 {attachment_id, upload_url}`
- Other mail servers use **SMTP**. Mail apps may use IMAP or JMAP.

```sql
-- Everything for one mailbox is on one shard (by user_id), so it changes in one transaction.
mailboxes (
    user_id        BIGINT PRIMARY KEY,
    last_change    BIGINT NOT NULL DEFAULT 0,   -- goes up by 1 with every change
    used_bytes     BIGINT NOT NULL DEFAULT 0
);

messages (
    user_id        BIGINT NOT NULL,
    message_id     UUID NOT NULL,
    delivery_key   TEXT NOT NULL,               -- a repeated delivery has the same key
    thread_id      UUID NOT NULL,
    sender         TEXT NOT NULL,
    subject        TEXT NOT NULL,
    snippet        TEXT NOT NULL,
    content_key    TEXT NOT NULL,               -- body in object storage
    attachment_keys TEXT[] NOT NULL,            -- attachments in object storage
    is_read        BOOLEAN NOT NULL DEFAULT FALSE,
    received_at    TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (user_id, message_id),
    UNIQUE (user_id, delivery_key)
);

message_labels (
    user_id        BIGINT NOT NULL,
    label          TEXT NOT NULL,               -- INBOX | SENT | SPAM | TRASH | user's own
    received_at    TIMESTAMPTZ NOT NULL,
    message_id     UUID NOT NULL,
    PRIMARY KEY (user_id, label, received_at, message_id)
);

changes (
    user_id        BIGINT NOT NULL,
    change_no      BIGINT NOT NULL,
    message_id     UUID NOT NULL,
    kind           TEXT NOT NULL,               -- ADDED | LABELS | READ | DELETED
    PRIMARY KEY (user_id, change_no)
);

outgoing (                                      -- one row per recipient
    user_id        BIGINT NOT NULL,
    message_id     UUID NOT NULL,
    recipient      TEXT NOT NULL,
    status         TEXT NOT NULL,               -- WAITING | SENDING | ACCEPTED | FAILED | CANCELLED
    attempts       INT NOT NULL DEFAULT 0,      -- goes up with every claim, also proves who owns the row
    next_try_at    TIMESTAMPTZ NOT NULL,
    lease_until    TIMESTAMPTZ,                 -- set while SENDING
    PRIMARY KEY (user_id, message_id, recipient)
);
-- Workers look only at open rows, not at years of finished ones.
CREATE INDEX outgoing_due ON outgoing (next_try_at) WHERE status = 'WAITING';
CREATE INDEX outgoing_stuck ON outgoing (lease_until) WHERE status = 'SENDING';

send_requests (
    user_id        BIGINT NOT NULL,
    idem_key       TEXT NOT NULL,
    request_hash   TEXT NOT NULL,               -- same key with other content is an error
    message_id     UUID NOT NULL,
    PRIMARY KEY (user_id, idem_key)
);
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Net[Other mail servers] -->|SMTP| In[Receiving servers]
    In -->|"1. store content"| Obj[(Object storage: bodies, attachments)]
    In -->|"2. store delivery job"| Q[Durable queue: incoming]
    Q --> F[Spam and virus checks] --> Del[Delivery workers]
    Del --> DB[(Mailbox DB: sharded by user_id)]
    App[Web and phone apps] --> API[Mail API]
    API --> DB
    API --> Obj
    DB -->|outbox relay| Ev[Kafka: mailbox changes]
    Ev --> Idx[Search indexer] --> S[(Search index: by user_id)]
    Ev --> Push[Push to devices]
    API --> S
    DB -->|rows that are due| Out[Sending workers: queue per domain]
    Out -->|our own users| Q
    Out -->|SMTP| Net
```

### Key flow
```mermaid
sequenceDiagram
    actor A as Sender's app
    participant M as Mail API
    participant DB as Mailbox DB
    participant W as Sending worker
    participant X as Other mail server
    A->>M: POST /v1/messages (Idempotency-Key)
    M->>DB: one transaction: SENT copy + outgoing rows, due in 10 s
    M-->>A: 202 QUEUED, undo_until
    Note over W,DB: undo has passed
    W->>DB: claim row: WAITING to SENDING, attempts + 1, lease_until
    W->>X: SMTP: sender, recipient, message
    alt 250 accepted
        X-->>W: 250
        W->>DB: ACCEPTED, only if this attempt still owns the row
    else 5xx refused for good
        X-->>W: 550 no such user
        W->>DB: if still owner: FAILED + failure notice, one transaction
    else 4xx or no answer
        X--xW: 451, or silence after the message was sent
        W->>DB: if still owner: WAITING, try later with the same Message-ID
        Note over W,X: it may already be delivered, but a rare copy is better than a loss
    end
```

**Say while drawing:** The user's request ends once the message is safely in our database, and sending happens later. When the other server goes silent, nobody can know if the message arrived. Email chooses to try again, so the same Message-ID helps the other side to notice a copy.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Receiving: when may we say "250 accepted"?
In SMTP, a `250` after the message means **we are now responsible for it**. So the order is strict:
1. During the connection, check that the recipient exists, the size, the sender's reputation, and the obvious spam signs. Refuse here with `5xx` if needed.
2. Write the content to object storage and the job to a **replicated** queue.
3. Only then answer `250`. If either write fails, answer `4xx`, and the other server tries again later.

If we crash after step 2 but before the `250`, the other server sends the message again. So delivery uses a `delivery_key`, a hash of the sender's address, `Message-ID` and body (not the headers, because servers add lines to them), and `UNIQUE (user_id, delivery_key)` makes the second copy do nothing. Do not trust `Message-ID` alone: the sender chooses it, and an attacker could reuse one to hide a real message.

**Never accept first and send a failure notice later** for unknown users. Spam uses forged senders, so the notices would hit innocent people.

### Sending: queues, retries and reputation
- **Undo send** is only a delay, but there is one row per recipient. A plain "cancel all waiting rows" could stop five recipients while a worker already sends to the sixth. So cancel does this in one transaction:
  1. Lock all rows of the message (`SELECT ... ORDER BY recipient FOR UPDATE`).
  2. If any row is not `WAITING`, or has `attempts > 0`, change nothing and answer `409`. A row waiting for a *retry* may already have been delivered.
  3. Otherwise set all rows to `CANCELLED`, and move the message from `SENT` to drafts.
- **One queue per destination domain.** A slow domain must not block the others, and each domain has its own limits for connections and speed.
- **Retries**: `4xx` means try later and `5xx` means stop. RFC 5321 advises at least 30 minutes between tries in general, and giving up only after 4 to 5 days. Add random delay.
- **Stuck rows**: if a worker dies, its `SENDING` row goes back to `WAITING` once `lease_until` has passed.
- **Slow workers**: a worker may only be paused, not dead, and wake up after another one has finished the row. So every result is written with `WHERE status = 'SENDING' AND attempts = :my_attempt`. Without this, a late timeout would turn `ACCEPTED` back into `WAITING`, or send a false failure notice. This protects our records. The email itself may still go out twice, which is the rare copy we accept.
- **Failure notices** use an empty return address, so two servers can never answer each other's notices forever.
- **Reputation**: other services judge our IP addresses. Limit how much each account may send, keep bulk mail on separate addresses, and stop hacked accounts quickly.
- **Bcc**: never put these names in the headers that others receive.

### Mailbox storage, labels and sync
- **Shard by `user_id`.** Reading an inbox touches one shard. A message to 500 of our users makes 500 small rows, but they can all point to one stored body. A periodic job deletes content that no mailbox uses, as counters alone can drift. **"No mailbox uses it" is not enough**: mail that we accepted with `250` but not yet delivered, and a freshly uploaded attachment, have no mailbox row either. So the job skips anything younger than *30 days*, and it stops completely if the oldest job in the queue comes near that age.
- A **label is a row**, not a folder, so one message can have several. Archiving just removes `INBOX`.
- **Sync**: each change raises `last_change` in the same transaction. A device says "I have 1041" and gets 1042 onward. Push messages only wake the device up, so losing one is harmless.
- **Offline changes** are sent as actions ("remove label X"), not as the full state, so two devices do not overwrite each other.
- **Large mailboxes**: move old content to cheaper storage, but keep the details in the main database.

### Search
People search only their own mail, so put each user's index on one shard. Then a query asks one place, not all of them. The indexer reads the change stream and updates by `(user_id, message_id)`, ignoring changes with a lower `change_no`, so repeats and late events do no harm. This works only because each update writes the **whole current state** of the message. If events said just "add label X", skipping one would lose it. After a search, check each hit in the mailbox database, since a message may have been deleted a moment ago.

Large users can overload a shard, so allow moving a user to another shard. If the index is lost, rebuild it from the mailbox data.

### Spam and forged senders
SMTP itself lets anyone write any sender address. Three DNS-based standards help:

| Standard | Question it answers | Weak point |
| :--- | :--- | :--- |
| **SPF** | May this server send for this domain? | Breaks when mail is forwarded |
| **DKIM** | Did this domain sign it, and is it unchanged? | Breaks when a mailing list edits the text |
| **DMARC** (now RFC 9989) | Does the *visible* sender match a passed SPF or DKIM check, and if not, what should we do? | Works only if the domain publishes a policy |

Passing all three proves **who** sent it, not that it is wanted: spammers can own a domain too. So the next steps are reputation, content models and user reports. Put doubtful mail in the spam folder rather than deleting it, because a lost job offer is worse than one extra spam message. Open attachments and links only in an isolated sandbox.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Mailbox shard is down | New mail waits in the durable queue. A standby copy takes over. Other users are not affected |
| Object storage is down | Answer `4xx`, so other servers keep the message and try again |
| Remote server silent after the message was sent | Try again later with the same `Message-ID`. Accept a rare duplicate |
| Spam checker is slow | Hold the mail in the queue. Do not skip the check, and do not lose the mail |
| A sending worker pauses, then wakes up | Its `attempts` value is old, so its result is ignored |
| Search index is behind | Show the inbox from the database, and tell the user that the newest mail may be missing in search |
| An account is hacked and sends spam | Sending limits stop it. Lock sending, end all sessions, and cancel waiting rows |

---

## 6. Interview Checklist
- [ ] Separates small message details from very large, unchanging content
- [ ] Says "250" only after a durable write, and removes duplicates on delivery
- [ ] `4xx` means retry, `5xx` means stop, silence means unknown so retry
- [ ] Undo cancels all recipients or none, and a slow worker cannot overwrite a newer result
- [ ] Shards mailbox, changes and search by user
- [ ] Sync by change number, with push only as a wake-up signal
- [ ] Explains SPF, DKIM and DMARC, and why they do not prove that mail is wanted
