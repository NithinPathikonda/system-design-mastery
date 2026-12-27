# System Design: Cloud File Storage & Sync (Dropbox / Google Drive)

## The idea
- **Hard part**: keeping big files equal on 20M devices, without sending whole files again and without losing work done offline.
- **Picture it**: the printed pages of a talk. If you correct page 14, you send only page 14 to the print room, not all 200. A list shows what changed. If two people changed the same page offline, both versions are kept.
- **Key idea**: cut files into chunks of *4 MB* and name each one by its SHA-256 hash. Send only the missing chunks, straight to object storage with *presigned URLs*. `current_rev` shows if somebody else was faster, and every device follows the `sync_journal`.
- **Why the simple way fails**: send the whole file each time. One changed page in a 100 MB presentation then sends 100 MB instead of 1–2 chunks (4–8 MB), 12 to 25 times more. And if all changes, 3.5 GB per second at the peak, pass through the metadata servers, they break down.
- **Remember**: "Send only changed chunks, straight to storage, and use the revision and the journal so no change is lost."

---

## 1. Requirements & Scope
- **Functional**: upload/download files up to *50 GB*; automatic multi-device sync; delta sync (upload only changed chunks); version history & restore; shared folders with role-based permissions; offline editing with conflict preservation (never silently overwrite).
- **Non-functional**: metadata API P99 < 150 ms; sync notification delivered to online devices within *3 seconds*; 99.999999999% (11 nines) object durability; strong consistency for metadata commits.
- **Out of scope**: real-time collaborative character editing (covered in Google Docs), full-text OCR search.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Sync write ops | *50M DAU × 2 file edits/day* = 100M/day ÷ 86,400 | ~1,160/s avg, ~3,500/s peak (*3×*) |
| Daily uploaded bytes | 100M edits × *1 MB avg changed delta* | 100 TB/day raw (~1.16 GB/s avg, ~3.5 GB/s peak) |
| Net storage growth | 100 TB/day × *60%* (after *40%* dedup/compression) | 60 TB/day (~21.9 PB/year) |
| Metadata DB size | *500M users × 1,000 files × 500 B/row* | 250 TB (sharded by `namespace_id`) |
| Online sync connections | *20M concurrent desktop/mobile devices* | ~200 notification servers (*100k* conns each) |

**Reading the numbers**: metadata (~250 TB) requires horizontal sharding by `namespace_id` (personal drive or shared folder), while data traffic (~3.5 GB/s peak) must flow directly between clients and Object Storage / CDN via presigned URLs—never through metadata servers.

---

## 3. API Contracts & Data Schema
- `POST /v1/uploads:plan` `{namespace_id, path, parent_rev, chunk_hashes[]}` → `{missing_hashes[], presigned_urls{}, upload_session_id}`
- `POST /v1/files:commit` `{upload_session_id, namespace_id, path, parent_rev, ordered_chunk_hashes[]}` + `Idempotency-Key` → `200 {file_id, new_rev}` or `409 {conflict_rev}`
- `GET /v1/sync/delta?namespace_id=...&cursor=<journal_seq>` → `{entries[], next_cursor}`
- Long-poll / WebSocket: `GET /v1/sync/listen?namespaces=...` → wake signal `{namespace_id, latest_seq}`

```sql
-- Sharded by namespace_id (each user's root or shared folder is one namespace)
files(namespace_id BIGINT, file_id UUID, path TEXT, current_rev BIGINT, deleted BOOL,
      updated_at TIMESTAMPTZ, PRIMARY KEY (namespace_id, file_id))
CREATE UNIQUE INDEX files_live_path ON files (namespace_id, path) WHERE NOT deleted;
file_revisions(namespace_id BIGINT, file_id UUID, rev BIGINT, chunk_hashes JSONB,
               size_bytes BIGINT, idem_key TEXT, created_by BIGINT, created_at TIMESTAMPTZ,
               PRIMARY KEY (namespace_id, file_id, rev),
               UNIQUE (namespace_id, created_by, idem_key))
namespaces(namespace_id BIGINT PK, last_seq BIGINT)
sync_journal(namespace_id BIGINT, seq BIGINT, file_id UUID, rev BIGINT,
             created_at TIMESTAMPTZ, PRIMARY KEY (namespace_id, seq))
-- Content-addressed block store index (scoped per tenant or encrypted with convergent keys)
chunks(tenant_id BIGINT, sha256 BYTEA, object_key TEXT, size_bytes INT, ref_count BIGINT,
       PRIMARY KEY (tenant_id, sha256))
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Client[Desktop / Mobile Client: Chunker + Local SQLite DB]
    Client -->|1. Plan & missing chunks| MetaAPI[Metadata & Sync API]
    Client -->|2. Direct PUT/GET 4MB blocks| Obj[(Object Storage + CDN)]
    Client <-->|Wake signal on change| Notif[Notification Servers: Long-Poll / WS]
    MetaAPI --> MetaDB[(Sharded Metadata + Sync Journal DB)]
    MetaAPI --> BlockIdx[(Chunk Index)]
    MetaDB --> Relay[Journal Relay] --> Notif
    MetaDB --> GC[Async Chunk GC] --> Obj
```

### Key flow
```mermaid
sequenceDiagram
    actor C as Client (chunker)
    participant API as Metadata & Sync API
    participant Obj as Object storage
    participant DB as Metadata + journal DB
    participant N as Notification servers
    C->>API: POST /v1/uploads:plan (parent_rev, chunk_hashes)
    API-->>C: missing_hashes + presigned_urls + upload_session_id
    C->>Obj: upload only the missing chunks
    C->>API: POST /v1/files:commit (parent_rev, Idempotency-Key)
    API->>DB: one transaction: update WHERE current_rev = parent_rev, add revision + journal entry
    alt this key was already committed
        DB-->>API: the saved revision
        API-->>C: 200 (same new_rev)
    else parent_rev is still current
        DB-->>API: committed
        API-->>C: 200 (file_id, new_rev)
        DB--)N: journal relay
        N--)C: wake signal to the other devices
        Note over C,API: they call GET /v1/sync/delta from their own cursor
    else someone else committed first
        DB-->>API: 0 rows updated
        API-->>C: 409, client saves a conflicted copy
    end
    Note over C,API: no answer to commit: retry with the same Idempotency-Key
```

**Say while drawing:** File bytes never pass through the metadata API. The check on `parent_rev` turns two offline edits into a visible conflicted copy, and the `Idempotency-Key` stops a retried commit from looking like a conflict.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Block-level chunking, delta sync, and resumable uploads
Splitting files on the client into *4 MB chunks* (or **content-defined chunking** via Rabin/FastCDC rolling hashes so inserting 10 bytes at the start of a file does not shift every subsequent chunk boundary!) enables:
- **Delta sync**: editing 1 page of a 100 MB presentation changes 1–2 chunks; `/uploads:plan` returns only the missing SHA-256 hashes, saving about 92–96% of the upload.
- **Resumable transfers**: if a laptop loses Wi-Fi after uploading 18 of 20 chunks, retry calls `/uploads:plan` and uploads only the remaining 2.
- **Data/control plane split**: `/uploads:plan` issues short-lived presigned URLs directly to Object Storage; `/files:commit` verifies all chunks exist (via `chunks` index / upload callbacks) and commits metadata atomically.

### Content-addressed deduplication & security
Storing chunks keyed by `SHA-256` eliminates duplicate storage across versions, copies, and renames. **Critical security rule**: never perform cross-tenant deduplication using plain hashes—a malicious user could probe whether another tenant owns a specific sensitive file by uploading its hash and checking if `/uploads:plan` skips uploading it (a side-channel oracle). Scope deduplication strictly to `(tenant_id, sha256)` and encrypt blocks at rest with per-tenant KMS keys.

### Optimistic concurrency & offline conflict handling
Every file carries a monotonic `current_rev`. When committing an edit, `/files:commit` executes a conditional update inside a single transaction on the `namespace_id` shard:
```sql
UPDATE files SET current_rev = :new_rev, updated_at = NOW()
WHERE namespace_id = :ns AND file_id = :fid AND current_rev = :parent_rev;
```
If 0 rows match (another device committed `rev 5` while this laptop edited `rev 4` offline), the server returns `409 Conflict` without overwriting `rev 5`. The client saves its local version as a sibling conflicted copy (`report (Alice's conflicted copy).docx`) and syncs `rev 5`, guaranteeing **zero silent data loss**.

### Real-time multi-device sync via durable `sync_journal`
Never rely on push notifications alone to deliver changes (notifications can be dropped when a device sleeps). Every metadata commit appends to `sync_journal` in the **same transaction** as `files` and `file_revisions`. `seq` comes from `UPDATE namespaces SET last_seq = last_seq + 1 ... RETURNING last_seq`. A database sequence is not safe here: numbers are handed out before commit, so `6` can become visible before `5`, and a client whose cursor passed `6` never sees `5`. The row lock makes commits in one namespace happen in `seq` order. `Notification Servers` send only a lightweight wake signal (`namespace_id has seq > X`); the client then calls `GET /v1/sync/delta?cursor=last_seq` to catch up reliably even after being offline for weeks.

### Safe chunk garbage collection
Because revisions and copies share chunks, deleting a file must never delete its object-storage blocks immediately. Soft-delete the file (`deleted = true`), retain revisions for the recovery window (e.g., *30 days*), and run a mark-and-sweep GC (or delayed tombstones checked against live `file_revisions` + in-flight upload sessions with a grace window) so a concurrently committing upload can never reference a freshly deleted chunk.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Client crashes mid-upload after uploading some chunks | Orphaned chunks have no metadata reference and are reaped after upload-session TTL (*24 h*); file remains intact at old `current_rev` |
| Notification server crashes (drops 100k connections) | Clients reconnect with jittered backoff and pull missed changes via `GET /v1/sync/delta?cursor=last_seq` (zero missed updates) |
| Two devices edit the same file offline | Conditional `UPDATE ... WHERE current_rev = :parent_rev` rejects the second with `409`; client uploads a conflicted copy |
| Commit request times out after DB commit | Client retries `/files:commit` with same `Idempotency-Key`; `UNIQUE (namespace_id, created_by, idem_key)` returns the committed `new_rev` without creating a false `409` conflict |
| Shared folder becomes hot (10k members) | Namespace shard serves `/sync/delta` from read replicas + Redis cursor cache; fan out wake signals via pub-sub |

---

## 6. Interview Checklist
- [ ] Sync QPS, daily delta bytes, dedup growth, and sharded metadata arithmetic shown
- [ ] Content-defined / 4 MB chunking + presigned URLs keep bytes off metadata servers
- [ ] Deduplication scoped per tenant to prevent cross-tenant hash-oracle leaks
- [ ] Conditional `current_rev` check + conflicted-copy strategy prevents silent overwrites
- [ ] Transactional `sync_journal` + lightweight wake signals handle offline catch-up reliably
- [ ] Deferred mark-and-sweep chunk GC prevents deleting chunks referenced by live uploads
