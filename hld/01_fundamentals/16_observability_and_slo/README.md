# Observability, SLOs and Alerting

## In one minute
Monitoring tells you *that* something is wrong. Observability helps you find out *why*, including for problems you did not expect. An **SLO** states how good is good enough, so you know when to stop shipping features and fix reliability.

## How it works
| Signal | Answers | Cost |
|---|---|---|
| Metrics | How many, how fast, since when? | Cheap, unless labels have too many values |
| Logs | What exactly happened? | Expensive in volume |
| Traces | Where did the time go across services? | Usually sampled |

Link them with one **trace id** passed through every call and written in every log line.

**What to measure**
- For a service (**RED**): Rate, Errors, Duration.
- For a resource such as CPU or a queue (**USE**): Utilization, Saturation, Errors.

**SLI, SLO, SLA**
- SLI, the measure: share of checkout requests that succeed in under 500 ms.
- SLO, the target: 99.9% over 30 days.
- SLA, the contract: a promise to customers with penalties, set looser than the SLO.

**Error budget**: 99.9% allows 0.1% failures. With 10M requests a month, that is 10,000. When it is used up, reliability work comes first.

**Burn rate alert**: a rate of 1 uses the budget exactly in 30 days. At 14.4, one hour uses 14.4 ÷ 720 = 2% of it. Wake someone for a fast burn; open a ticket for a slow one.

**Percentiles**: p99 = 800 ms means 1% of requests are slower. If a page makes 100 parallel calls that each have a 1% chance of being slow, about 63% of pages meet at least one (1 − 0.99¹⁰⁰).

## Use cases
| Case | Tool | Why |
|---|---|---|
| Is the release safe? | Metrics of new against old version | Automatic rollback |
| One customer has a problem | Logs by customer and trace id | Detail for a single case |
| Checkout is slow | Trace | Shows which of 12 services is slow |
| Kafka consumer health | Lag metric | Shows trouble before users notice |

## When not to use it
- **Alerts on causes** such as high CPU, if users are fine. Alert on symptoms, and use causes to investigate.
- **100% as a target**: it stops all change, and users cannot notice the difference.
- **User id as a metric label**: millions of series can overwhelm the system. Put it in logs.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Log everything | Full detail | High cost, and private data at risk |
| Sample traces at the start | Cheap | May miss the rare failure |
| Sample traces after they finish | Keeps slow and failed ones | Must hold all traces for a while |

## What goes wrong
- **Too many alerts**, so people ignore them. Fix: every page must need a person now.
- **Averages hide pain**: average 100 ms, while some users wait 5 s. Fix: use percentiles.
- **Averaging p99 from ten servers**: the result is meaningless. Fix: combine histograms, then calculate.
- **Passwords or card numbers in logs**. Fix: remove sensitive fields in the logging library.
- **The monitoring system fails with the thing it monitors**. Fix: an outside check that runs elsewhere.

## Interview questions
1. **What would you monitor in a payment service?** Success rate, latency percentiles, errors per provider, and the count of payments that differ in reconciliation.
2. **How do you choose an SLO?** Start from what users notice and what you achieve today, then agree on it with the product team.
3. **How do you debug a latency spike?** Check when it began and what changed, narrow by region, version and endpoint, open slow traces, then read those logs.
4. **Why should the SLA be looser than the SLO?** You want an internal warning before you break a contract.
5. **Metrics or logs for "errors per minute"?** Metrics: cheap and quick to query. Use logs to see the details behind them.
6. **The error budget is gone in week two. What happens?** Pause risky releases, fix the largest causes, and review whether the target is right.
