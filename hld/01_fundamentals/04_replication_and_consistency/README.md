# Replication and Consistency Models

## In one minute
Replication keeps copies of the same data on several servers, to survive failures, serve more reads and be closer to users. The price: copies can disagree for a while. A **consistency model** is the promise about what readers may see during that time.

Replication copies the *same* data; sharding splits *different* data. Large systems use both.

**Picture it**: a school timetable. The office has the original, and copies hang on every classroom door. After a change, somebody walks around and replaces the copies, so for a few minutes two doors can show different times. The office is the leader, the doors are the followers, and the walk is the replication lag.

**Where the picture stops**: The original in the office does not vanish. If a database leader dies before a change was copied, that change can be lost, unless it waited for a copy before it said "saved".

## How it works
| Style | Who accepts writes | Good for | Main problem |
|---|---|---|---|
| Single leader | One node, followers copy it | Most applications | Failover, and followers that lag |
| Multi-leader | One leader per region or device | Offline apps, many regions | Two leaders change the same record |
| Leaderless | Any replica, using quorums | High write availability | Conflicts, repairing old copies |

**When does the leader say "done"?**
- **Asynchronous**: immediately. Fast, but a leader crash can lose recent writes.
- **Synchronous**: after a follower has it. Safer, but slower, and a stuck follower stops writes.
- **Semi-synchronous**: after at least one of several followers has it. A common middle ground.

**Consistency models, strongest first**
| Model | Promise |
|---|---|
| Linearizable | Every read sees the latest completed write |
| Causal | You never see a reply before the message it answers |
| Read-your-writes | You always see your own changes |
| Monotonic reads | You never go back in time between two reads |
| Eventual | If writes stop, copies become equal, at no promised time |

## Use cases
| Case | Choice | Why |
|---|---|---|
| Online store | Single leader plus read replicas | Many reads, simple writes |
| Editing a profile | Read-your-writes | Users think the save failed if they see the old name |
| Notes app that works offline | Multi-leader with merge rules | Each device accepts writes alone |
| Payments ledger | Synchronous copy in another data centre zone | Losing a confirmed payment is unacceptable |

## When not to use it
- **As a backup**: a wrong `DELETE` is copied everywhere in moments. Keep separate, restorable backups.
- **To scale writes**: in a single-leader setup every follower also applies every write. Use sharding.
- **Multi-leader by default**: conflict handling is hard. Use it only when you need local writes in several places.

## Trade-offs
| Conflict rule | Benefit | Cost |
|---|---|---|
| Last write wins | Simple | Silently drops data, and clocks may be wrong |
| Merge in the application | Keeps both intentions | You write and test the rules |
| CRDT data types | Always merge to the same result | Only fit certain data, with extra metadata |

## What goes wrong
- **Two leaders (split brain)**: the old leader was slow, not dead. Fix: majority election, and a rising term number so storage rejects the old leader.
- **Lost writes after failover** with asynchronous copying. Fix: wait for at least one follower for critical writes.
- **Reads that jump back** because each request hits a different follower. Fix: keep a user on one replica, or pass the last seen position.
- **Growing lag** from one huge transaction. Fix: split it, and stop reading from replicas that are too far behind.

## Interview questions
1. **A user saves a change and does not see it. Why?** The read went to a follower that lags. Read that user's data from the leader for a few seconds, or wait until the follower reaches the write's log position.
2. **What happens during failover?** Detect the failure, choose the most up-to-date follower, move writes to it, and block the old leader. Risks are lost recent writes and two leaders.
3. **Why use an odd number of voters?** Four nodes tolerate one failure, the same as three. The extra node adds cost without more tolerance.
4. **Semi-synchronous or asynchronous?** Ask what losing the last second of data costs. Orders justify the added delay; page-view logs do not.
5. **How do two users edit the same record in two regions?** Give each record a home region that accepts its writes, or merge changes with explicit rules.
6. **Is eventual consistency just "wrong for a bit"?** It also permits seeing changes in odd orders. Add promises such as read-your-writes where users would notice.
