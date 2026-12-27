# Database Internals: Storage, Indexes and Isolation

## In one minute
Three ideas explain most database behaviour:
1. **Storage engine**: B-trees suit reads and general use; LSM-trees suit very high write rates.
2. **Indexes**: faster reads, paid for on every write.
3. **Isolation level**: how much parallel transactions may affect each other.

**Picture it**: an office archive. A *B-tree* clerk puts every paper into its exact place at once. An *LSM* clerk drops papers into a tray, files them in sorted bundles, and merges the bundles later: quick to add, but to find a paper you may have to look in several bundles. An index is a card box that must also be updated for each new paper. Isolation is the rule for two clerks who work on the same file.

**Where the picture stops**: A paper in a tray could be lost in a fire. An LSM database also writes each change to a log on disk, so a crash does not lose what is still in memory.

## How it works
**Both engines first append the change to a write-ahead log**, so a crash does not lose committed data.

| | B-tree (PostgreSQL, MySQL InnoDB) | LSM-tree (RocksDB, Cassandra) |
|---|---|---|
| Write | Update a page in place | Add to memory, flush sorted files later |
| Read | Follow one path down the tree | Check memory and several files; Bloom filters skip most |
| Background work | Page splits, vacuum in PostgreSQL | Compaction merges files |
| Fits | Mixed work, range queries, transactions | Heavy writes, time-ordered data |

**Indexes**
- InnoDB stores rows **inside** the primary key index. Secondary indexes hold the primary key, so a lookup may read two trees. PostgreSQL keeps rows in a separate heap and all its indexes point there.
- An index on `(user_id, status, created_at)` helps filters on `user_id`, or `user_id` + `status`. A filter on `status` alone usually cannot use it well. Some versions can still use it through a "skip scan" ([PostgreSQL added one in version 18](https://www.postgresql.org/docs/release/18/)), so check the query plan.
- Order columns: equality filters first, then the range or sort column.
- A **covering index** contains every column the query needs, so the table itself need not be read.

**Isolation: the SQL standard's minimum promises**
| Level | Dirty read | Non-repeatable read | Phantom | 
|---|---|---|---|
| Read uncommitted | Possible | Possible | Possible |
| Read committed | No | Possible | Possible |
| Repeatable read | No | No | Possible |
| Serializable | No | No | No |

**Real databases differ from the table**
- **PostgreSQL** defaults to Read committed. Its Repeatable read is snapshot isolation: no phantoms, but **write skew** is still possible. If another transaction already changed the row you update, yours fails and must be retried.
- **MySQL InnoDB** defaults to Repeatable read. Plain reads use a snapshot; `SELECT ... FOR UPDATE` reads the latest data and locks ranges. It does not detect lost updates for you.

**Lost update**: two transactions read 10, both write 9.
**Write skew**: two doctors each see "2 on call" and both leave. Each changed a different row, so nothing clashed.

## Use cases
| Case | Choice | Why |
|---|---|---|
| Orders and payments | B-tree SQL database | Transactions and flexible queries |
| Sensor readings, event logs | LSM-based store | Constant writes, reads by key and time |
| Reduce stock | `UPDATE ... SET stock = stock - 1 WHERE id = ? AND stock > 0` | Atomic, with no read-then-write gap |
| On-call rule | Serializable, or lock the rows you read | Prevents write skew |
| Editing a document form | Version column check | Conflicts are rare and users think for minutes |

## When not to use it
- **An index on every column**: each slows writes and uses memory. Remove unused ones.
- **An index on a column with few values**, such as a boolean, unless a partial index targets the rare value.
- **Serializable everywhere** without retry code: transactions will be aborted and must be repeated.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Pessimistic lock (`FOR UPDATE`) | No wasted work under high contention | Waiting and possible deadlocks |
| Optimistic lock (version number) | No waiting | Retries when conflicts are common |
| Random UUID primary key | Created anywhere | Inserts scatter across an InnoDB tree; time-ordered ids are kinder |

## What goes wrong
- **Slow query after growth**: read the plan with `EXPLAIN`; look for full scans and wrong row estimates.
- **Deadlock**: two transactions lock rows in opposite order. Fix: lock in one fixed order, and retry the one that was aborted.
- **Long transactions** block cleanup of old row versions. Fix: never call another service inside a transaction.
- **Connections run out**. Fix: use a pool, and keep it small; more connections are not more speed.
- **N+1 queries**: one query per list item. Fix: join, or fetch all ids together.

## Interview questions
1. **B-tree or LSM for a chat app?** Heavy writes, read by conversation in time order: LSM is a good fit. A B-tree also works at moderate scale.
2. **How do you stop two people buying the last seat?** A conditional update that checks availability, a unique constraint on (show, seat), or a row lock. Then check how many rows changed.
3. **Why did adding an index make the system slower?** Every insert and update now maintains it, and it competes for memory.
4. **What index suits "latest 20 paid orders of a user"?** `(user_id, status, created_at)`: two equality filters, then the sort.
5. **Does Repeatable read prevent write skew?** Not in PostgreSQL. Use Serializable or lock the rows the decision depends on.
6. **Optimistic or pessimistic locking?** Optimistic when conflicts are rare; pessimistic when many people want the same row.
