# System Design: Multi-Channel Notification System
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Design a notification platform sending 75 million daily push, email, and SMS messages with priority lanes, user preferences, and provider failover."

## Try it first (45 min)
1. Why must OTP / fraud alerts never share a queue with promotional campaigns?
2. How do you guarantee a user does not receive the same SMS twice when a worker or provider times out?
3. How do you enforce user opt-outs, quiet hours, and per-user frequency caps?
4. What happens when your primary SMS provider goes down mid-burst?

Then compare with [design.md](./design.md).
