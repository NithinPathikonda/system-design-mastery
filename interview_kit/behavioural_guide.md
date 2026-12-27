# Behavioural Interview Guide

For senior roles this can be a full round, and it can decide the level you are offered. Interviewers ask about **real events**, then dig until they know what *you* did. Prepare true stories. Never invent a story or a number: a few follow-up questions expose it.

## What they look for

| Area | Evidence at senior level |
|---|---|
| Ownership | You acted on a problem nobody had assigned to you |
| Technical judgement | You compared options and can say what you gave up |
| Influence | You changed minds without being the boss |
| Handling conflict | You understood the other side and settled it with facts |
| Learning from failure | A real mistake, your part in it, and what changed afterwards |
| Growing others | Someone does something better because of you |
| Dealing with unclear work | You turned a vague goal into a plan with checkpoints |

Every company words these differently. Read its published values and match your stories to them.

**If you have fewer years of experience**: do not inflate your title or your scope. A small project where you clearly led one decision is better than a large one where you followed. Ask the recruiter what level the role is and what scope they expect.

## The shape of an answer

| Part | Share of the time | Say |
|---|---|---|
| Situation | Short | Just enough to understand why it mattered |
| Task | Short | What you were responsible for |
| Action | **Most of it** | What **you** did, the options, and why you chose one |
| Result | Short | What changed, measured if you truly have the number |
| Learning | One or two sentences | What you do differently now |

Aim for about two to three minutes, then let them ask. Say "I" for your work and "we" for the team's.

**No number? Be honest and still specific**: "We did not measure it, but support stopped getting that ticket" is a good result if it is true.

## Weak and strong

The people and events here are **made up to show the style**. Do not reuse them.

> **Weak**: "We had performance problems, so we added caching and it got much faster. The team was happy."

> **Stronger**: "Our order page timed out at busy hours, and I owned that service. Traces showed most of the time went into one query that ran once per item. I saw two options: cache the page, or load all the items in one query. Caching was quicker to add, but customers could see an old order status, so I chose the query change. I wrote a test that counts queries, released it to a small share of traffic, and watched it for a day. The timeouts stopped. I had missed this in review months earlier, so I added the query-count check to our review list."

Why it works: a clear owner, real options, a reason, a safe release, and an honest mistake.

## Your story bank

Write eight stories. One story can answer several questions.

| # | Story | Also answers |
|---|---|---|
| 1 | The hardest technical problem you solved | Persistence, debugging |
| 2 | A design choice with real trade-offs | Judgement, unclear requirements |
| 3 | A disagreement with a teammate or manager | Influence, listening |
| 4 | A mistake or an outage you were part of | Honesty, learning |
| 5 | Something you improved without being asked | Ownership |
| 6 | Helping someone grow | Leadership |
| 7 | A deadline you could not meet with everything included | Priorities, saying no |
| 8 | Feedback that was hard to hear | Self-awareness |

Copy this for each one:

```text
Title:
Situation (2 sentences):
My responsibility:
Options I considered:
What I did, step by step:
Result, and how I know:
What I would do differently:
Hardest follow-up question, and my answer:
```

Do not share confidential details: change customer names and leave out private figures.

## Common questions and what they are really asking

| Question | They want to know | Common mistake |
|---|---|---|
| Tell me about yourself | Can you be brief and relevant? | Reading your whole CV |
| Tell me about a conflict | Do you respect people you disagree with? | Making the other person the villain |
| When were you wrong? | Can you admit it and change? | A fake weakness such as "I work too hard" |
| How did you convince others? | Evidence, or stubbornness? | "I escalated to my manager" as the first step |
| When did you say no? | Do you protect what matters? | Saying no without offering an option |
| Your proudest project | Scope, depth, and your part in it | Only describing what the team built |
| Why leave? Why us? | Do you know what you want? | Complaining about your employer |

## Follow-ups to prepare for
1. **What exactly did you do, and what did others do?** Name both. Giving credit makes you more believable.
2. **What other options did you have?** Give at least one that was reasonable, and why you rejected it.
3. **How do you know it worked?** A metric, a comparison before and after, or what people stopped complaining about.
4. **What would the other person say about it?** Give their view fairly.
5. **What would you do differently today?** Always have a real answer.
6. **Why did it take so long?** Explain the constraint without blaming.

## Questions to ask them
- What would a great first six months in this role look like?
- How are technical disagreements settled here?
- What was the last serious incident, and what changed after it?
- What separates a senior engineer from the next level on this team?

## Practice plan
1. Write one story a week, in your own words.
2. Say it out loud, record it on your phone, and listen for "we" where you mean "I".
3. Ask Claude: *"Act as a senior interviewer. Ask me one behavioural question, then three hard follow-ups. Tell me where I was vague."*
4. Score each answer 1 to 4 on: clear situation, my own actions, reasons and trade-offs, honest result, learning.

Design rounds are in the [mock interviews](./mock_interviews.md).
