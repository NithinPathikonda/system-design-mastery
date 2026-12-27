# CAP and PACELC

## In one minute
When a network failure splits your servers into groups that cannot talk, you must choose for each operation:
- **Consistency (C)**: refuse to answer unless the answer is certainly up to date.
- **Availability (A)**: answer anyway, possibly with old data.

You cannot opt out of **partitions (P)**, because networks do fail. PACELC adds the everyday part: *if Partition, choose A or C; **E**lse, choose **L**atency or **C**onsistency.* Most of the time there is no partition, so the latency choice affects users far more often.

**Picture it**: two ticket offices that sell seats for the same show and call each other before each sale. One day the phone line is cut. They can stop selling until it works again (consistency), or keep selling and risk selling one seat twice (availability). When the line works, calling before each sale is still slower than not calling: that is the "else" part of PACELC.

**Where the picture stops**: With more than two servers it is not always all or nothing. The side that still has a majority can often continue, and only the smaller side must refuse.

## How it works
The words have strict meanings here:
- **Consistency** means *linearizability*: once a write finishes, every later read sees it, as if there were one copy. It is not the C in ACID, which means the data keeps its rules.
- **Availability** means every working node gives a non-error answer. It is not "99.99% uptime".

**Quorums** let you tune the choice. With `N` copies, a write waits for `W` and a read asks `R`. If `R + W > N`, every read group shares at least one node with the latest completed write group.

| N = 3 | Behaviour |
|---|---|
| W=2, R=2 | Overlap; survives one node down for both reads and writes |
| W=3, R=1 | Fast reads; one node down stops writes |
| W=1, R=1 | Fastest; may read old data |

Overlap alone is **not** full linearizability. Concurrent writes, writes that reached only some nodes, and "sloppy" quorums on substitute nodes can still give surprising reads.

## Use cases
| System | Choose | Why |
|---|---|---|
| Bank transfer, seat booking | Consistency | A wrong answer costs more than an error message |
| Shopping cart | Availability | Losing a sale is worse than merging two carts later |
| Likes, view counts | Availability, low latency | Nobody is harmed by a slightly old count |
| Leader election, configuration | Consistency | Two leaders can corrupt data |

Choose **per operation**, not per company. One shop can use availability for browsing and consistency for checkout.

## When not to use it
- **A single database server**: with no replicas there is no partition between copies to reason about.
- **As a label for products**: "MongoDB is CP" is too simple. Behaviour depends on settings, such as which node you read from.
- **As the whole answer**: say what the user sees, not only "I pick AP".

## Trade-offs
| | Strong consistency | Eventual consistency |
|---|---|---|
| During a partition | The smaller side returns errors | Both sides answer |
| Normal latency | Waits for other nodes, possibly far away | Can use the nearest node |
| Developer effort | Simple to reason about | Must handle old data and conflicts |

## What goes wrong
- **Conflicting writes** after both sides accepted changes. Fix: merge rules, version checks, or a single writer per record.
- **Old reads right after a write**. Fix: read your own writes from the leader for a short time.
- **Hidden latency**: a quorum across continents adds a long round trip to each write. Fix: keep a record's quorum inside one region.

## Interview questions
1. **Why can't we choose CA?** A distributed system cannot prevent partitions. When one happens, you either stop answering on one side or risk old data. "CA" only describes a system with no partition to survive.
2. **How is C in CAP different from C in ACID?** CAP's C is about every reader seeing the latest write across copies. ACID's C is about a transaction keeping rules such as "balance is never negative".
3. **With N=5, which R and W survive two failed nodes and still overlap?** R=3 and W=3. Three nodes remain, and 3 + 3 > 5.
4. **What does PACELC add?** It covers normal operation. Synchronous copies give consistency but every write waits; asynchronous copies are fast but can be behind.
5. **Design a like counter and a wallet: what do you choose?** The like counter stays available and becomes correct later. The wallet refuses to spend when it cannot confirm the balance.
6. **Does R + W > N guarantee I never read old data?** Not in every case. It guarantees overlap with completed quorum writes, but concurrent or partly failed writes need extra rules to give linearizable reads.
