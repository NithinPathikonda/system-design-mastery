# One-Page Cheat Sheets

For the last day. If a line is unclear, open the topic page.

## Estimation
- 1 day = 86,400 s, roughly 100,000. **1 million a day ≈ 12 per second**; 1 billion a day ≈ 12,000 per second.
- Peak = average × 2 to 5 (an assumption; say it).
- Storage = records per day × size × days kept × copies, plus indexes.
- 1 KB × 1 million = 1 GB. 1 KB × 1 billion = 1 TB.

| Availability | Down per 30 days | Down per year |
|---|---|---|
| 99% | 7.2 hours | 3.65 days |
| 99.9% | 43 minutes | 8.8 hours |
| 99.99% | 4.3 minutes | 53 minutes |

Rough speed order, fastest first: memory, SSD read, network round trip inside a data centre, spinning-disk seek, round trip between continents (often 100 ms or more). Exact figures depend on hardware.

## HLD in six steps
Requirements → estimates → API and data → diagram → deep dives → failures.

Always ask yourself: what is the source of truth, what happens on retry, what happens when this box dies, what is the hot key, how do I know it is broken.

## LLD in six steps
Requirements → entities → interfaces and errors → main flow → edge cases and threads → extensions.

## SOLID
| Letter | In plain words |
|---|---|
| S | One reason to change |
| O | Add behaviour without editing working code |
| L | A child keeps the parent's promises |
| I | Small interfaces; no unused methods |
| D | Depend on an interface, pass the implementation in |

## Reliability
Timeout on every remote call. Retry only idempotent work, with backoff, jitter and a limit. Circuit breaker and bulkheads for a failing dependency. Queue with a limit, then reject. Unknown outcome is not failure: reconcile.

## Data
| Isolation level (SQL standard) | Still allowed |
|---|---|
| Read Committed | Non-repeatable reads, phantoms |
| Repeatable Read | Phantoms |
| Serializable | None of these |

Databases differ: PostgreSQL defaults to Read Committed and MySQL InnoDB to Repeatable Read. Snapshot isolation can still allow write skew.

B-tree: good general reads and writes. LSM tree: fast writes, pays with compaction and checking several files on reads.

## Structures to name
| Need | Structure |
|---|---|
| Maybe seen before (false positives, no false negatives in a standard filter) | Bloom filter |
| Count distinct, approximately | HyperLogLog |
| Frequency, approximately | Count-Min sketch |
| Ranking | Sorted set |
| Prefix search | Trie |
| Nearby places | Geohash, S2, H3, quadtree |
| Even spread with few moves | Consistent hashing |
| LRU | Hash map plus doubly linked list (`OrderedDict`) |

## AI/ML
- RAG: parse, chunk, embed, index, retrieve, filter by permission, rerank, generate, cite.
- Retrieval: recall@k, MRR, nDCG. Classification: precision, recall, PR-AUC when positives are rare. Probabilities: calibration.
- Rollout: offline evaluation → shadow → canary → A/B → ramp, with rollback.
- LLM cost ≈ input tokens × input price + output tokens × output price.
- Latency: time to first token and tokens per second are different problems.
- Safety: treat retrieved text and model output as untrusted; check permissions in code.

## Before the interview
Sleep. Keep water and paper ready. Say your assumptions. If stuck, say what you know and what you would measure.
