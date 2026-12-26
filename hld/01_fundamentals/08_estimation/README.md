# Back-of-the-Envelope Estimation

## In one minute
Estimates exist to make a **decision**: one server or many, cache or not, shard or not. Being within a factor of about 3 is enough. State your assumptions, round hard, and finish every number with "so this means…".

## How it works
**Round numbers to remember**
- 1 day = 86,400 s, use 100,000. So **1 million per day ≈ 12 per second**.
- 1 KB × 1 million = 1 GB. 1 KB × 1 billion = 1 TB.
- Peak is *often 2 to 5 times* the average. Ask, because flash sales are far higher.

**Rough speeds** (orders of magnitude; real values depend on hardware)
| Operation | About |
|---|---|
| Read from RAM | 100 ns |
| Read from a local SSD | 100 µs |
| Round trip in one data centre | 0.5 ms |
| Round trip between continents | 100 to 200 ms |

**Formulas**
- `QPS = users × actions per day ÷ 86,400`
- `Storage = items per day × size × days × copies`
- `Bandwidth = QPS × response size`
- **Little's law**: `requests in progress = QPS × time each takes`
- `Servers = peak QPS ÷ (QPS per server × target load)`, using about 0.6 to 0.7 as the target

**Availability**
| Target | Allowed downtime per 30 days | Per year |
|---|---|---|
| 99.9% | 43 min | 8.8 h |
| 99.99% | 4.3 min | 53 min |
| 99.999% | 26 s | 5.3 min |

Services needed one after another multiply: three at 99.9% give 0.999³ ≈ 99.7%.

**Worked example: photo app**. *10M daily users, each uploads 0.2 photos of 2 MB and views 50 at 200 KB.*
| Item | Calculation | So this means |
|---|---|---|
| Uploads | 10M × 0.2 ÷ 86,400 ≈ 23/s | Writes are easy |
| New storage | 2M × 2 MB = 4 TB/day, about 1.5 PB/year | Object storage, not a database |
| Views | 10M × 50 ÷ 86,400 ≈ 5,800/s, peak ×3 ≈ 17,000/s | Reads dominate |
| Bandwidth | 17,000 × 200 KB ≈ 3.5 GB/s | A CDN is required |

## Use cases
| Question | Estimate that answers it |
|---|---|
| Do we need sharding? | Total size and peak writes per second |
| How big is the cache? | Hot items × item size |
| How many worker threads? | Little's law |
| Is a CDN needed? | Peak bandwidth |

## When not to use it
- The number would not change the design. Skip it and say why.
- You can measure instead. In real work, a load test beats a guess.
- Do not spend more than about five minutes of an interview on it.

## Trade-offs
| Habit | Gain | Risk |
|---|---|---|
| Rounding hard | Fast and easy to follow | Fine for choices, not for buying hardware |
| Planning for peak | Survives busy hours | Idle machines unless you scale automatically |
| Generous safety margin | Fewer surprises | Higher cost |

## What goes wrong
- **Bits and bytes mixed up**: networks use bits. 10 Gb/s is 1.25 GB/s.
- **Forgetting copies and indexes**: three copies triple the storage.
- **Using the average**: systems fail at peak, not at the average.
- **Numbers with no conclusion**: the interviewer learns nothing from "23 per second" alone.

## Interview questions
1. **100M requests per day: what is the QPS?** About 1,200 on average. With a 3× peak, about 3,500. A few servers can handle that if each request is light.
2. **A service gets 2,000 QPS and each call takes 50 ms. How many are in progress?** 2,000 × 0.05 = 100. That is also the minimum number of threads if each call blocks one.
3. **How much storage do 1B messages per day of 200 bytes need for a year?** 200 GB/day, about 73 TB/year, about 220 TB with three copies.
4. **Two services at 99.9% are both required. What is the total?** About 99.8%. To improve it, remove the dependency from the critical path or give it a fallback.
5. **How would you size a cache?** *If 10M products average 1 KB and 20% are hot*, that is 2M × 1 KB = 2 GB plus overhead. One server holds it; use two for safety.
6. **The interviewer gives no numbers. What do you do?** Propose sensible ones, say they are assumptions, and ask if the order of magnitude is right.
