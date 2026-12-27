# Probabilistic Data Structures

## In one minute
Accept a small, known error and save a huge amount of memory:
- **Bloom filter**: "Have I seen this?" → *definitely not* or *probably yes*.
- **HyperLogLog**: "How many different ones?" → about right.
- **Count-Min Sketch**: "How often did this appear?" → never too low, sometimes too high.

**Picture it**: a wall of lamps at a party. Your name decides which three lamps you switch on when you arrive. If one of your three is off, you were certainly never here. If all three are on, you were probably here, but other guests may have switched them on. That is a *Bloom filter*, and nobody stored a single name. *HyperLogLog* is like hearing "my longest run of heads was 12": the person has probably flipped a coin thousands of times.

**Where the picture stops**: One lucky person can get 12 heads early, so a single story is a bad estimate. HyperLogLog keeps many such records and combines them. Also, its "coin flips" come from the item itself, so the same visitor always gives the same flips and is not counted twice.

## How it works
**Bloom filter**: an array of `m` bits and `k` hash functions. To add, set `k` bits. To check, look at those bits: any 0 means it was never added.
- `m = −n × ln(p) ÷ (ln 2)²` and `k = (m ÷ n) × ln 2`
- For a 1% error: about **9.6 bits per item** and 7 hash functions, whatever the item's size.
- *1 billion URLs at 1%*: about 1.2 GB, while the URLs themselves at 100 bytes need 100 GB.
- You cannot remove items. A counting Bloom filter or a cuckoo filter can.

**HyperLogLog**: hash each item and remember the longest run of leading zeros per bucket. Rare patterns suggest many different items. The typical error is `1.04 ÷ √buckets`. Redis uses 16,384 buckets: at most 12 KB per counter with about 0.81% error. Two counters **merge** without losing accuracy, so daily counts combine into a month.

**Count-Min Sketch**: a grid with one hash function per row. Add 1 in each row; the estimate is the **smallest** of those cells. Collisions only add, so it never reports too few. Pair it with a small heap to find the top items.

| Structure | Question | Error direction | Remove? | Merge? |
|---|---|---|---|---|
| Bloom filter | Seen before? | False "yes" only | No | Yes, same settings |
| HyperLogLog | How many different? | Either way | No | Yes |
| Count-Min Sketch | How often? | Too high only | Limited | Yes, same settings |
| t-digest | What is p99? | Small, best at the ends | No | Yes |

## Use cases
| Case | Structure | Why |
|---|---|---|
| Crawler: was this URL visited? | Bloom filter | A false yes only skips one page |
| Database: is the key in this file? | Bloom filter | Avoids useless disk reads in LSM stores |
| Unique visitors per page | HyperLogLog | Millions of counters at a few KB each |
| Trending searches | Count-Min Sketch and heap | Only the big ones matter |
| Latency percentiles across servers | t-digest or histogram | Can be combined correctly |

## When not to use it
- **Money, billing or legal counts**: use exact numbers.
- **Small data**: a normal set is exact and simple.
- **When a false yes does harm**: "this username is taken" needs a real check afterwards.
- **When you must list the items**: these structures do not store them.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Lower Bloom error | Fewer false yeses | More memory: about 4.8 bits per item for each 10× |
| More hash functions | Better, up to the ideal number | Slower, and worse beyond it |
| Wider sketch | Smaller overcount | More memory |

## What goes wrong
- **Bloom filter fuller than planned**: the error climbs quickly. Fix: size for the future, or add new filters as it grows.
- **Filter lost or old**: it says "no" for items that exist. Fix: rebuild from the real data before using it.
- **Rare items in a Count-Min Sketch** look too common. Fix: trust it only for frequent items.
- **Subtracting HyperLogLogs** to get overlap: small overlaps are lost in the error.

## Interview questions
1. **Can a Bloom filter say "no" for an item that was added?** No, if it was built correctly and nothing was removed. It can only say "yes" wrongly.
2. **How much memory for 100M items at 1%?** 100M × 9.6 bits ≈ 960M bits ≈ 120 MB.
3. **How would you use one in front of a database?** If the filter says no, return "not found" at once. If yes, query the database as normal.
4. **Why does Count-Min take the minimum?** Every cell is the true count plus collisions. The smallest has the least added to it.
5. **Unique users per day are stored as numbers. How do you get the month?** You cannot add them, since users repeat. Store a HyperLogLog per day and merge them.
6. **How do you support removal?** Counting Bloom filter, cuckoo filter, or rotate filters by day and drop the oldest.
