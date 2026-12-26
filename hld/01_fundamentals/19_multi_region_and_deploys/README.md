# Multi-Region Systems and Safe Deployments

## In one minute
**Multi-region** protects you from losing a whole region and brings data nearer to users. It is expensive and hard, so match it to two numbers:
- **RPO**: how much recent data may we lose?
- **RTO**: how long may we be down?

**Safe deployment** matters just as much, because changes are a very common cause of outages. Release to a few, watch, then continue.

## How it works
| Setup | RTO | RPO | Relative cost |
|---|---|---|---|
| Backups in another region | Hours | Since the last backup | Low |
| Standby: data copied, small servers | Minutes to an hour | Seconds, with asynchronous copying | Medium |
| Active-passive: full copy ready | Minutes | Seconds | High |
| Active-active: all serve users | Seconds to minutes | Depends on copying | Highest |

**Active-active choices**: give each user a **home region** for writes, accept writes anywhere and merge conflicts, or use a database that agrees across regions and accept slower writes.

**Cells**: split users into independent copies of the whole stack. A bad change or overload then harms one cell only.

| Release method | How | Watch out |
|---|---|---|
| Rolling | Replace servers a few at a time | Old and new run together |
| Blue-green | Full second set, then switch | Double capacity; the database is still shared |
| Canary | 1% → 10% → 50% → 100% | Needs good metrics and automatic rollback |
| Feature flag | Code is deployed but off | Remove old flags |

**Changing a database without downtime (expand and contract)**, for renaming a column:
1. Add the new column. 2. Write to both. 3. Copy old rows in small batches. 4. Read from the new one. 5. Stop writing the old one. 6. Drop it later.

Each step can be undone, and old and new code both work throughout.

## Use cases
| Case | Choice | Why |
|---|---|---|
| Internal tool | Backups in another region | Hours of downtime are acceptable |
| Online shop | Active-passive, tested often | Good protection at a reasonable cost |
| Global chat | Active-active, home region per conversation | Low delay, no conflicting writes |
| Personal data law | Data kept in the user's region | A legal need, not a speed one |

## When not to use it
- **Before using several zones in one region**: zones already protect against most hardware and building failures.
- **Active-active because it sounds best**: conflicts and testing are a permanent cost.
- **Canary with very few requests**: there is not enough data to judge. Use longer periods or test traffic.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Synchronous copy between regions | No lost writes | Every write waits for the distance |
| Asynchronous copy | Fast writes | Recent writes can be lost in failover |
| Many small releases | Easy to find the bad change | Needs strong automation |

## What goes wrong
- **Failover that was never practised** does not work on the day. Fix: rehearse it regularly.
- **The other region cannot carry all traffic**. With two active regions, each must stay below 50% load.
- **Global settings changed everywhere at once**. Fix: roll out configuration in steps, like code.
- **Rollback impossible** because the new version changed the data format. Fix: expand and contract.
- **Failing back** overwrites newer data. Fix: copy changes back and compare before you switch.

## Interview questions
1. **RPO is 0. What does that force?** Synchronous copying, so each write waits for another place. Usually do this across zones, as regions add a lot of delay.
2. **How do you move users to another region?** Change DNS or a global load balancer. Expect some clients to keep old addresses for a while.
3. **How do you deploy a change to a table with 1 billion rows?** Expand and contract, with small batches that pause when replicas lag.
4. **Blue-green or canary?** Blue-green gives a quick switch back. Canary limits harm to a few users. They can be combined.
5. **What triggers automatic rollback?** Error rate, latency, or a business number such as completed orders, compared with the old version at the same time.
6. **Two users edit the same data in two regions. What now?** Route both to that record's home region, or define merge rules. Do not rely on clocks alone.
