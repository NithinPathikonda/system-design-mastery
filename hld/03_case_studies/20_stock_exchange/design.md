# System Design: Electronic Stock Exchange & Matching Engine

## The idea
- **Hard part**: matching 50,000 orders per second for one stock, each in under 1 ms, in strict order, and losing nothing in a crash.
- **Picture it**: two equal calculators that read the same numbered paper tape. One is in use, and the other works along beside it. Neither looks at a clock or asks anybody. If the first one breaks, the second already has the same result.
- **Key idea**: a *sequencer* gives every order a number (`seq_id`) and copies it to other machines. *One thread* then matches the orders in memory, in that order. A second machine reads the same list and is always ready to take over.
- **Why the simple way fails**: save every match in an SQL database. At *2–5 ms* each, that is only 200 to 500 orders per second, at least 100 times too slow. Many threads with locks do not help: the order would change from run to run, and a replay would give another result.
- **Remember**: "Number the orders first, match them in memory with one thread, and let a second machine follow the same list."

---

## 1. Requirements & Scope
- **Functional**: submit `LIMIT` and `MARKET` buy/sell orders (with `GTC`/`IOC`/`FOK` time-in-force), cancel/modify resting orders, match with strict **price-time priority**, send private execution reports (acks/fills/rejects) to submitting brokers, publish public Level 1/Level 2 market data feeds.
- **Non-functional**: matching latency P99 < 1 ms (matching core < *50 µs*); strictly deterministic replay (identical input log produces bit-for-bit identical fills); zero lost acknowledged orders or double fills; 99.99% availability during market hours.
- **Out of scope**: retail brokerage UI, T+1 post-trade clearing house settlement (DTCC/NSCC), options Greeks/margin engines.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Market hours/day | *6.5 hours × 3,600 s* | 23,400 s/day |
| Order messages | *1B/day* (new/cancel/modify) ÷ 23,400 s | ~42,700/s avg, ~500,000/s peak (*market open/close*) |
| Single hot symbol peak | *~10% of peak traffic* on flagship ETF/stock | ~50,000 orders/s |
| Sequenced input journal | 1B/day × *64 B binary record* | 64 GB/day (~16.1 TB/year over *252 trading days*) |
| Active order books in RAM | *10M resting orders × 128 B* | ~1.28 GB RAM |

**Reading the numbers**: the entire working set of resting orders (~1.28 GB) fits easily in RAM, and 50,000 orders/s on one symbol is well within a single CPU core (~20 µs budget per order). The core problem is **determinism, tail latency, and active-passive failover**—not horizontal storage size.

---

## 3. API Contracts & Data Schema
- Broker Gateway (FIX / binary TCP session):
  - `NewOrder {client_order_id, broker_id, symbol, side, order_type, price_ticks, qty, tif}`
  - `CancelOrder {client_order_id, orig_client_order_id, broker_id, symbol}`
  - `ExecReport {seq_id, exec_id, client_order_id, status: NEW|PARTIAL|FILLED|CANCELLED|REJECTED, fill_price_ticks, fill_qty, leaves_qty}`
- Market Data Feed (UDP multicast + TCP gap-recovery server): `L2Delta {seq_id, symbol, side, price_ticks, delta_qty}`

```text
-- All prices are integer ticks (e.g., 1 tick = $0.0001) — never floating-point!
-- Sequenced Input Log (append-only, replicated via Raft / Aeron Cluster before matching)
SequencedEvent(seq_id UINT64 PK, recv_ts_ns UINT64, broker_id UINT32,
               client_order_id UINT64, msg_type UINT8, symbol_id UINT32,
               price_ticks INT64, qty UINT64)

-- In-Memory Order Book per Symbol:
--   bids: sorted price levels descending (array/B-tree of PriceLevel)
--   asks: sorted price levels ascending
--   PriceLevel: doubly-linked FIFO list of Order nodes + aggregate level_qty
--   order_index: flat hash map[order_id -> *Order] for O(1) cancel/modify
--   dedup_index: map[(broker_id, client_order_id) -> order_id] for idempotent retries
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Brokers[Broker Clients: FIX / Binary TCP] --> GW[Order Gateway: Auth, Rate Limit, Pre-Trade Risk]
    GW --> Seq[Replicated Sequencer / Aeron Cluster: assigns monotonic seq_id]
    Seq --> ME_P[Primary Matching Engine: partitioned by symbol, single-threaded]
    Seq --> ME_S[Hot Standby Matching Engine: deterministic replay]
    ME_P --> ExecOut[Execution Report Sequencer]
    ExecOut --> GW
    ExecOut --> Ledger[(Post-Trade Clearing & Audit DB)]
    ME_P --> MD[Market Data Publisher: L1 / L2 / Candlesticks]
    MD -->|UDP Multicast + TCP Replay| Brokers
```

### Key flow
```mermaid
sequenceDiagram
    participant Br as Broker client
    participant GW as Order gateway
    participant Seq as Replicated sequencer
    participant ME as Primary engine
    participant SB as Hot standby engine
    participant MD as Market data publisher
    Br->>GW: NewOrder (client_order_id, price_ticks, qty)
    Note over GW: rate limit, credit and position limits, price collar
    alt fails a risk check
        GW-->>Br: ExecReport REJECTED
    else passes
        GW->>Seq: append the order
        Note over Seq: assign seq_id, copy to a quorum
        Seq->>ME: event seq_id
        Seq->>SB: the same event seq_id
        Note over ME,SB: same events, same book. Only the primary sends output
        alt primary is healthy
            ME-->>GW: ExecReport (exec_id, fill_qty)
            GW-->>Br: ExecReport
            ME--)MD: book change, published by UDP multicast
        else primary crashes
            Note over SB: takes over under a new epoch
            SB-->>GW: resend from the last acknowledged report
            GW-->>Br: ExecReport (broker drops a repeated exec_id)
        end
    end
```

**Say while drawing:** Risk checks stop bad orders before the sequencer. After that, both engines read the same ordered events with one thread, no clock and no database, so the standby already holds the same book when the primary dies. It cannot know which reports arrived, so it resends and brokers drop repeats by `exec_id`.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Single-threaded deterministic matching engine (no locks, no DB on hot path)
Partition symbols across matching engines (e.g., *16–64 symbol partitions*, isolating top symbols like SPY onto dedicated cores). Within each partition, a **single thread pinned to an isolated CPU core** consumes strictly ordered events from the `Sequencer` ring buffer:
- **Zero locks, zero context switches, zero network/DB calls, zero GC pauses** (written in C++/Rust/low-GC Java with pre-allocated object pools).
- **Strict determinism**: the matching core never reads wall-clock time (`time.now()`) or random numbers; timestamps come solely from the `Sequencer` event header. Any replica reading the exact same `SequencedEvent` stream produces the **exact same order book and fills**.

### Order book data structures (`O(1)` cancel, FIFO price-time priority)
A limit order book maintains two sides (`bids` descending, `asks` ascending):
- Each active `price_ticks` level points to a **doubly-linked list** of resting orders (oldest at head, newest at tail -> `O(1)` enqueue on add, `O(1)` dequeue on fill).
- A flat open-addressed hash map `order_index[order_id -> *Order]` gives **`O(1)` cancel** by unlinking the node directly from its `PriceLevel` doubly-linked list (and removing the price level if `level_qty == 0`).
- Best bid/ask sits in a cached pointer (or compact sorted array / B-tree over active price levels, since active levels per symbol typically number only hundreds to a few thousand), giving `O(1)` best-price access.
- Integer `price_ticks` (e.g., *\$0.0001* increments) eliminates floating-point rounding discrepancies on partial fills.

### Pre-trade risk checks, idempotency, and disconnect protection
- **Pre-trade risk** runs in `Order Gateway` (or an inline risk stage before matching): validates broker credit/position limits, price collars ("fat-finger" checks rejecting orders >*10%* away from reference price), and per-broker message rate limits.
- **Idempotency**: `(broker_id, client_order_id)` is unique per session/day. If a broker reconnects and resends an unacknowledged `NewOrder`, the gateway/engine recognizes the duplicate `(broker_id, client_order_id)` and returns the prior `ExecReport` instead of double-entering the order.
- **Cancel-on-disconnect**: brokers can opt into automatic cancellation of all their resting orders if their TCP session drops, preventing stale quotes from getting picked off during a network outage.

### Active-passive state machine replication & zero-loss failover
Instead of writing every match synchronously to a relational database (which would add 2–5 ms per order), use **state-machine replication**:
1. `Sequencer` assigns a monotonic `seq_id` and replicates each incoming binary event to a quorum (e.g., 3-node Raft / Aeron Cluster over RDMA/low-latency Ethernet) in *< 200 µs*.
2. Both `Primary` and `Hot Standby` matching engines consume the exact same replicated stream and update their identical in-memory order books in parallel; only `Primary` emits outbound `ExecReport` and market data (fenced by Raft leader term/epoch).
3. If `Primary` crashes, `Hot Standby` is already caught up to the latest `seq_id` and takes over in *milliseconds* without rebuilding from disk, while periodic in-memory snapshots + sequenced logs bound cold-start recovery time.

### Market data fan-out without slowing matching
Never push market data directly to thousands of TCP clients from the matching thread. The matching engine appends compact binary deltas into a lock-free outbound ring buffer; a separate `Market Data Publisher` formats L1/L2 deltas with monotonic sequence numbers and broadcasts via **UDP multicast** inside the colocation datacenter, paired with a separate **TCP snapshot & gap-replay service** so any subscriber that drops a UDP packet can recover missing `seq_id`s without affecting other participants.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Primary matching engine crashes | Hot standby (already replaying the same `Sequencer` log) takes leadership via fenced epoch and resumes from exact `seq_id` with zero lost fills. It cannot know which reports reached brokers, so it resends from the last acknowledged one; brokers drop repeats by `exec_id` |
| Broker gateway crashes mid-session | Broker reconnects to standby gateway; cancel-on-disconnect cancels resting orders if enabled; resends use `(broker_id, client_order_id)` for dedup |
| Sequencer follower lags or dies | 3-node quorum tolerates 1 node failure with zero downtime; lagging follower catches up from replicated log |
| UDP market data packet dropped | Subscriber detects gap in `seq_id`, requests missing range from TCP replay server (or full L2 snapshot if gap is large) |
| Runaway algo floods one symbol | Per-broker rate limits + fat-finger price collars reject orders at `Order Gateway` before reaching `Sequencer` |

---

## 6. Interview Checklist
- [ ] Market-hours QPS, hot-symbol peak, binary journal size, and RAM working set arithmetic shown
- [ ] Single-threaded deterministic matching per symbol partition (no locks, no wall clock, no DB on hot path)
- [ ] Doubly-linked FIFO price levels + hash map `order_index` give `O(1)` cancel and strict price-time priority
- [ ] Integer `price_ticks`, pre-trade risk collars, `(broker_id, client_order_id)` idempotency, and cancel-on-disconnect
- [ ] Replicated `Sequencer` + hot standby state-machine replication for sub-second zero-loss failover
- [ ] Decoupled UDP multicast + TCP gap-replay market data fan-out
