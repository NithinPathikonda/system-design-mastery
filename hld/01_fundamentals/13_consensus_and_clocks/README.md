# Consensus, Leader Election and Clocks

## In one minute
**Consensus** lets several servers agree on one value, or one order of events, even if some fail. It is how systems choose a single leader and keep critical settings safe. It needs a **majority**, so 5 servers survive 2 failures.

**Clocks** on different machines never match exactly. Do not use wall-clock time to decide which of two events came first when correctness depends on it.

**Picture it**: a committee of five that decides by majority. Any two groups of three share at least one member, and that member remembers what it already agreed to. So two different decisions can never both pass. And because three are enough, the committee can still work when two members are absent. For clocks, think of five wristwatches: they never show quite the same time, so "my watch said 12:01" does not prove who came first.

**Where the picture stops**: People argue and can lie. Raft and Paxos servers follow fixed voting rules, and they are safe only against servers that crash or are slow, not against servers that lie.

## How it works
**Raft in five steps**
1. Every server is a follower, a candidate or the leader. Time is divided into numbered **terms**.
2. A follower that hears nothing for a random time becomes a candidate and asks for votes.
3. A majority makes it leader. Each server votes once per term, so a term has at most one leader.
4. The leader adds each command to its log and copies it to followers.
5. An entry is **committed** once stored by a majority (for entries of the leader's current term). A server with a missing committed entry cannot win an election.

| Servers | Majority | Failures survived |
|---|---|---|
| 3 | 2 | 1 |
| 4 | 3 | 1 |
| 5 | 3 | 2 |

**Leases and fencing**: a leader may pause and not know it was replaced. Each new leader gets a higher number, and storage rejects lower ones. That number is a **fencing token**.

**Ways to order events**
| Tool | Tells you | Limit |
|---|---|---|
| Wall clock | Approximate time | Can jump backwards |
| Monotonic clock | Time passed on one machine | Meaningless between machines |
| Lamport clock | If A caused B, A's number is smaller | A smaller number does not prove A came first |
| Vector clock | Whether A came first, or both were independent | One counter per participant |
| Hybrid logical clock | Order that respects cause and stays near real time | Still not exact time |

## Use cases
| Case | Tool | Why |
|---|---|---|
| One active scheduler | Leader election through etcd or ZooKeeper | Do not write your own |
| Cluster settings | Consensus store | Small data that must be right |
| Detect conflicting offline edits | Vector clocks or versions | Shows which edits were independent |
| Measure how long a call took | Monotonic clock | Not affected by time corrections |

## When not to use it
- **Consensus for every user write in every region**: each waits for a majority. Use many small groups, or accept weaker consistency.
- **etcd or ZooKeeper as a general database**: they are made for small, critical data.
- **Your own implementation in production**: the edge cases are famous for being missed.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| 5 voters rather than 3 | Survives 2 failures | Each write waits for more servers |
| Short election timeout | Quick recovery | A brief delay triggers needless elections |
| Reading from any follower | Faster reads | May be old |

## What goes wrong
- **Majority lost**: the cluster stops accepting writes. That is by design; it prevents two truths.
- **Repeated elections** from slow disks or networks. Fix: fast disks, and timeouts well above normal round trips.
- **Two leaders for a moment**: the old one has not noticed. Fix: fencing tokens.
- **Last write wins with a fast clock**: one server's wrong time beats every later correct write.

## Interview questions
1. **Why is a majority enough?** Any two majorities share at least one server, so a new leader always meets someone who knows the committed data.
2. **5 servers split into 3 and 2. What happens?** The side with 3 continues. The side with 2 cannot commit anything.
3. **Why random election timeouts?** So that servers rarely become candidates together and split the votes.
4. **Do you need consensus to pick a leader for a nightly job?** Use a lock in an existing database or a managed service. Also make the job safe to run twice.
5. **Can you order events by timestamp?** Only if small mistakes are acceptable. Otherwise use a single sequencer per key, or logical clocks.
6. **Raft or Paxos?** Both solve the same problem. Raft was designed to be easier to understand, with a strong leader and a clear log.
