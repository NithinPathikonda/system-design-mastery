# Unique ID Generator

## In one minute
Many servers must create ids that never clash, ideally without asking a central service each time. Often you also want ids that sort roughly by time, because that keeps database inserts efficient.

## How it works
| Method | Size | Sorted by time | Needs coordination |
|---|---|---|---|
| Database auto-increment | 64 bits | In order for one database | Yes, one database |
| UUIDv4 | 128 bits, 122 random | No | No |
| UUIDv7 | 128 bits, 48-bit milliseconds first | Yes, by millisecond | No |
| Snowflake | 64 bits | Roughly | Worker id only |
| Range allocation | 64 bits | Roughly | One call per range |

**Snowflake layout**: 1 unused bit, 41 bits of milliseconds, 10 bits of worker id, 12 bits of sequence.
- 2⁴¹ ms ≈ 69.7 years from the start date you choose
- 2¹⁰ = 1,024 workers
- 2¹² = 4,096 ids per worker per millisecond, about 4 million per second

```python
def next_id(self) -> int:
    with self._lock:
        now = self._clock_ms()
        if now < self._last_ms:
            raise ClockMovedBackwards(self._last_ms - now)
        if now == self._last_ms:
            self._sequence = (self._sequence + 1) & 0xFFF
            if self._sequence == 0:               # 4,096 used: wait for the next ms
                while now <= self._last_ms:
                    now = self._clock_ms()
        else:
            self._sequence = 0
        self._last_ms = now
        return ((now - EPOCH_MS) << 22) | (self._worker_id << 12) | self._sequence
```

**Range allocation**: a server takes ids 1,000,001 to 1,001,000 from the database, then uses them from memory. After a crash the rest are skipped, which is harmless.

## Use cases
| Case | Choice | Why |
|---|---|---|
| One database, moderate load | Auto-increment | Simplest |
| Records made offline on phones | UUIDv7 | No contact with a server |
| Messages and posts at large scale | Snowflake | Small, sortable, fast |
| Short links | Range allocation + Base62 | Short codes with no clashes |

## When not to use it
- **Time-based ids as secrets**: they can be guessed and reveal creation time. Use long random tokens for reset links.
- **As exact order across servers**: clocks differ, so it is only approximate.
- **Snowflake for a small system**: you would manage worker ids for nothing.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| 64 bits instead of 128 | Smaller indexes | Must coordinate worker ids |
| Time first | Inserts go to the end of the index | Can create a hot range when sharded by id |
| Fully random | Hard to guess, spreads load | Scattered inserts |

## What goes wrong
- **Clock moves backwards**: ids could repeat. Fix: wait if the gap is a few milliseconds, otherwise refuse and alert.
- **Two servers get the same worker id**: duplicates appear. Fix: lease ids from etcd or a database, and stop when the lease is lost.
- **JavaScript rounds large numbers**: exact only up to 2⁵³ − 1. Fix: send ids as strings in JSON.
- **Sequential public ids** show competitors how many orders you have. Fix: a separate random public id.

## Interview questions
1. **Can UUIDv4 clash?** In theory. With 122 random bits, about 2.7 × 10¹⁸ ids are needed for a 50% chance, so in practice no, if the random source is good.
2. **Why do random keys slow down InnoDB?** Rows are stored in key order, so inserts touch pages everywhere and cause splits.
3. **More than 4,096 ids in one millisecond?** Wait for the next one. If it happens often, use more workers or change the bit split.
4. **How do you assign worker ids in Kubernetes?** A StatefulSet number, or a lease in etcd or a database row.
5. **How do you make a 7-character short code?** 62⁷ ≈ 3.5 trillion values. Encode a unique number in Base62; shuffle it if codes must not be guessable.
6. **What happens after 69 years?** The time bits run out. That is why you pick your own start date, not 1970.
