# System Design: Content Moderation

## The idea
- **Hard part**: catching harmful content among 500M daily posts—blocking known illegal material before publishing—when human reviewers can check only 2M items/day.
- **Picture it**: airport baggage screening. Automated X-ray belts wave clearly safe bags through and stop banned items immediately; only uncertain bags go to the hand-search lane, ordered by risk so inspectors are never flooded.
- **Key idea**: *perceptual hash block plus a two-threshold model cascade*. Block known illegal hashes pre-publish, run a fast classifier then a stronger multimodal model with separate high/low thresholds per policy, and queue only uncertain cases by `severity × expected views × uncertainty`.
- **Why the simple way fails**: one classifier with a *1%* false-positive rate on 497.5M clean posts plus 2.5M bad posts sends ~7.5M items/day to humans—nearly 4× above their 2M/day limit. Running heavy models on all 17,000 peak posts/s costs too much.
- **Remember**: "Block known hashes first, cascade fast-to-deep models with two per-policy thresholds, prioritize human review, and measure missed harm by random sampling."

---

## 1. Requirements & Scope
- **Functional**: check text and images against policy; remove, limit, label or send to review; appeals; audit trail.
- **Non-functional**: known illegal material blocked **before** publishing; most decisions in seconds; consistent with written policy.
- **Out of scope**: writing the policy, live video.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Posts | *500M/day* ÷ 86,400 | ~5,800/s avg, ~17,000/s peak |
| Bad posts | *0.5%* | 2.5M/day |
| False flags at *1% false positive rate* | 497.5M × 1% | ~5M/day |
| Human capacity | *5,000 reviewers × 400 items* | 2M/day |

**Reading the numbers**: false flags alone exceed what people can review. Thresholds, a cascade and priorities are essential.

---

## 3. API Contracts & Data Schema
- `POST /v1/moderate` `{content_id, type, payload_ref}` → `{action, policy, confidence}`
- `POST /v1/reports`, `POST /v1/appeals`

```sql
decisions(decision_id PK, content_id, policy, action, source, model_version, policy_version, created_at)
reviews(review_id PK, content_id, reviewer_id, outcome, created_at)
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    Post[New post] --> Hash[Known-bad hash match]
    Hash -->|match| Block[Block and report]
    Hash --> Cheap[Fast classifier]
    Cheap -->|clearly fine| Pub[Publish]
    Cheap -->|unsure or risky| Deep[Stronger multimodal model]
    Deep -->|clear violation| Act[Remove or limit]
    Deep -->|unsure| Q[Priority review queue] --> Act
    Rep[User reports] --> Q
    Act --> App[Appeals] --> Q
    Q --> Data[(Labels)] --> Train[Retraining]
```

### Key flow
```mermaid
sequenceDiagram
    actor P as New post
    participant H as Hash match
    participant F as Fast classifier
    participant D as Multimodal model
    participant R as Review queue
    P->>H: POST /v1/moderate (normalised text, perceptual image hash)
    alt matches known illegal content
        H-->>P: block and report, before publishing
    else no match
        H->>F: score each policy
        alt clearly fine (below the low threshold)
            F-->>P: publish
        else unsure or risky
            F->>D: run the stronger model
            alt clear violation (above the high threshold)
                D-->>P: remove or limit
            else still unsure
                D->>R: queue by severity x expected views x uncertainty
                Note over P,R: reduce distribution while it waits
                R-->>P: human decision (appeals come back here)
            else model does not answer
                D--xF: down
                F-->>P: hold high-risk, publish low-risk and review later
            end
        end
    end
    Note over P,R: every decision is stored with model_version and policy_version
```

**Say while drawing:** Perceptual hashes block known illegal content before it is ever published, while the fast-to-deep cascade with two per-policy thresholds helps keep human review within our 2M-item daily capacity. Uncertain items are prioritized by `severity × expected views × uncertainty` and throttled in distribution while waiting.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Cascade and thresholds
Use two thresholds per policy: above the high one act automatically, below the low one publish, in between review. Set them separately for each policy, since wrongly removing and wrongly keeping cost differently.

### Before or after publishing
Block first for the most severe categories. For the rest, publish and check quickly, and reduce distribution while unsure.

### Review queue
Order by `severity × expected views × uncertainty`. Give reviewers context, rotate away from disturbing material, and have some items judged twice to measure agreement.

### Adversaries
People add spaces, swap letters or edit images. Normalize text, use **perceptual** hashes that survive small edits, watch account behaviour, and retrain often.

### Measuring
Estimate how much harm remains by labelling a **random sample** of all posts, not only flagged ones. Track precision per policy, appeal overturn rate, and results per language.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Model service down | Hold high-risk content; publish low-risk with later review |
| Viral harmful post | Fast lane by views; hash it to catch copies |
| Policy changes | Version it; re-check affected content |
| Queue overflow | Raise automatic thresholds only for low-harm policies |

---

## 6. Interview Checklist
- [ ] Base rate and reviewer capacity calculated
- [ ] Cascade with two thresholds
- [ ] Appeals and audit
- [ ] Random sampling to estimate missed harm
- [ ] Per-language quality
