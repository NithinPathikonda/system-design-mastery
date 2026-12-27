# System Design: Online Code Judge (LeetCode / Codeforces)
**Difficulty**: `SDE-III`

## Prompt
> "Design an online code execution and judging platform supporting 2 million daily practice submissions and 100,000-participant live coding contests with safe untrusted-code isolation, accurate verdicts, and real-time leaderboards."

## Try it first (45 min)
1. Why is running user code in a plain Docker container unsafe, and how do you isolate hostile submissions (fork bombs, syscalls, memory exhaustion, compiler bombs, network access)?
2. How do you measure execution time and memory deterministically so the same solution does not randomly flip between Accepted and Time Limit Exceeded?
3. How do you handle a ~24× submission burst during a weekly 100,000-user contest without letting practice traffic starve live contestants?
4. How do you deliver hidden test cases to judge workers quickly and update the live contest leaderboard reliably?

Then compare with [design.md](./design.md).
