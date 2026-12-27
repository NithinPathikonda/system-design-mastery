# System Design: Content Moderation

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
    participant Post as New Post
    participant Hash as Perceptual Hash Check
    participant Fast as Fast Classifier
    participant Deep as Multimodal Model
    participant Rev as Priority Review Queue

    Post->>Hash: POST /v1/moderate (normalize text + perceptual image hash)
    alt Known-bad illegal hash match
        Hash-->>Post: Block & report immediately (before publishing)
    else No hash match
        Hash->>Fast: Score against per-policy low/high thresholds
        alt Clearly safe (< low threshold)
            Fast-->>Post: Publish + write audit decision
        else Unsure or risky
            Fast->>Deep: Run stronger multimodal model
            alt Clear violation (> high threshold)
                Deep-->>Post: Auto-remove or limit + audit log (model_version, policy_version)
            else Unsure (between thresholds)
                Deep->>Rev: Enqueue by severity x expected_views x uncertainty (limit distribution)
                Rev-->>Post: Human decision (appeals also re-enter queue)
            else Model service unavailable
                Deep--xFast: Down -> hold high-risk content; publish low-risk with later review
            end
        end
    end
```

**Say while drawing:** "Perceptual hashes block known illegal content before it is ever published, while the fast-to-deep cascade with two per-policy thresholds keeps human review within our 2M-item daily capacity. Uncertain items are prioritized by `severity × expected views × uncertainty` and throttled in distribution while waiting."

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
