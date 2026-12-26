# System Design: Distributed ML Training Platform
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "500 ML engineers share 2,000 GPUs for jobs from 1 to 512 GPUs."

## Try it first (45 min)
1. At 512 GPUs, how often does something fail, and how often should you checkpoint?
2. Two jobs each hold half the GPUs they need. How do you prevent this?
3. GPU utilization is 40%. How do you find out why?
4. When should a research job be preempted?

## Starting numbers
- ~3,000 jobs/day; the largest runs last two weeks
- Checkpoint size up to ~1 TB

## Deep dives `design.md` must cover
- Gang scheduling: a job starts with all its GPUs or none, and why partial starts deadlock
- Quotas, fair sharing, preemption and fragmentation
- Data, tensor and pipeline parallelism, and when to use each
- Checkpoint interval as a trade-off between overhead and lost work
- Input pipeline: keeping GPUs fed
- Reproducibility: code, data, config and environment

## Solution
Compare your design with [design.md](./design.md). Related LLD: [ML Pipeline DAG Runner](../../lld/07_ml_pipeline_dag/README.md), [Model Registry & Canary](../../lld/06_model_registry/README.md).
