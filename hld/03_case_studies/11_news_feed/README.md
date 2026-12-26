# System Design: News Feed (Twitter / Instagram Home Timeline)
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Design a home timeline feed for 100 million daily active users who follow accounts and publish posts."

## Try it first (45 min)
1. Compare fan-out-on-write (push) vs. fan-out-on-read (pull). When does each break?
2. How does a hybrid model handle celebrities with 50M followers?
3. Why does `OFFSET` pagination break on a live feed, and how do cursors fix it?
4. What happens when a user unfollows someone or deletes a post?

Then compare with [design.md](./design.md).
