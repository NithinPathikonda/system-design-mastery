# Mock Interviews

Time yourself. Speak out loud; record it if you can. Do not open the solution until time is up.

**On a phone:** practise the talking parts (requirements, model, trade-offs) there, and type code when you have a keyboard. Real coding rounds need typing practice.

## Run it with Claude
Paste this and fill in the blanks:

> Interview me for an SDE-III role. Round: [LLD / HLD / AI-ML design]. Topic: [name]. Ask one question at a time and wait for my answer. Do not give hints unless I ask. Change one requirement half way. At the end, score me with the sheet in interview_kit/mock_interviews.md and give three things to fix.

## LLD script (90 minutes)

| Minutes | Interviewer | You |
|---|---|---|
| 0–10 | States the problem in two lines | Ask questions, fix the scope |
| 10–25 | "Show me your design" | Classes, diagram, interfaces |
| 25–65 | Mostly watches | Code the main flow |
| 65–75 | "Two users do this at once" | Explain and fix thread safety |
| 75–85 | Adds a requirement | Extend without rewriting |
| 85–90 | "What would you improve?" | Name real limits of your code |

Problems: [Parking Lot](../lld/04_machine_coding/01_parking_lot/README.md), [Splitwise](../lld/04_machine_coding/02_splitwise/README.md), [BookMyShow](../lld/04_machine_coding/07_bookmyshow/README.md), [Meeting Scheduler](../lld/04_machine_coding/19_meeting_scheduler/README.md), [Digital Wallet](../lld/04_machine_coding/22_digital_wallet/README.md), [ATM](../lld/04_machine_coding/25_atm/README.md).

## HLD script (45 minutes)

| Minutes | Interviewer | You |
|---|---|---|
| 0–7 | States the problem | Functional and non-functional requirements |
| 7–12 | "How big?" | Estimates with stated assumptions |
| 12–17 | "What is the API?" | API and data model |
| 17–25 | "Draw it" | Main diagram, walk one write and one read |
| 25–40 | "Go deeper here" | Two deep dives with trade-offs |
| 40–45 | "What fails?" | Failures, monitoring |

Problems: [TinyURL](../hld/03_case_studies/01_tinyurl/README.md), [WhatsApp](../hld/03_case_studies/03_whatsapp/README.md), [Payments](../hld/03_case_studies/06_payment_gateway/README.md), [News Feed](../hld/03_case_studies/11_news_feed/README.md), [Notifications](../hld/03_case_studies/13_notification_system/README.md), [Job Scheduler](../hld/03_case_studies/16_job_scheduler/README.md). Use the [HLD framework](../templates/hld_framework.md).

## AI/ML design script (45 minutes)

| Minutes | Interviewer | You |
|---|---|---|
| 0–7 | States the problem | Users, goal, the cost of a wrong answer |
| 7–12 | "How do you measure success?" | Product metric and model metric |
| 12–22 | "Where does data come from?" | Data, labels, or retrieval sources and permissions |
| 22–32 | "Draw it" | Offline and online paths |
| 32–40 | "How do you know it works?" | Evaluation, rollout, monitoring |
| 40–45 | "What can go wrong?" | Drift, abuse, latency, cost, fallback |

Problems: [RAG](../ai_ml/hld/01_rag_platform/README.md), [Recommendations](../ai_ml/hld/03_recommendation_system/README.md), [Fraud](../ai_ml/hld/05_fraud_detection/README.md), [Chat Assistant](../ai_ml/hld/07_chat_assistant/README.md), [Content Moderation](../ai_ml/hld/10_content_moderation/README.md).

## Drawing drills

Use paper or a drawing app. Set the timer, draw from memory while talking, then compare. Read the [drawing guide](./drawing_guide.md) first.

| Minutes | Draw | Your drawing must show |
|---|---|---|
| 5 | [Class diagram of Parking Lot](../lld/04_machine_coding/01_parking_lot/README.md) | Rules that can change are interfaces |
| 5 | [States of a BookMyShow booking](../lld/04_machine_coding/07_bookmyshow/README.md) | A state for "payment unknown" |
| 5 | [Payment flow of BookMyShow](../lld/04_machine_coding/07_bookmyshow/README.md) | Paid, declined, and no answer |
| 5 | [States of a food order](../lld/04_machine_coding/20_food_delivery/README.md) | Cancelling and refunds |
| 7 | [Withdrawing cash from an ATM](../lld/04_machine_coding/25_atm/README.md) | The dispenser jams after the debit |
| 5 | [LRU cache: classes and `put`](../lld/04_machine_coding/04_lru_lfu_cache/README.md) | Map and list updated together |
| 8 | [TinyURL architecture](../hld/03_case_studies/01_tinyurl/design.md) | Read path and write path |
| 8 | [WhatsApp architecture](../hld/03_case_studies/03_whatsapp/design.md) | What happens when the receiver is offline |
| 8 | [Payment gateway architecture](../hld/03_case_studies/06_payment_gateway/design.md) | Reconciliation |
| 8 | [RAG platform architecture](../ai_ml/hld/01_rag_platform/design.md) | Offline and online paths |

After each drill, check:
- Could someone follow it without you?
- Does every arrow have a direction and a meaning?
- Is there at least one failure on it?
- Did you talk the whole time?

You can also send Claude a photo and ask: "Review this drawing as an SDE-III interviewer. What is missing or wrong?"

## Scoring sheet

Score each line 1 to 4. **1** missed it. **2** did it with much help. **3** did it well alone. **4** did it well and saw a trade-off or failure first.

| LLD | HLD | AI/ML design |
|---|---|---|
| Requirements and scope | Requirements and scope | Goal and success metrics |
| Class responsibilities | Estimates that drive choices | Data, labels or sources |
| Working main flow | API and data model | Offline and online design |
| Errors and edge cases | End-to-end design | Evaluation and rollout |
| Thread safety | Deep dives and trade-offs | Safety, privacy, abuse |
| Easy to extend | Failures and monitoring | Failures, latency and cost |
| Communication | Communication | Communication |

Total out of 28. As a personal target, not a company rule: 22 or more with no 1s before moving on. Retry weak topics after a week.

## Behavioural round
Prepare six true stories from your own work: a hard bug, a design choice you made, a disagreement, a failure, helping someone, and delivering under a deadline. For each: situation, your task, what **you** did, result, what you learned. Never invent numbers.
