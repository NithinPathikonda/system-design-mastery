# From Monolith to Services

## In one minute
A **monolith** is one deployable application. **Microservices** are many small ones, each owned by a team and with its own data. Services do not make software faster or simpler. They let **many teams release independently**, and they charge for it with network failures, spread-out data and more operations. If you must split, do it **piece by piece while the system keeps running**, never as one big rewrite.

## How it works
### Choose the shape first
| Shape | Release | Data | Fits |
|---|---|---|---|
| Monolith | All together | One database | One or a few teams |
| **Modular monolith** | All together | One database, each module owns its tables | Growing company. A very good default |
| Microservices | Each alone | One per service | Many teams that block each other |

### Find the borders
Split by **business ability** (orders, payments, catalogue), not by technical layer (a "database service"). Good signs of a border: its own words, its own team, its own rate of change, and few transactions that cross it.

### Move one piece at a time (strangler fig)
```mermaid
flowchart LR
    U[Users] --> R[Router / API gateway]
    R -->|most routes| M[Monolith]
    R -->|/reviews: 5%, then 50%, then 100%| N[New reviews service]
    M -->|change events| N
    M --> DB1[(Old database)]
    N --> DB2[(Reviews database)]
```

1. **Put a router in front**, so that you can switch routes without users noticing.
2. **Clean the border inside the monolith.** All use of reviews goes through one interface. This is often the longest step.
3. **Build the service and copy the data**: one snapshot, then follow the changes (CDC or outbox).
4. **Compare.** Send copies of real reads to the new service, compare the answers, and show users the old one.
5. **Move reads** in small steps, with a quick way back.
6. **Move writes.** At any moment exactly **one** side owns the writes. Changes now flow in the other direction, so you can still go back.
7. **Delete the old code and tables.** Until then, you pay for both.

### What a database used to give you
| Inside one database | Between services |
|---|---|
| `JOIN` | Call an API, or keep a local copy fed by events |
| Transaction | Saga with undo steps, plus an outbox |
| Foreign key | Check when writing, and repair with a regular comparison job |
| One backup point | Each service has its own, so plan how to match them after a restore |

**The arithmetic of a chain.** If a page needs 5 services one after another, each 99.9% available, the result is 0.999⁵ ≈ 99.5%. That is about 3.6 hours down in 30 days instead of 43 minutes.

## Use cases
| Case | Choice | Why |
|---|---|---|
| New product, 6 engineers | Modular monolith | Borders are still changing, and speed matters |
| 15 teams wait for one weekly release | Split out the parts that change most | The pain is waiting for each other, which services do fix |
| Image processing needs GPUs, the rest does not | Split out that one part | Very different hardware and scaling |
| Card data must meet strict rules | A small separate payment service | Fewer systems and people inside the strict area |
| A slow report overloads the shop | Try a read replica first | The problem is load, not team independence |

## When not to use it
- **The code is messy.** A messy monolith becomes messy services with a network in between. Clean the modules first.
- **You need more speed.** A function call becomes a network call. Try caching, indexes and more copies of the monolith first.
- **No automation yet.** Without automatic tests, releases, tracing and alerts, ten services are much harder than one.
- **Two parts always change together.** Keep them together.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Split into services | Independent releases, scaling and technology | Partial failures, tracing, more to run |
| Stay with one modular app | Simple calls, real transactions, easy debugging | One release train, one bad module can stop all |
| Copy data by events | Works while the other service is down | The copy is slightly old |
| Ask by API each time | Always fresh | Slower, and you fail when they fail |
| Big rewrite | Clean start on paper | No value until the end, and the old system keeps changing |

## What goes wrong
- **A distributed monolith**: services that must be released together and call each other in long chains. You have both sets of problems. Fix: merge them, or move the border.
- **A shared database.** Two services change the same tables, so nobody can change them safely. Fix: one owner per table, others use an API or events.
- **Writing to both databases from the app.** One write fails and they differ for ever. Fix: write in one place with an outbox, and let events update the other.
- **The migration stops at 80%.** Fix: plan the deletion of the old part as part of the work, and move one piece fully before starting another.
- **The old model leaks into the new service.** Fix: a translation layer at the border (an anti-corruption layer).
- **One page makes 50 network calls.** Fix: batch calls, or keep the needed fields locally.

## Interview questions
1. **When would you move away from a monolith?** When teams block each other's releases, or one part needs very different scaling or rules, and modules are already clean. I would name the pain and measure it first.
2. **How do you split without downtime?** The strangler approach: router, clean border, copy data, compare, move reads, move writes, delete.
3. **Which part do you take out first?** One with few connections, real benefit and low risk. Not payments. The first one also builds the release and monitoring tools.
4. **How do you handle a transaction that now crosses services?** First ask if the border is wrong. If it is right, use a saga with undo steps and safe retries.
5. **How do you know the new service gives the same answers?** Send it copies of real reads, compare, and explain every difference. For writes, compare both databases regularly.
6. **How do you go back after moving the writes?** Keep the old database updated from the new one until you are sure. Without that, going back loses the new data.
7. **How small should a service be?** Small enough for one team to own fully, and large enough that most changes touch only one service. Lines of code do not matter.

Related: [distributed transactions](../11_distributed_transactions/README.md), [event-driven systems](../14_event_driven_and_cqrs/README.md), [safe deployments](../19_multi_region_and_deploys/README.md), [Kubernetes](../22_kubernetes_and_service_mesh/README.md).
