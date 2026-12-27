---
type: workflow
title: Adding or changing a topic
description: The steps and the required page parts for a new or changed topic.
tags: [contributing, quality, content]
verified:
  - by: openwiki/0.11.0
    at: 2026-12-27T18:28:04.842Z
sources:
  - id: openwiki-source-a428a3a19b9e26bb753d57fa
    resource: repo://MILESTONES.md
  - id: openwiki-source-66c6b4ed1002f7045a480f19
    resource: repo://tools/check.py
generated: { by: "claude-code", at: "2026-12-27T18:28:04.842Z" }
---
# Adding or changing a topic

The full standard is in [Milestones, section 3](../../MILESTONES.md#3-quality-standard-both-tools). This page is the short version.

## 1. Choose the page type and follow a good example

| Type | Required parts | Example |
|---|---|---|
| Concept page | In one minute, how it works, use cases, when not to use it, trade-offs, what goes wrong, 5 or more interview questions | [Distributed lock](../../hld/02_building_blocks/03_distributed_lock/README.md) |
| System design | The idea, sections 1 to 6, a key flow diagram, 4 or more deep dives, failure modes | [RAG platform](../../ai_ml/hld/01_rag_platform/design.md) |
| Coding problem | The idea, a class diagram, 4 or more follow-up questions with answers, `solution.py` with its own checks | [BookMyShow](../../lld/04_machine_coding/07_bookmyshow/README.md) |

"The idea" has five labels, always in this order: Hard part, Picture it, Key idea, Why the simple way fails, Remember.

## 2. Keep it correct

- Do not invent numbers or claims about companies.
- Write assumptions in *italics* and show the calculation.
- If you cannot confirm a claim, remove it or say that it is uncertain.
- When you fix a bug in code, add a check that would have found it.

## 3. Make it easy to find

Add the topic to the [README](../../README.md), the [study plan](../../STUDY_PLAN.md) and the `TOPICS_DATA` list in `index.html`. No check notices if you forget this step.

## 4. Check it

Run `python3 tools/check.py --strict`. See [checks and hooks](../operations/checks-and-hooks.md).
