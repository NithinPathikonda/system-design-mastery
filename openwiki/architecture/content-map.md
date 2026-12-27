---
type: architecture
title: Content map
description: How the folders, the page types and the progress tracker of this study repo fit together.
tags: [structure, navigation, tracker]
verified:
  - by: openwiki/0.11.0
    at: 2026-12-27T18:28:04.842Z
sources:
  - id: openwiki-source-f8d10828394c4129061d5b0e
    resource: repo://index.html
  - id: openwiki-source-23775c3de52f3ab95a13cb8b
    resource: repo://README.md
  - id: openwiki-source-66c6b4ed1002f7045a480f19
    resource: repo://tools/check.py
generated: { by: "claude-code", at: "2026-12-27T18:28:04.842Z" }
---
# Content map

## Folders

| Folder | What it holds |
|---|---|
| `lld/` | Low-level design: [OOP](../../lld/00_oop_foundations/README.md), [SOLID](../../lld/01_solid_principles/README.md), patterns, concurrency, [coding problems](../../lld/04_machine_coding/README.md), testing |
| `hld/` | High-level design: fundamentals, building blocks, [case studies](../../hld/03_case_studies/README.md) |
| `ai_ml/` | The same two parts for AI/ML systems. Start at the [track page](../../ai_ml/README.md) |
| `interview_kit/` | Practice: questions, drills, mock interviews, drawing guide, cheat sheets |
| `templates/` | Blank starting points for a [design](../../templates/hld_framework.md) and for code |
| `tools/` | The repo checker. See [checks and hooks](../operations/checks-and-hooks.md) |

## Three page types

The checker treats three kinds of page differently, by their place in the repo.

| Type | Where | Main parts |
|---|---|---|
| Concept page | Fundamentals, building blocks, SOLID, patterns, concurrency, testing, AI guides | Starts with "In one minute", ends with interview questions |
| System design | `design.md` in the case study and AI/ML design folders | "The idea", six numbered sections, a key flow diagram, a failure table |
| Coding problem | `README.md` next to `solution.py` | "The idea", a class diagram, follow-up questions with answers |

[Adding a topic](../workflows/adding-a-topic.md) lists the exact parts.

## Progress tracker

`index.html` is one file that works without a server or internet. The topics are a list called `TOPICS_DATA` inside that file. Progress is saved in the browser's `localStorage`, so another device does not see it. Use export and import to move it.
