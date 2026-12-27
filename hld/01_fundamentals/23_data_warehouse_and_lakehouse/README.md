# Data Warehouse and Lakehouse

## In one minute
Your app's database answers "show order 42" very fast. It is bad at "revenue per country for two years", which reads millions of rows and slows real users down. So companies copy the data to a separate analytics system. A **warehouse** stores cleaned tables in a format made for such questions. A **data lake** stores raw files cheaply. A **lakehouse** adds warehouse-like tables, with safe updates, on top of the lake's cheap files.

## How it works
| | App database (OLTP) | Warehouse (OLAP) |
|---|---|---|
| Typical question | One order by id | Totals over millions of rows |
| Storage | By row | By column |
| Writes | Many small ones | Large batches or micro-batches |
| Users | Customers | Analysts, dashboards, ML |

**Why columns help.** *Assume 1 billion rows of 500 bytes, and a report that needs 3 columns of 8 bytes.* Row storage reads 1B × 500 B = 500 GB. Column storage reads 1B × 24 B = 24 GB. If the table is also split by month over 30 equal months and the report needs one, it reads 24 ÷ 30 = 0.8 GB. Similar values sit together, so columns also compress well.

```mermaid
flowchart LR
    A[(App databases)] -->|change data capture| R[Raw files: kept as they arrived]
    E[Events from Kafka] --> R
    R -->|clean, remove duplicates| C[Clean tables]
    C -->|join and add up| M[Business tables: facts and dimensions]
    M --> D[Dashboards]
    M --> ML[ML features]
    Q[Quality checks] -.->|stop a bad batch| C
```

- **ETL** transforms data before loading. **ELT** loads raw data first and transforms it inside the platform. ELT is common now because raw data is kept and can be processed again.
- **Star schema**: a large **fact** table of events (`sales`) with ids pointing to smaller **dimension** tables (`product`, `store`, `date`). Decide the **grain** first: exactly what does one fact row mean?
- **History** (slowly changing dimension, type 2): when a customer moves city, add a new row with `valid_from` and `valid_to` instead of overwriting. Old sales keep the old city.
- **Table formats** (Apache Iceberg, Delta Lake, Apache Hudi) keep a record of which files make up each version of a table. In Iceberg, a commit swaps one pointer to the new version in a single step, so readers see the old version or the new one, never half of each. A writer that loses the race checks again and retries.

## Use cases
| Case | Choice | Why |
|---|---|---|
| Finance reports from three app databases | Warehouse | Clean, agreed tables and standard SQL |
| Keep all click events for future ML | Lake or lakehouse | Cheap files, and no fixed use needed today |
| The same tables for SQL and ML jobs | Lakehouse | One copy, read by different engines |
| Delete one person's rows from huge files | Lakehouse table format | Supports row deletes, which plain files do not |
| Refund and order corrections arriving days late | Raw layer plus re-run of affected days | The original data is still there |

## When not to use it
- **Data shown to users in milliseconds**: serve it from an app database or cache, filled from the warehouse if needed.
- **Live dashboards over a stream** where seconds matter: use a real-time OLAP store such as ClickHouse, Druid or Pinot.
- **A small company with one database**: a read replica and a few SQL views are enough at first.
- **Checks that guard money or stock**: warehouse data is late. Decide in the source system.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Warehouse | Fast SQL, managed, strong rules | Can cost more, may tie you to one vendor |
| Plain lake | Cheapest, stores anything | Easily becomes a mess nobody trusts |
| Lakehouse | Cheap files with safe table updates | You must run upkeep such as merging small files |
| Fresher data (minutes) | Quicker decisions | More small files, more compute |
| Many partitions | Reads skip more data | Too many tiny files make planning and reading slow |
| One wide table | Simple, fast reports | Repeated data, and changes mean large rewrites |

## What goes wrong
- **Two dashboards show different revenue.** Each team wrote its own rule. Fix: one owned definition per metric, in a shared table.
- **A re-run doubles the numbers**, because the job appends. Fix: overwrite the whole day's partition, or merge on a unique key.
- **Totals triple after a join**, because one row matched several. Fix: write down each table's grain, and test that keys are unique.
- **An app team renames a column and reports break.** Fix: a contract for shared data, checked in the app team's build.
- **Late events are missing.** Fix: partition by when it happened, keep the arrival time too, and process the last few days again.
- **Thousands of tiny files.** Frequent writes create them. Fix: a regular job that merges them (compaction).
- **A huge bill from one careless query.** Fix: require a partition filter, and set limits per team.

## Interview questions
1. **Why not run reports on the production database?** Large scans compete with users for memory and disk, and row storage reads far more than the report needs.
2. **Why is column storage faster here, and when is it slower?** It reads only the needed columns and compresses well. It is slower for fetching or updating one whole row.
3. **Warehouse, lake or lakehouse?** Mostly SQL reports: warehouse. Mostly raw files for ML: lake. Both on the same data, or avoiding a second copy: lakehouse.
4. **How do you copy an app database without hurting it?** Take one snapshot, then follow its change log (CDC). Apply changes by key and log position, so repeats and old changes do no harm.
5. **How do you make a daily job safe to run again?** Each run replaces exactly its own day, and publishes only after the quality checks pass.
6. **How do two writers avoid breaking a lakehouse table?** Each prepares new files, then tries to commit in one step. The second sees that the version changed, checks for a conflict and retries.
7. **How do you handle a product that changes category?** If reports need the category at the time of sale, keep history rows. If they always want today's, overwrite.

Related: [stream and batch](../15_stream_and_batch/README.md), [event-driven systems](../14_event_driven_and_cqrs/README.md), [database internals](../06_database_internals/README.md), [SQL and NoSQL](../10_sql_vs_nosql/README.md).
