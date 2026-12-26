# When to Use What

Pick by the requirement, then say what you give up. These are defaults, not laws: a different requirement can change the answer.

## Storage

| Need | Use | Real use case | What you give up |
|---|---|---|---|
| Transactions, joins, constraints | Relational (PostgreSQL, MySQL) | Orders, payments, seat booking | Spreading writes over many machines takes more work |
| Very high write rate, known queries by key and time | Wide-column (Cassandra) | Chat history, device events | Joins and ad-hoc queries |
| Lookup by key, very low latency | Key-value (Redis, DynamoDB) | Sessions, carts, counters | Rich querying |
| Flexible nested records | Document (MongoDB) | Product catalogue with varied attributes | Cross-document work is more limited and costs more |
| Full-text search, ranking, facets | Search index (Elasticsearch, OpenSearch) | Product search, log search | It is a copy that lags the source |
| Large files | Object storage (S3, GCS) | Video, images, backups | Cannot edit part of an object in place; you write a new object |
| Aggregations over billions of rows | Columnar / OLAP (ClickHouse, BigQuery) | Dashboards, ad reporting | Poor at many small updates |
| Similar meaning, not exact words | Vector index | RAG retrieval, recommendations | Approximate results; memory cost |

More: [SQL vs NoSQL](../hld/01_fundamentals/10_sql_vs_nosql/README.md), [database internals](../hld/01_fundamentals/06_database_internals/README.md).

## Caching

| Pattern | Use when | Watch out for |
|---|---|---|
| Cache-aside | Default for read-heavy data | Stale data after a write; many misses at once |
| Write-through | Reads right after writes must be warm | Slower writes; caches data nobody reads |
| Write-behind | Very high write rate, some loss acceptable or the buffer is durable | Lost writes if the cache node dies |
| CDN | Public content, far-away users | Purging takes time; never cache private data as public |
| No cache | Data changes on every read, or must be exact | Nothing: a cache here only adds bugs |

More: [caching](../hld/01_fundamentals/03_caching_and_thundering_herd/README.md), [distributed cache](../hld/02_building_blocks/02_distributed_cache/README.md).

## Communication

| Need | Use | Real use case |
|---|---|---|
| Ordinary request and reply, public API | REST over HTTP | Mobile app backend |
| Typed, fast calls between services | gRPC | Internal service mesh |
| Server pushes a one-way stream to a browser | Server-Sent Events | Streaming LLM answers, live scores |
| Both sides send at any time | WebSocket | Chat, collaborative editing |
| Occasional updates, simplest to run | Polling or long polling | Job status page |
| Notify another company's server | Webhook (signed, retried, deduplicated) | Payment provider callbacks |

More: [networking](../hld/01_fundamentals/05_networking_protocols/README.md), [API design](../hld/01_fundamentals/09_api_design/README.md).

## Queues and events

| Need | Use | Why |
|---|---|---|
| Each job done by one worker | Work queue (SQS, RabbitMQ) | Acknowledge, retry, dead-letter |
| Many consumers read the same events, can replay | Log (Kafka) | Kept by retention; order within a partition |
| Database change and event must both happen | Transactional outbox | A database commit and a broker publish are not one transaction |
| Steps across services that can fail half way | Saga with compensating actions | No single transaction spans the services |
| Caller needs the answer now | A direct call, not a queue | A queue adds delay and a second failure path |

More: [message queue](../hld/02_building_blocks/05_message_queue/README.md), [distributed transactions](../hld/01_fundamentals/11_distributed_transactions/README.md).

## Consistency and coordination

| Need | Use |
|---|---|
| Never sell the same seat twice | Conditional update or unique constraint in one database |
| Retry a payment safely | Idempotency key, stored with the request details and result |
| Only one worker at a time, and a late worker must be harmless | Lease plus fencing token checked by the resource |
| Agree on a leader or configuration | A consensus system (etcd, ZooKeeper), not your own |
| Like counts, view counts | Eventual consistency |
| User must see their own write | Read from the leader, or track the version the user has seen |

## Python concurrency

| Work | Use | Real use case |
|---|---|---|
| Many waits on network, async libraries | `asyncio` | Gateway calling several APIs |
| Waits on blocking libraries | `ThreadPoolExecutor` | Calling a sync database driver |
| Heavy Python CPU work | `ProcessPoolExecutor` | Image resizing in pure Python |
| Protect shared state | `threading.Lock` | Inventory counter |
| Same thread must take the lock again | `threading.RLock` | A locked method calling another locked method |
| Wait until something becomes true | `threading.Condition` or `queue.Queue` | Bounded job queue |
| Limit how many run at once | `threading.Semaphore` | At most 10 calls to a partner |

Rule: never hold a lock while calling a network service or a user's callback. More: [concurrency](../lld/03_concurrency/01_locks_and_deadlocks/README.md).

## Design patterns

| The problem says | Pattern | Real use case |
|---|---|---|
| "Several ways to calculate this" | [Strategy](../lld/02_design_patterns/01_strategy/README.md) | Parking fees, coupon rules |
| "Behaviour depends on the current status" | [State](../lld/02_design_patterns/05_state/README.md) | Vending machine, order lifecycle |
| "Others need to know when this changes" | [Observer](../lld/02_design_patterns/03_observer/README.md) | Score updates, auction bids |
| "Which class to create depends on input" | [Factory](../lld/02_design_patterns/02_factory/README.md) | Notification channels |
| "Add retry, logging or caching without editing the class" | [Decorator](../lld/02_design_patterns/04_decorator/README.md) | API client wrappers |
| "Try handlers in order" | [Chain of Responsibility](../lld/02_design_patterns/06_chain_of_responsibility/README.md) | Middleware, approval levels |
| "Many optional settings" | [Builder](../lld/02_design_patterns/07_builder/README.md), or keyword arguments in Python | Query or request objects |
| "Their interface does not match ours" | [Adapter](../lld/02_design_patterns/08_adapter_facade/README.md) | Two payment providers |
| "Undo, redo, queue of actions" | [Command](../lld/02_design_patterns/10_command/README.md) | Editor, chess moves |
| "Control or delay access to an object" | [Proxy](../lld/02_design_patterns/12_proxy/README.md) | Lazy loading, permission check |
| "Tree of items treated alike" | [Composite](../lld/02_design_patterns/13_composite/README.md) | File system |

If there is only one way to do it and no sign of a second, write plain code and say which pattern you would add later.

## Rate limiting

| Algorithm | Use when | Cost |
|---|---|---|
| Token bucket | Allow short bursts with a steady average | Two numbers per key |
| Fixed window | Simplest quota | Up to twice the limit around a window edge |
| Sliding window log | Must be exact | Stores every request time |
| Sliding window counter | Good accuracy, low memory | Approximate |
| Leaky bucket (as a queue) | Smooth output rate | Bursts wait or are dropped |

## AI/ML choices

| Question | Choose | When |
|---|---|---|
| Model lacks your facts | Retrieval (RAG) | Facts change, need citations and permissions |
| Model has facts but wrong style or format | Better prompt and examples first, then fine-tuning | You have an evaluation set that shows the gap |
| Must be exact (maths, account balance) | A tool call or plain code | Never ask the model to remember it |
| Exact codes and names matter | Keyword search plus vector search | Product IDs, error codes |
| Small corpus | Exact (brute-force) vector search | It is fast enough when measured |
| Large corpus, low latency | ANN index such as HNSW or IVF | Some recall loss is acceptable |
| Results needed later, high volume | Batch inference | Nightly scoring |
| User is waiting | Online inference, streamed | Chat, autocomplete |
| Many requests to one LLM server | Continuous batching | Self-hosted serving |
| Risky action by an agent | Human approval, least privilege | Refunds, deleting data |

More: [LLM basics](../ai_ml/hld/00_fundamentals/llm_basics.md), [fine-tuning](../ai_ml/hld/00_fundamentals/fine_tuning.md), [security](../ai_ml/hld/00_fundamentals/llm_security.md).
