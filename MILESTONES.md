# 🎯 Milestones: Complete LLD, HLD and AI/ML Coverage

**Goal**: cover every topic that commonly comes up in LLD, HLD and AI/ML design interviews, with real use cases and answers checked for accuracy.
**Time**: 2 days. **Rule**: correct beats fast. If time runs out, P2 topics move to later; checks are never skipped.

No repo can promise that every possible question is covered. The aim is that you know every core idea well enough to reason through a question you have not seen.

---

## 1. What the audit found

| Area | State | Action |
|---|---|---|
| Machine coding 01–15, AI/ML track | Good | Keep, extend |
| HLD fundamentals 01–04 | Outlines under 90 words, with the same 3 questions copied into each | Rewrite |
| HLD building blocks 01–05 | Outlines under 70 words, with the same failure list copied into each | Rewrite |
| HLD case studies 01–10 | Most have placeholder requirements and thin deep dives | Rewrite |
| SOLID, patterns, concurrency pages | Code is good, pages are under 100 words | Expand |
| Common topics missing | Consensus, sagas, resilience, security, observability, news feed, typeahead and more | Add |

**Wrong or misleading statements to fix first**
1. Kafka: says failover does not lose *uncommitted* data. The guarantee covers *committed* data.
2. Kafka: says sequential disk writes are as fast as RAM. They are much faster than random writes, not equal to RAM.
3. Flash sale: calls the stock race "dirty reads". It is a lost update. The README also says 1,000 items while the design says 10,000.
4. Google Docs: promises under 50 ms sync worldwide. Long-distance network travel alone can exceed that.
5. OOP guide: `Money.amount` is a `float`. Money needs integers in the smallest unit, or `Decimal`.
6. Isolation levels: the table shows the SQL standard only. PostgreSQL and MySQL behave differently at Repeatable Read.
7. HTTP/2: lists server push as a feature without saying Chrome has turned it off.

---

## 2. Milestones

Priority: **P0** = asked very often, **P1** = common, **P2** = nice to have.

### Day 1

#### M0: Corrections and checker (Claude)
- [x] Fix the 7 statements above
- [x] `tools/check.py`: runs every Python file and finds broken links, missing sections and copied text

#### M1: Foundations (in parallel)
| Claude: HLD fundamentals | Antigravity: LLD patterns |
|---|---|
| [x] P0 Rewrite 01 CAP, 02 Sharding, 03 Caching, 04 Replication | [x] P0 Expand the 8 pattern pages, 5 SOLID pages and 3 concurrency pages |
| [x] P0 Expand 05 Networking, 06 Databases, 07 Load balancing | [x] P0 `09_singleton`, `10_command`, `11_template_method` |
| [x] P0 `08_estimation`, `09_api_design`, `10_sql_vs_nosql` | [x] P0 `12_proxy`, `13_composite` |
| [x] P0 `11_distributed_transactions` (2PC, saga, outbox) | [x] P1 `14_iterator`, `15_mediator`, `16_repository_unit_of_work` |
| [x] P0 `12_resilience` (timeout, retry, circuit breaker, backpressure) | [x] P1 Concurrency `04_read_write_lock`, `05_asyncio_vs_threads`, `06_classic_problems` |

#### M2: Building blocks and machine coding (in parallel)
| Claude: HLD | Antigravity: `lld/04_machine_coding/` |
|---|---|
| [x] P0 Rewrite building blocks 01–05 | [x] P0 `16_tic_tac_toe`, `17_kv_store_transactions`, `18_file_system` |
| [x] P0 Blocks `06_api_gateway`, `07_search_index`, `08_object_storage_and_cdn` | [x] P0 `19_meeting_scheduler`, `20_food_delivery`, `21_ride_matching` |
| [x] P1 Fundamentals `13_consensus_and_clocks`, `14_event_driven_and_cqrs`, `15_stream_and_batch` | [x] P1 `22_digital_wallet`, `23_shopping_cart_coupons` |
| [x] P1 Fundamentals `16_observability_and_slo`, `17_security`, `18_probabilistic_structures`, `19_multi_region_and_deploys` | [x] P1 `24_connection_pool`, `25_atm` |

**Gate 1**: Claude reviews M1 and M2 from Antigravity; Antigravity reviews Claude's pages. Day 2 starts when all confirmed mistakes are fixed.

### Day 2

#### M3: HLD case studies (in parallel)
| Claude: rewrite existing | Antigravity: add new in `hld/03_case_studies/` |
|---|---|
| [x] P0 01 TinyURL, 02 Uber, 03 WhatsApp | [x] P0 `11_news_feed`, `12_typeahead`, `13_notification_system` |
| [x] P0 04 YouTube, 05 Kafka, 06 Payments | [x] P0 `14_key_value_store`, `15_file_storage_dropbox` |
| [x] P0 07 Flash Sale, 08 Google Docs | [x] P1 `16_job_scheduler`, `17_proximity_service`, `18_ad_click_aggregation` |
| [x] P0 09 Web Crawler, 10 Monitoring | [x] P2 `19_leaderboard`, `20_stock_exchange` |

#### M4: AI/ML (in parallel)
| Claude: `ai_ml/hld/` | Antigravity: `ai_ml/lld/` |
|---|---|
| [x] P0 `00_fundamentals/llm_basics.md`, `embeddings_and_search.md` | [x] P0 `09_rag_pipeline` (chunking, hybrid search, citations) |
| [x] P0 `00_fundamentals/evaluation.md`, `llm_security.md` | [x] P0 `10_semantic_cache`, `11_conversation_memory` |
| [x] P1 `00_fundamentals/fine_tuning.md`, `mlops_and_monitoring.md` | [x] P0 `12_token_rate_limiter` |
| [x] P0 `07_chat_assistant`, `08_semantic_search` | [x] P1 `13_continuous_batching_scheduler` |
| [x] P0 `09_ads_click_prediction`, `10_content_moderation` | [x] P1 `14_drift_detector`, `15_experiment_assignment` |
| [x] P1 `11_coding_assistant`, `12_image_generation` | [x] P2 `16_prompt_registry` |

**Gate 2**: cross-review of M3 and M4, same rules as Gate 1.

#### M5: Interview kit and final check (Claude)
- [x] `interview_kit/when_to_use_what.md`: decision tables with real use cases
- [x] `interview_kit/question_bank.md`: questions with model answers and likely follow-ups
- [x] `interview_kit/mock_interviews.md`: timed scripts and a scoring sheet for LLD, HLD and AI/ML
- [x] `interview_kit/lld_interview_guide.md`: a 60 to 90 minute approach, class diagrams, testing
- [x] `interview_kit/one_page_cheatsheets.md`: revision for the last day
- [x] Update the tracker, README, roadmap and study plan, with a short P0-only path
- [x] Every check passes on the whole repo, then merge to `main` after the owner agrees

#### M6: Fill the gaps
| Claude: existing content | Antigravity: new problems |
|---|---|
| [x] Answer every follow-up question in all 41 LLD problems | [x] LLD `26_hotel_booking`, `27_library_management`, `28_inventory_management` |
| [x] Rewrite Parking Lot, Splitwise, Rate Limiter and Elevator; fix BookMyShow and Notifications | [x] LLD `29_stack_overflow`, `30_text_editor_undo` |
| [x] Add the missing topics to the tracker and README | [x] HLD `21_ticket_booking`, `22_hotel_reservation`, `23_video_conferencing` |
| [x] `tools/check.py` fails on unanswered follow-ups | [x] HLD `24_online_code_judge`, `25_live_comments` |

**Gate 3**: cross-review of M6, same rules as Gate 1.

#### M7: Diagrams
| Claude | Antigravity |
|---|---|
| [x] `interview_kit/drawing_guide.md` and drawing drills | [x] A `### Key flow` sequence diagram in all 20 HLD case studies |
| [x] Class diagram plus a state, sequence or flow diagram in all 25 LLD problems | [x] The same in all 12 AI/ML system designs |
| [x] `tools/check.py` fails when a diagram names something the code does not have | [x] Class diagram plus one more in all 16 AI/ML LLD problems |

**Gate 4**: cross-review of M7, same rules as Gate 1. Both reviews are done, and the mismatches found were fixed.

#### M8: Gaps found in the final review
| Claude | Antigravity |
|---|---|
| [x] `interview_kit/behavioural_guide.md` | [x] The 10 open problems in M6 |
| [x] AI/ML guides `classic_ml_basics.md`, `agents_and_mcp.md` | [x] Review the diagrams of the 25 LLD problems (Gate 4) |
| [x] `lld/05_testing/01_unit_testing`, `20_incidents_privacy_and_cost` | [x] Review Claude's five new pages |
| [x] One study plan: `STUDY_PLAN.md`; the roadmap now points to it | |

**Gate 5**: cross-review of M8 and the M6 problems, same rules as Gate 1. Claude reviewed and corrected the ten M6 problems; Antigravity reviewed Claude's five pages. Antigravity then reviewed those corrections, and its findings were fixed.

#### M9: Extra topics
| Claude | Antigravity |
|---|---|
| [x] Fundamentals `21_graphql`, `22_kubernetes_and_service_mesh`, `23_data_warehouse_and_lakehouse` | [x] Review all six M9 topics |
| [x] HLD `26_google_maps`, `27_email_service` | |
| [x] Pattern `17_five_more_patterns` | |

**Gate 6**: cross-review of M9, same rules as Gate 1. Done, and the problems found were fixed.

#### M10: Depth and practice
| Claude | Antigravity |
|---|---|
| [x] Rewrite `lld/00_oop_foundations`, correct the SOLID overview | [x] P0 `ai_ml/hld/00_fundamentals`: deepen `llm_basics`, `fine_tuning`, `mlops_and_monitoring`, `evaluation`, `embeddings_and_search`, `llm_security` |
| [x] `24_monolith_to_services`, `25_capacity_planning` | [x] P0 New guide `ai_ml/hld/00_fundamentals/reasoning_and_multimodal.md` |
| [x] `26_mvcc_and_sql_practice` | [x] P0 `interview_kit/question_bank.md`: from 40 to 182 questions (150 by Antigravity, 32 by Claude) |
| [x] `lld/05_testing/02_clean_code_and_refactoring` | [x] P1 Review the Claude column of M10 |

For M10 only, Antigravity may edit `interview_kit/question_bank.md`.

**Gate 7**: cross-review of M10, same rules as Gate 1. Done, and the problems found were fixed.

#### M11: Finishing pass
| Claude | Antigravity |
|---|---|
| [x] `lld/04_machine_coding` 01–15 and `ai_ml/lld` 01–08: 60-minute build order and costs, plus edge cases for 01–15 | [x] Review the Claude column of M11 |
| [x] Fix the LRU/LFU cache and the timeout of `flush()` in the logging framework, with stronger checks | |
| [x] `question_bank.md`: a short "say this first" for the 35 longest answers | |
| [x] Update `README.md` and `ROADMAP.md`, add `LICENSE` and automatic checks on GitHub | |

**Gate 8**: cross-review of M11, same rules as Gate 1. Done, and the problems found were fixed.

### Intuition round: M12 to M15

**Why**: the pages explain *what* to build, but many do not explain *why* it works. All 73 concept pages open with a summary, but few have an everyday picture. The 46 coding problems and 39 system designs start directly with requirements.

**Order**: it follows the study plan, so the pages needed first are improved first. Finish a milestone and its gate before the next one starts. The formats are in section 3.

#### M12: Everyday pictures on the hardest concept pages (37 pages)
Add a **Picture it** line to "In one minute".

| Claude (18 pages) | Antigravity (19 pages) |
|---|---|
| [x] P0 `lld/00_oop_foundations` | [x] P0 SOLID: `03_liskov_substitution`, `04_interface_segregation` |
| [x] P0 `hld/01_fundamentals`: 01 CAP, 02 sharding, 03 caching, 04 replication | [x] P0 `lld/03_concurrency`: 02 producer-consumer, 03 thread pool |
| [x] P0 `hld/01_fundamentals`: 05 networking, 06 databases, 07 load balancing | [x] P0 `lld/02_design_patterns`: 02 factory, 03 observer, 04 decorator, 05 state, 07 builder, 08 adapter and facade |
| [x] P0 `hld/02_building_blocks`: 02 cache, 03 lock, 05 queue, 07 search index | [x] P0 AI guides: `llm_basics`, `embeddings_and_search`, `classic_ml_basics`, `evaluation` |
| [x] P1 `hld/01_fundamentals`: 11 transactions, 12 resilience, 13 consensus | [x] P1 AI guides: `agents_and_mcp`, `reasoning_and_multimodal`, `fine_tuning` |
| [x] P1 `hld/01_fundamentals`: 14 events, 15 streams, 18 probabilistic structures | [x] P1 `lld/03_concurrency`: 04 read-write lock, 05 asyncio and threads |

**Gate 9**: each tool reviews the other's pictures. Main question: does the picture teach something wrong? Done, and the problems found were fixed.

#### M13: "The idea" on all coding problems (46 pages)
Add **The idea** above section 1 of each README. The model to match is the [rate limiter](./lld/04_machine_coding/03_rate_limiter/README.md).

| Claude (23 pages) | Antigravity (23 pages) |
|---|---|
| [x] P0 `lld/04_machine_coding` 01, 04, 05, 12, 14 (week 5 and 6) | [x] P0 `lld/04_machine_coding` 16 to 21 |
| [x] P0 `lld/04_machine_coding` 02, 06, 07, 08, 09, 10, 11, 13, 15 | [x] P0 `lld/04_machine_coding` 22 to 30 |
| [x] P0 `lld/04_machine_coding` 03 (the model page) | [x] P1 `ai_ml/lld` 09 to 16 |
| [x] P1 `ai_ml/lld` 01 to 08 | [x] P1 "Build Order and Costs" on the same 23 pages, as on 01 to 15 |

**Gate 10**: the reviewer compares every idea and every cost with `solution.py`. An idea that the code does not use is a mistake. Done, and the problems found were fixed.

#### M14: "The idea" on all system designs (39 pages)
Add it above section 1 of each `design.md`. Do not add it to the README, because that page is for trying the problem alone first.

| Claude (19 pages) | Antigravity (20 pages) |
|---|---|
| [x] P0 `hld/03_case_studies` 01 to 05 | [x] P0 `hld/03_case_studies` 14 to 20 |
| [x] P0 `hld/03_case_studies` 06 to 13 | [x] P0 `hld/03_case_studies` 21 to 27 |
| [x] P1 `ai_ml/hld` 01 to 06 | [x] P1 `ai_ml/hld` 07 to 12 |

**Gate 11**: the reviewer checks each idea against the deep dives of the same page, and repeats all arithmetic. Done, and the problems found were fixed.

#### M15: Practise the intuition
| Claude | Antigravity |
|---|---|
| [x] P0 `interview_kit/intuition_drills.md`: 40 drills of the form "one requirement changes, what breaks first, and what do you change?" (15 LLD, 15 HLD, 10 AI/ML) | [x] P0 Answer all 40 drills before reading the answers, then report every answer that differs or is unclear |
| [x] P0 Link the drills in the study plan, the README and the tracker | [x] P0 Check that all 39 designs and 46 problems have an idea that fits their own page |
| [x] P0 Make a missing "The idea" fail `tools/check.py --strict`, and rewrite 43 ideas in simpler English | [x] P0 Compare the 43 rewritten ideas with their own page |

**Gate 12**: all checks pass 3 times, all diagrams render, and both tools have no open findings. Then ask Nithin before merging to `main`. Checks done, and the problems found were fixed.

---

## 3. Quality standard (both tools)

**Every concept page** has these sections:
1. **In one minute**: plain-English explanation.
2. **How it works**: mechanics, with a diagram or small example.
3. **Use cases**: at least 3 concrete ones, each with the reason it fits.
4. **When not to use it**: and what to use instead.
5. **Trade-offs**: a table.
6. **What goes wrong**: failures specific to this topic, with fixes.
7. **Interview questions**: at least 5, specific to this topic, with short model answers.

**Picture it** (concept pages): two or three sentences inside "In one minute".
1. One everyday situation, such as a shop, a kitchen or a library, that works the same way.
2. What each part of it stands for.
3. On its own line, starting with **Where the picture stops**: where the comparison is no longer true. Every comparison breaks somewhere, and an interviewer may ask about exactly that point.

**The idea** (coding problems and system designs): 80 to 170 words above section 1, with these five labels in this order.
1. **Hard part**: the one thing that makes this problem difficult.
2. **Picture it**: an everyday situation that works the same way.
3. **Key idea**: how the solution works, in plain words, naming the real technique once.
4. **Why the simple way fails**: the first solution most people think of, and a small example with numbers that breaks it.
5. **Remember**: one sentence to say in an interview.

Rules for both: simple English, no new facts without a source, and a different picture on each page. Test it like this: could a friend who does not write software repeat the idea after reading it once?

**Every HLD case study** follows [the RAG design](./ai_ml/hld/01_rag_platform/design.md): specific requirements, estimates with arithmetic, API and schema, a Mermaid diagram, at least 4 deep dives and a failure table.

**Every LLD solution** follows [BookMyShow](./lld/04_machine_coding/07_bookmyshow/solution.py): standard library only, typed, domain errors, checks in `__main__`, passing 3 runs in a row. Each needs a README with requirements, patterns, edge cases and follow-up questions.

**Accuracy rules**
- Use **Python 3.15** and test code on it.
- Do not invent numbers, benchmarks, quotes or claims about how a company works.
- Mark assumptions in *italics* and show the arithmetic.
- If behaviour depends on a product or version, name it.
- If you cannot confirm a claim, remove it or label it as uncertain.
- No copied sections: each page's questions and failures must be its own.
- Never weaken a check to make it pass.

**Review rules**
- The reviewer tries to break the work: edge cases, concurrency, wrong arithmetic, wrong definitions.
- A code bug counts only with a failing example. Its fix adds a check for that case.
- A disputed fact is settled by official documentation or the original paper, not by either tool's opinion.

---

## 4. Working rules
1. Only edit folders assigned to you. Claude alone edits shared files: root files, `index.html`, `ai_ml/README.md` and this file.
2. Antigravity uses one branch per milestone, such as `antigravity/m6`, started from the latest `claude/dreamy-pascal-fyqc2i`.
3. One commit per topic. No merging to `main`.
4. Finish all P0 items in a milestone before P1, and P1 before P2.
5. Run `pre-commit install` once per clone. Never skip a hook with `--no-verify`.
6. After adding or moving topics, update the wiki in `openwiki/` with [OpenWiki](https://github.com/langchain-ai/openwiki). It is a map, so it links to pages and does not explain topics again.

## 5. Prompt for Antigravity
Paste this and change the milestone number each time.

```text
Repo: https://github.com/NithinPathikonda/system-design-mastery
Milestone: M1

1. Run: git fetch origin
   Then: git checkout -b antigravity/m1 origin/claude/dreamy-pascal-fyqc2i
   (use the matching number for later milestones)
2. Read MILESTONES.md fully. Sections 3 and 4 are strict rules.
3. Do only the Antigravity column of this milestone, P0 first, then P1, then P2.
   Work on one topic at a time, with one commit per topic.
4. Before each commit:
   - Code: run it 3 times. Then write 3 extra edge cases that try to break it,
     and add the useful ones to its checks. Think about concurrency, repeated
     calls, errors thrown by callbacks, empty input and time limits.
   - Pages: check every definition, number and formula again. Remove anything
     you cannot confirm.
5. Do not edit shared files or Claude's folders. Do not merge to main.
6. Push the branch, then report what is done, what is not done, the real test
   output, and every claim you are unsure about.
```

To have Antigravity review Claude's work at a gate:

```text
Read MILESTONES.md in the latest origin/claude/dreamy-pascal-fyqc2i.
Review the Claude column of milestones M1 and M2 (or M3 and M4).
Look for wrong facts, wrong arithmetic, missing trade-offs and copied text.
For each problem give the file, the exact sentence, why it is wrong, the
correction, and an official source. Do not edit files. Do not report style.
```
