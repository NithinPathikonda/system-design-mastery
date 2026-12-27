---
type: operations
title: Checks and hooks
description: What runs on commit, on push and on GitHub, and what makes each check fail.
tags: [checks, pre-commit, ruff, ci]
verified:
  - by: openwiki/0.11.0
    at: 2026-12-27T18:28:04.842Z
sources:
  - id: openwiki-source-e05e3253cc972e8bd548b5cf
    resource: repo://.github/workflows/check.yml
  - id: openwiki-source-4d1645cb6317345817452838
    resource: repo://.pre-commit-config.yaml
  - id: openwiki-source-66c6b4ed1002f7045a480f19
    resource: repo://tools/check.py
generated: { by: "claude-code", at: "2026-12-27T18:28:04.842Z" }
---
# Checks and hooks

## What runs when

| When | What runs |
|---|---|
| `git commit` | `ruff` and small file checks, such as YAML, large files and private keys |
| `git push` | `python3 tools/check.py --strict` |
| Pull request, and every change of `main` | Both, on GitHub |

The setup commands are in the [README](../../README.md#checks-before-every-commit). The push check needs `python3` to be Python 3.15.

## What the repo checker looks at

| Check | Fails when |
|---|---|
| Python | A file in `lld/`, `ai_ml/lld/` or `hld/` ends with an error or needs more than 90 seconds |
| Links | A relative link points to a missing file |
| Copied text | The same long line is on two concept pages |
| Concept pages | A required section is missing, or there are fewer than 5 questions |
| Designs | A numbered section, the failure table, the diagram or the fourth deep dive is missing |
| Follow-ups | A coding problem has fewer than 4 answered follow-up questions |
| The idea | The section is missing, or its five labels are wrong |
| Diagrams | A coding diagram names something that `solution.py` does not have |

Without `--strict`, missing parts on concept pages and a missing idea are only reported. Everything else always fails.

Your own practice files are safe: the checker does not run a file called `my_solution.py`.

## Ruff

The rules are in `ruff.toml`. They cover unused imports, likely bugs, import order and old typing style. Each rule that is switched off has its reason next to it. The repo does not use `ruff format`.

## When a check fails

Fix the page or the code. Do not weaken the check, and do not skip a hook with `--no-verify`.
