# Message Queue and Log

## In one minute
A queue lets one service hand work to another without waiting. It absorbs bursts and lets each side fail or restart alone. There are two families:
- **Queue** (RabbitMQ, SQS): a message is work, removed when done.
- **Log** (Kafka): a message is a record, kept for a time, read by many groups at their own pace.

**Picture it**: two ways to use paper in a kitchen. A *queue* is the rail with order tickets: a cook takes one, cooks it, and throws the ticket away. A *log* is the kitchen diary: nobody tears out pages, and each reader has their own bookmark and can turn back.

**Where the picture stops**: A cook knows whether a meal is finished. If a worker crashes after doing the job but before saying "done", the queue hands the message out again, so doing it twice must be harmless.

## How it works
```mermaid
graph LR
    P[Producer] -->|key = order_id| T0[Partition 0]
    P --> T1[Partition 1]
    T0 --> C1[Billing worker 1]
    T1 --> C2[Billing worker 2]
    T0 --> E1[Email worker]
    T1 --> E1
```
**In a log**
- A topic is split into partitions. **Order is kept only inside a partition**, and equal keys go to the same one.
- Each group reads every message; inside a group, one partition has one reader. So partitions limit parallel work.
- A reader stores its position, the **offset**.
- With `acks=all`, a write succeeds after all in-sync replicas have it. `min.insync.replicas=2` refuses writes when fewer than two are in sync.

**Delivery**
| Promise | How | Result of a crash |
|---|---|---|
| At most once | Save the offset, then process | May lose a message |
| At least once | Process, then save the offset | May repeat a message |
| Exactly-once effect | At least once + remove duplicates, or a transaction | Correct result |

**In a queue**: a taken message is hidden for a **visibility timeout**. If it is not confirmed in time, another worker gets it.

**Dead letter queue**: after several failures, move the message aside so it stops blocking others, and alert someone.

Code: [Pub/Sub](../../../lld/04_machine_coding/15_pub_sub/README.md).

## Use cases
| Case | Choice | Why |
|---|---|---|
| Resize an image, send an email | Queue | Independent tasks, each done once |
| Order events for five teams | Log | Many readers, and replay is possible |
| Copy database changes to search | Log, key = row id | Order per row matters |
| Peak orders in a sale | Either | Work waits safely while workers catch up |

## When not to use it
- **The caller needs the result now**: call directly.
- **Two services, low volume**: a jobs table may be enough.
- **As a database you search in**: queues are read in order, not queried.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| More partitions | More parallel work | More overhead; changing the count moves keys |
| Larger batches | Higher throughput | Messages wait a little |
| `acks=all` | No loss of confirmed data while an in-sync copy remains | Slower than `acks=1` |

## What goes wrong
- **Lag keeps growing**: consumers are too slow. Fix: more workers up to the partition count, faster processing, or batches.
- **A bad message blocks a partition**. Fix: limited retries, then a dead letter queue.
- **Repeated work** after a rebalance or timeout. Fix: idempotent consumers.
- **One key is too busy**. Fix: a finer key, if order allows it.
- **Retrying out of order**: a retry topic breaks order per key. Fix: for ordered data, stop that key until it succeeds.

## Interview questions
1. **How do you keep events of one order in sequence?** Use the order id as key, so they share a partition, and allow only one worker on it.
2. **Kafka or RabbitMQ?** Kafka for many readers, replay and very high volume. RabbitMQ for task queues with routing, priorities and per-message confirmation.
3. **10 partitions and 15 consumers in a group?** Five are idle.
4. **How do you make a consumer idempotent?** Store the message id with a unique constraint in the same transaction as the change.
5. **What if messages arrive faster than you can process?** The queue hides it for a while. Add workers, reject early, or drop less important work.
6. **How many partitions?** Target throughput ÷ throughput of one consumer, plus room to grow. *50 MB/s with 5 MB/s per consumer* needs at least 10.
