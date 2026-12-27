# Incidents, Privacy and Cost

## In one minute
Senior engineers own a system after launch. That means three habits: **handle incidents** calmly (stop the harm first, find the cause second), **treat personal data as a duty** (collect little, protect it, really delete it), and **know what the design costs** and which part drives the bill.

## How it works
### Incidents
| Step | Do | Avoid |
|---|---|---|
| 1. Detect | Alert on what users feel | Waiting for a customer to report it |
| 2. Declare | Name one incident lead, open one channel | Ten people debugging separately |
| 3. Reduce harm | Roll back, switch off the feature, move traffic, shed load | Searching for the root cause first |
| 4. Communicate | Regular short updates: impact, action, next update time | Guessing the cause in public |
| 5. Recover | Check user-facing metrics, clear backlogs slowly | Declaring victory when the alert stops |
| 6. Learn | Blameless review with owned, dated actions | "Be more careful next time" |

A useful **review document** has: impact, timeline, how it was detected, contributing causes, what went well, and actions that would *prevent*, *detect sooner* or *limit* the next one.

### Personal data
1. **Collect less.** Data you never stored cannot leak.
2. **Map it.** Know every place it goes: database, cache, search index, logs, analytics, backups, other companies.
3. **Limit it.** Encrypt it, restrict access by role, log who reads it, and set how long you keep it.
4. **Delete it everywhere.** A deletion request is a workflow:

```mermaid
flowchart LR
    R[Deletion request] --> V[Verify the person]
    V --> H{Must some data be kept by law?}
    H -->|yes| K[Keep only that part, restrict access]
    H -->|no| D[Publish a delete event]
    K --> D
    D --> S[Each system deletes and confirms]
    S --> C{All confirmed?}
    C -->|no| X[Retry, then alert a person]
    X --> S
    C -->|yes| P[Record proof without personal data]
```

Backups are often not editable. Common answers: let them expire on a fixed schedule and re-apply deletions after any restore, or encrypt each person's data with its own key and destroy the key.

### Cost
Cost = **usage × unit price**. Find the largest term before optimising. *Example with assumed numbers*: 1,000 requests per second on average, 50 KB per response, 2 KB of logs per request, 30 days.
- Data out: 1,000 × 50 KB × 2,592,000 s = 129.6 TB. *At an assumed 0.05 per GB*, that is 129,600 × 0.05 = 6,480 a month.
- Logs: 1,000 × 2 KB × 2,592,000 s = 5.2 TB a month.

So a CDN or smaller responses would matter more here than saving one server. Report **cost per order** or **per user** as well as the total: a growing bill can be healthy if the unit cost falls.

## Use cases
| Case | What to do first | Why |
|---|---|---|
| Errors jump right after a release | Roll back | The change is the likely cause, and rollback is quick |
| One customer's traffic overloads everyone | Limit that customer | Stops the harm while you investigate |
| User asks to delete an account with invoices | Delete the profile, keep only legally needed records | Tax or accounting rules can require keeping some data |
| Storage bill grows every month | Set expiry and move old data to cheaper storage | Most data is rarely read once old |
| LLM feature costs too much | Measure tokens per task, then cache or use a smaller model | Tokens drive that bill, not servers |

## When not to use it
- **A full incident process** for a small bug with no user impact: open a normal ticket.
- **Rolling back** when the release changed data in a way old code cannot read. Switch the feature off or fix forward.
- **Deep cost work** on something small: engineer time costs money too.
- **Anonymisation as a promise**: removing names is often not enough, because other fields can still identify someone.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Roll back at once | Users recover quickly | Good changes in the release go too, and evidence can be lost, so save logs first if it is quick |
| Keep logs longer | Better investigations | Higher bill and more personal data at risk |
| One key per person | Deletion by destroying a key | Many keys to manage; losing one loses the data |
| Reserved capacity | Lower unit price | You pay even when usage drops |
| Spot machines | Cheap for batch work | Can be taken away at short notice |

## What goes wrong
- **Two people make conflicting fixes**. Fix: every change in an incident goes through the lead.
- **A review blames a person**, so people hide mistakes. Fix: ask why the system let one action cause this much harm.
- **Review actions never happen**. Fix: put them in the normal backlog with an owner and a date, and check them.
- **Deleted users come back** after a backup restore or a late event. Fix: keep a list of deleted ids, and apply it after restores and in consumers.
- **Real customer data in a test system**. Fix: use generated data.
- **Surprise bill** from a retry loop or a forgotten test cluster. Fix: budgets with alerts, owner tags and automatic shutdown.

## Interview questions
1. **You are on call and checkout fails for 30% of users. Walk me through it.** Confirm the impact, declare it, name a lead, check what changed recently, and roll back or switch it off. Post updates. Look for the cause after users recover.
2. **Mitigation or root cause first?** Mitigation. You only need enough understanding to choose a safe action.
3. **What makes a good action item?** Specific, owned and dated, and it changes the system: "block deploys when canary errors exceed 1%", not "test more".
4. **How do you delete a user from 15 services?** One tracked workflow, an event to each service, a confirmation from each, retries, and an alert when one is late.
5. **What about personal data in backups and event logs?** Short retention plus re-applied deletions, or a key per person that you destroy. Better still, keep only an id in events.
6. **What does GDPR ask for that changes a design?** Among other things, a right to erasure (with exceptions), a purpose and a legal basis for processing, and reporting certain breaches to the authority within 72 hours where feasible. Ask a legal team for the real rules in each country.
7. **How would you cut this system's cost by 30%?** Break the bill down first and work on the largest part: idle capacity, data transfer, log volume, storage age. Check each saving against latency and reliability targets.

Related: [observability and SLOs](../16_observability_and_slo/README.md), [security](../17_security/README.md), [safe deployments](../19_multi_region_and_deploys/README.md).
