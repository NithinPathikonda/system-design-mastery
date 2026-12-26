# Question Bank

Cover the answer, say yours out loud, then compare. A strong answer names the trade-off, not only the thing. Each topic page has more questions.

## Python and OOP

**1. `Protocol` or `ABC`?**
`Protocol` checks shape: any class with the right methods fits, with no inheritance. `ABC` needs inheritance (or registration) and can refuse to instantiate incomplete subclasses.
*Follow-up:* does `Protocol` check at run time? Not by default; a type checker does. `@runtime_checkable` allows `isinstance`, which only checks that the members exist.

**2. Composition or inheritance?**
Compose when behaviour varies independently. Inherit only for a true "is a" where the child keeps every promise of the parent.

**3. Why is a mutable default argument a bug?**
The default is created once, when the function is defined, so calls share it. Use `None` and create inside, or `field(default_factory=list)` in a dataclass.

**4. What does a frozen dataclass give you?**
Assigning a field raises. With default `eq=True` it also gets a `__hash__` built from its fields, so hashing works only if those fields are hashable: a `list` field makes `hash()` raise `TypeError`. Freezing is shallow, so that list can still change.
*Follow-up:* fix? Use a `tuple`, or leave the field out with `field(hash=False)`.

**5. Explain Liskov substitution with an example.**
Code that works with the parent must work with any child. A `ReadOnlyList` that raises on `append` breaks callers that expect a list.
*Follow-up:* fix? Depend on a smaller read-only interface.

## Concurrency

**6. Does the GIL make `count += 1` thread-safe?**
No. It is a read, an add and a write, and another thread can run between them. Use a lock. A free-threaded build of Python also exists (optional, officially supported since 3.14), so never rely on the GIL.

**7. Threads, processes or `asyncio`?**
I/O waits: `asyncio` or threads. CPU-heavy Python on the default build: processes. Say that processes copy data between them.

**8. What causes deadlock and how do you stop it?**
Each thread holds something another needs, in a cycle. Take locks in one fixed order, hold them briefly, never call outside code while holding one.

**9. Why wait on a condition in a `while` loop?**
After waking, the condition may no longer be true: another thread got there first, or the wake was spurious. `wait_for(predicate)` does the loop for you.

**10. Two requests miss the cache at once. What happens?**
Both load from the database. Single-flight lets one load while the rest wait with a timeout. Do the load outside the lock.

## LLD

**11. Stop two users booking the same seat.**
Check and mark the seats in one atomic step: a lock in one process, a conditional update or unique constraint in a database. Hold with an expiry while paying.
*Follow-up:* payment succeeds after the hold expired? Re-check ownership at confirm; if lost, refund and record it.

**12. A payment call times out. What now?**
The outcome is unknown: it may have charged. Keep the record as unknown, ask the provider or reconcile, and retry only with the same idempotency key. Never report plain failure.

**13. Same idempotency key, different request body?**
Reject it. Returning the old result would hide that the new request never ran.

**14. How do you make code easy to test?**
Pass in the clock, the ID generator and external services. Then tests can control time and force timeouts.

**15. Money: `float` or what?**
Integer minor units or `Decimal`. Decide the rounding rule and where leftover paise or cents go when splitting.

## HLD basics

**16. What does CAP really say?**
When the network is partitioned, a replicated system cannot both stay linearizable and answer every request on every node. Without a partition the trade is mostly latency against consistency (PACELC).

**17. Does `W + R > N` mean strong consistency?**
It means read and write sets overlap. Concurrent writes, sloppy quorums and partial failures can still produce surprising reads.

**18. How does consistent hashing help?**
Adding or removing a node moves only about 1/N of the keys. Virtual nodes even out the load.

**19. How do you handle a hot key?**
Measure it first. Then cache it near the caller, copy it to several keys for reads, or split a counter into parts. A hot key that must stay strictly ordered cannot be split freely.

**20. Is exactly-once delivery possible?**
Over an unreliable network you design for at-least-once delivery plus idempotent effects. Kafka transactions give exactly-once processing within Kafka; an outside side effect still needs its own protection.

**21. Offset or cursor pagination?**
Cursor for large or changing lists: it uses an index and does not skip or repeat items as rows are added. Offset is fine for small, stable pages.

**22. When do you shard?**
When one primary cannot hold the data or the writes, after indexes, query fixes, caching and read replicas. Choose the shard key from the main query.

**23. What makes retries safe?**
Idempotent operations, a timeout, exponential backoff with jitter, a retry limit, and retrying at one layer only.

**24. What is a circuit breaker?**
After repeated failures it stops calling and fails fast, then lets a few test calls through before closing again.

**25. p50 or p99?**
p99 shows what the slowest 1 in 100 requests see. An average can look fine while many users wait. With fan-out, slow tails are hit more often.

## HLD design

**26. News feed: push or pull?**
Push for ordinary authors so reads are cheap; pull for very large accounts so one post is not written millions of times; merge at read time.

**27. URL shortener: 301 or 302?**
301 may be cached by browsers, which cuts load but hides later clicks and makes changes slow to take effect. 302 keeps requests coming to you.

**28. Flash sale: how not to oversell?**
Admit users at a controlled rate, decrement stock atomically in one place, create orders through a queue, and return stock when payment fails or expires.

**29. Chat: how are messages kept in order?**
Give each conversation an increasing sequence number from one owner. Clients resend with their own message ID and fetch gaps by sequence.

**30. A distributed lock holder pauses past its lease. Problem?**
It may still write after another holder took over. The protected resource must reject older fencing tokens.

## AI/ML design

**31. Walk through RAG.**
Ingest: parse, chunk, embed, index with permissions. Query: retrieve by keyword and vector, filter by access, rerank, build the prompt, generate with citations, check them.

**32. How do you evaluate it?**
Separately. Retrieval: recall@k on labelled questions. Answers: faithfulness to sources and correctness, with human checks on any model judge.

**33. What is prompt injection?**
Text in input or retrieved content that the model treats as instructions. Filtering is not enough: limit what tools can do, check permissions in code, and require approval for risky actions.

**34. What is training-serving skew?**
The model sees features computed differently in production than in training. Share the definitions, log served features, and use point-in-time joins.

**35. How do you roll out a new model?**
Offline evaluation, shadow traffic, a small canary with guard metrics, then ramp, with a fast rollback.

**36. Why reserve tokens before an LLM call?**
Output length is unknown, so many parallel calls could overshoot the limit. Reserve input plus maximum output, then settle with actual usage.

**37. What limits LLM serving throughput?**
Often GPU memory for the KV cache and memory bandwidth during decoding. Batching, paged KV memory, prefix caching and quantization help; each has a cost.

**38. When is a semantic cache dangerous?**
Two prompts can be close in embedding space and mean different things ("cancel" and "do not cancel", or a different account ID). Isolate by tenant, keep the threshold strict, and do not cache personal or action requests.

**39. Fraud labels arrive weeks later. Effect?**
Recent data looks cleaner than it is. Wait for labels to mature before training or judging, and watch input and score drift meanwhile.

**40. Recommendation system shape?**
Candidate generation (cheap, many items), ranking (costly, few items), then business rules. Log what was shown, not only what was clicked.
