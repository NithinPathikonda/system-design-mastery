# Stream and Batch Processing

## In one minute
**Batch** processes a complete set of data at intervals: simple and efficient, but results are late. **Stream** processes each event as it arrives: fast results, but you must handle late and repeated data. Choose by asking how quickly someone acts on the result.

**Picture it**: your letters. With *batch* you empty the letterbox once a day and answer everything together. With *stream* you open the door for every letter as it comes. One trip a day is less work, but an urgent letter waits.

**Where the picture stops**: A letter written on Monday can arrive on Wednesday, and you simply answer it. A stream job that counts "letters written on Monday" must decide how long to wait before it announces the number, and what to do with those that come later.

## How it works
**Two kinds of time**: *event time* is when it happened; *processing time* is when you saw it. A phone that was offline can send events an hour late. Count by event time.

| Window | Meaning | Example |
|---|---|---|
| Tumbling | Fixed, no overlap | Orders per minute |
| Sliding | Fixed length, moves in small steps | Failed logins in the last 5 minutes |
| Session | Ends after a quiet gap | One visit to a site |

**Watermark**: the system's estimate that "events up to 12:05 have probably arrived". It decides when a window can close. Later events are dropped, sent aside, or used to correct the result.

**State and recovery**: a stream job keeps counters. It saves them with its input position in regular **checkpoints**, and after a crash continues from the last one.

**Exactly once**: input may be read again after a crash. The result is right if state and position are saved together, and the output is transactional or safe to repeat.

| Architecture | Idea | Problem |
|---|---|---|
| Lambda | A stream path for speed plus a batch path for accuracy | The same logic written twice |
| Kappa | Only a stream; replay the log to recompute | Needs long history and enough capacity for replay |

## Use cases
| Case | Choice | Why |
|---|---|---|
| Card fraud | Stream | A late answer is useless |
| Monthly invoices | Batch | Needs complete data; nobody waits for seconds |
| Live dashboard | Stream, 1-minute windows | People act on it now |
| Training data for a model | Batch | Large joins over history |
| Ad clicks | Stream for the dashboard, batch for the final bill | Fast and correct are both needed |

## When not to use it
- **Streaming for a daily report**: more to operate, with no benefit.
- **Batch when the user is waiting** or money is being lost by the minute.
- **A separate engine for small jobs**: a scheduled SQL query is often enough.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Short wait for late data | Fast results | More corrections |
| Long wait | More complete | Slower, more state in memory |
| Frequent checkpoints | Little to redo after a crash | Constant overhead |

## What goes wrong
- **One key gets most events**. Fix: count in parts first, then combine.
- **State grows forever**. Fix: set an expiry for old keys.
- **Consumer falls behind**. Fix: watch the lag, add partitions and workers, and keep enough log history to catch up.
- **A daily job run twice doubles the numbers**. Fix: replace the whole day's output instead of adding to it.
- **One quiet input holds back the watermark** and no window closes. Fix: mark idle inputs so they are ignored.

## Interview questions
1. **Why not use processing time?** A delay or a replay would move events into the wrong window. Event time gives the same result each time.
2. **What does a watermark promise?** Nothing certain. It is an estimate, so you need a rule for events that arrive after it.
3. **How do you count unique visitors per hour at large scale?** HyperLogLog per hour. It is approximate, small, and hours can be merged.
4. **How do you make a batch job safe to run again?** Fixed input for each run, and output that replaces the same partition.
5. **How do you fix a bug in last week's stream results?** Replay last week's log through the corrected job into a new table, compare, then switch.
6. **How much lag is acceptable?** Compare it with how long the log is kept. If lag reaches that limit, data is lost.
