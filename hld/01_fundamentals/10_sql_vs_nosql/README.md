# SQL vs NoSQL and Data Modelling

## In one minute
Start with a relational database unless you can name the reason not to. Then:
- **SQL**: model the *data*, and ask many kinds of questions later.
- **NoSQL**: model the *questions*. You must know them in advance, and in return the system spreads over many servers easily.

"NoSQL scales, SQL does not" is wrong. Relational systems can be sharded, and some distributed SQL databases do it for you.

## How it works
| Type | Shape | Good at | Weak at | Examples |
|---|---|---|---|---|
| Relational | Tables with relations | Transactions, joins, new questions | Spreading writes needs sharding | PostgreSQL, MySQL |
| Key-value | Key → value | Very fast lookups | Searching by anything else | Redis, DynamoDB |
| Document | JSON-like documents | Data read and saved as one unit | Relations between documents | MongoDB |
| Wide-column | Rows grouped by partition key and sorted | Huge write rates, time order | Queries outside the key | Cassandra |
| Graph | Nodes and edges | Many-step relationships | Spreading across servers | Neo4j |
| Search | Inverted index | Text and filters | Being the main copy of the data | Elasticsearch |
| Time series | Points over time | Recent ranges, rollups | General transactions | Prometheus, InfluxDB |

**Modelling by query, for chat**
```text
Question: latest 50 messages of a conversation
Table:    PRIMARY KEY ((conversation_id, month), message_id DESC)
Question: conversations of a user, most recent first
Table:    a second table keyed by user_id, updated on each message
```
The data is stored twice on purpose. `month` keeps one busy conversation from growing into a huge partition.

**Normalize** to avoid storing a fact twice. **Denormalize** when reads need it, and decide how the copies stay in step.

## Use cases
| Case | Choice | Why |
|---|---|---|
| Orders, payments, bookings | Relational | Several rows must change together |
| Sessions, carts | Key-value | Always read by one key |
| Product catalogue with varied attributes | Document, or a JSON column in PostgreSQL | Each category has different fields |
| Messages, activity history | Wide-column | Heavy writes, read by key in time order |
| "Friends of friends who like X" | Graph | Many relationship steps |

Large systems use several, with one **source of truth** and the others fed from it.

## When not to use it
- **NoSQL because it is modern**: at a few hundred writes per second a relational database is simpler.
- **A search engine as the main database**: rebuild it from the source of truth instead.
- **A document database for highly related data**: you will write joins by hand.

## Trade-offs
| | Relational | Query-first NoSQL |
|---|---|---|
| New question later | Write a query, maybe an index | Often a new table and a backfill |
| Schema | Checked by the database | Checked by your code |
| Transactions | Across any rows | Often limited in scope; read the product's rules |

## What goes wrong
- **Huge partition**: one key grows without limit. Fix: add a time bucket or a suffix to the key.
- **Copies disagree** after a failed second write. Fix: send changes through an outbox or change stream.
- **Full scans in a key-value store** because a new question does not match the key. Fix: add an index or table for it.
- **A document that never stops growing**, such as a post with all its comments inside. Fix: store comments separately.

## Interview questions
1. **SQL or NoSQL for an online shop?** Relational for orders and stock, a search engine for product search, and a cache for sessions. Give the reason for each.
2. **When would you leave PostgreSQL?** When measured write load or size exceeds one server after tuning, and the queries fit a key-based model.
3. **How do you join in Cassandra?** You do not. Store the joined result in the shape you read.
4. **Does MongoDB support transactions?** Yes, across documents, but they cost more. A good design changes one document at a time, which is atomic.
5. **A document or a separate table for order items?** Items belong to one order and are read with it, so embedding is natural. Use a table if you often query items across orders.
6. **How do you keep search results in step with the database?** Publish changes from the database log or an outbox, update the index, and rebuild it from time to time to repair errors.
