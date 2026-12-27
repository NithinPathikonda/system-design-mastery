# MVCC and SQL Practice

## In one minute
**MVCC** (multi-version concurrency control) means that an update keeps the old version of a row for a while. So a long report can read a steady picture of the data while others keep writing: **readers do not block writers, and writers do not block readers**. Two writers of the same row still wait for each other. The second half of this page is practice for the SQL questions that interviews repeat.

## How it works
Each transaction reads from a **snapshot**: the versions that were committed when the snapshot was taken.

```mermaid
sequenceDiagram
    participant R as Report
    participant DB as Database
    participant W as Writer
    R->>DB: BEGIN, read balance
    DB-->>R: 100 (version 1)
    W->>DB: UPDATE balance to 70, COMMIT
    Note over DB: version 1 and version 2 both exist
    R->>DB: read balance again
    alt Repeatable read
        DB-->>R: 100, same snapshot as before
    else Read committed
        DB-->>R: 70, new snapshot for each statement
    end
    R->>DB: COMMIT
    Note over DB: nobody needs version 1 now, clean it up
```

| | PostgreSQL | MySQL InnoDB |
|---|---|---|
| Where is the old version? | In the table, beside the new one | Rebuilt from the undo log. The table holds the newest |
| Clean-up | `VACUUM` (automatic) | Purge threads |
| Cost of a long transaction | Dead rows pile up in tables and indexes | The undo log grows, and old reads get slower |
| Snapshot in Repeatable read | Taken at the first query, used until the end | Taken at the first plain `SELECT`, and used only by plain `SELECT`s |
| An update in Repeatable read meets a row changed since the snapshot | Fails, and you retry the transaction | Works on the newest committed row, even if your `SELECT` did not show it |

Sources: [PostgreSQL](https://www.postgresql.org/docs/current/transaction-iso.html), [MySQL 8.4](https://dev.mysql.com/doc/refman/8.4/en/innodb-consistent-read.html).

**What MVCC does not do**: it does not stop two people from deciding on old data. Read 10, both write 9, and one sale is lost. You still need a conditional update, a row lock or a version check. See [database internals](../06_database_internals/README.md).

### Seven queries to know
All of them run in [practice.py](./practice.py) with real data:

```bash
python3 hld/01_fundamentals/26_mvcc_and_sql_practice/practice.py
```

Tables: `customers(id, name)`, `orders(id, customer_id, status, cents, day)`, `items(order_id, sku, quantity)`. Try each before you read the answer.

**1. Total paid per customer, including customers with no orders**
```sql
SELECT c.name, COALESCE(SUM(o.cents), 0) AS total
FROM customers c
LEFT JOIN orders o ON o.customer_id = c.id AND o.status = 'PAID'
GROUP BY c.id, c.name;
```
The status test belongs in `ON`. In `WHERE` it removes customers without orders.

**2. Customers who never ordered**
```sql
SELECT c.name FROM customers c
WHERE NOT EXISTS (SELECT 1 FROM orders o WHERE o.customer_id = c.id);
```
`NOT IN` returns **nothing** if the inner list contains one `NULL`.

**3. The two largest orders of each customer**
```sql
SELECT customer_id, id, cents FROM (
    SELECT o.*, ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY cents DESC, id) AS n
    FROM orders o
) ranked
WHERE n <= 2;
```
With equal amounts, `ROW_NUMBER` picks one, `RANK` gives 1, 1, 3, and `DENSE_RANK` gives 1, 1, 2. Ask which one they want.

**4. Running total per day**
```sql
SELECT day, SUM(cents) AS today, SUM(SUM(cents)) OVER (ORDER BY day) AS so_far
FROM orders WHERE status = 'PAID'
GROUP BY day;
```

**5. Change against the previous day that has orders**
```sql
SELECT day, total, total - LAG(total) OVER (ORDER BY day) AS change
FROM (SELECT day, SUM(cents) AS total FROM orders GROUP BY day) daily;
```

**6. Keep only the newest row of each duplicate**
```sql
DELETE FROM events
WHERE id NOT IN (SELECT MAX(id) FROM events GROUP BY event_key);
```
Then add a `UNIQUE` constraint, or the duplicates return. (`MAX(id)` is never `NULL` here, so `NOT IN` is safe. MySQL does not let a `DELETE` read its own table in a direct subquery: wrap the inner query once more, `(SELECT * FROM (...) AS newest)`.)

**7. The wrong total after a join**
```sql
-- Wrong: an order with 3 items is counted 3 times
SELECT SUM(o.cents) FROM orders o JOIN items i ON i.order_id = o.id;
-- Right: ask only whether a matching item exists
SELECT SUM(o.cents) FROM orders o
WHERE EXISTS (SELECT 1 FROM items i WHERE i.order_id = o.id);
```

## Use cases
| Case | What helps | Why |
|---|---|---|
| Report while the shop keeps selling | Snapshot (Repeatable read) | All its numbers fit together, and nobody waits |
| Backup of a live database | One long snapshot, better on a replica | Consistent without stopping writes |
| Job queue in a table | `FOR UPDATE SKIP LOCKED` | Workers take different rows instead of waiting |
| Latest status per device | Window function, or a separate "latest" table | One pass over the data. The table is faster if read often |

## When not to use it
- **Do not rely on a snapshot to protect a limit** such as stock or a budget. Lock or use a conditional update.
- **Do not run hour-long transactions on the main database.** Use a replica or a [warehouse](../23_data_warehouse_and_lakehouse/README.md).
- **Do not put everything in one huge query** if two simple ones are clearer and fast enough.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Keeping old versions | Reads never wait for writes | Extra space and clean-up work |
| Repeatable read | A steady picture | Updates can fail with a conflict and need a retry (PostgreSQL) |
| Read committed | Few conflicts | Two reads in one transaction may differ |
| Window function | One readable query | Sorting large sets needs memory |
| Correlated subquery | Easy to write | May run once per row if the planner cannot rewrite it |

## What goes wrong
- **The table grows but the row count does not.** Dead versions are not cleaned up. Fix: find old open transactions, and tune autovacuum for busy tables.
- **"Idle in transaction"** connections can hold back the clean-up and keep their locks. Fix: a timeout, and never wait for a user or another service inside a transaction.
- **Many updates to one row**, such as a counter, create many versions and a queue of writers. Fix: insert small rows and add them up, or split the counter.
- **`COUNT(column)` is smaller than expected**, because it skips `NULL`. `COUNT(*)` counts rows.
- **`status <> 'PAID'` misses rows with no status.** A comparison with `NULL` is never true. Fix: `IS DISTINCT FROM` in PostgreSQL, or a `NOT NULL` column.
- **A filter hides the index**: `WHERE DATE(created_at) = '2026-12-01'` cannot use a plain index on `created_at`. Fix: use a range, `>= '2026-12-01' AND < '2026-12-02'`.

## Interview questions
1. **How can a database let you read a row that someone is updating?** It keeps the old version, and your snapshot points to it until the change is committed and you take a new snapshot.
2. **Do writers ever block each other under MVCC?** Yes, on the same row. The second waits. Then it continues with the new value (Read committed) or fails (Repeatable read in PostgreSQL).
3. **Why is a long read-only transaction harmful?** The database must keep every version it might still need, so tables or undo logs grow for everyone.
4. **`WHERE` or `HAVING`?** `WHERE` filters rows before grouping, `HAVING` filters groups after it. Use `WHERE` when you can, as less data is grouped.
5. **How do you get the top N per group?** `ROW_NUMBER()` partitioned by the group, then filter outside. Say what happens with equal values.
6. **A query is slow. What do you do?** Look at the plan with `EXPLAIN ANALYZE`, compare estimated and real row counts, then fix the filter, the index or the join. Measure again.
7. **`UNION` or `UNION ALL`?** `UNION` removes duplicates, which costs work. If duplicates are impossible or wanted, use `UNION ALL`.
