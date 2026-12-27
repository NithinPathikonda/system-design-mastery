---
type: concept
title: Ideas that return across topics
description: Which pages use the same technique, so that learning one topic helps with another.
tags: [connections, reliability, concurrency, study]
verified:
  - by: openwiki/0.11.0
    at: 2026-12-27T18:28:04.842Z
sources:
  - id: openwiki-source-6588760fc2131700d0b3dacb
    resource: repo://ai_ml/hld/12_image_generation/design.md
  - id: openwiki-source-7283e61eae7819bbc88409cb
    resource: repo://hld/03_case_studies/06_payment_gateway/design.md
  - id: openwiki-source-fd1e5d345563c49afc2eaf42
    resource: repo://hld/03_case_studies/16_job_scheduler/design.md
  - id: openwiki-source-c8793a75c2cc9eb17497ffde
    resource: repo://hld/03_case_studies/19_leaderboard/design.md
  - id: openwiki-source-5bff8666f6ee1adf9c3747e1
    resource: repo://lld/02_design_patterns/16_repository_unit_of_work/README.md
  - id: openwiki-source-d190764bd23528a06ef21ac4
    resource: repo://lld/04_machine_coding/20_food_delivery/README.md
  - id: openwiki-source-24f207ff67ad62dfd85abe31
    resource: repo://lld/04_machine_coding/22_digital_wallet/README.md
generated: { by: "claude-code", at: "2026-12-27T18:28:04.842Z" }
---
# Ideas that return across topics

Many problems look different but use the same idea. When you finish one page, open another page in the same row and look for the idea there.

| Idea | Learn it | See it in code | See it in a design |
|---|---|---|---|
| A timeout is not a failure | [BookMyShow](../../lld/04_machine_coding/07_bookmyshow/README.md) | [Food delivery](../../lld/04_machine_coding/20_food_delivery/README.md), [Digital wallet](../../lld/04_machine_coding/22_digital_wallet/README.md) | [Payment gateway](../../hld/03_case_studies/06_payment_gateway/design.md) |
| A number that stops an old worker | [Distributed lock](../../hld/02_building_blocks/03_distributed_lock/README.md) | | [Job scheduler](../../hld/03_case_studies/16_job_scheduler/design.md), [Image generation](../../ai_ml/hld/12_image_generation/design.md) |
| Save data and event together (outbox) | [Distributed transactions](../../hld/01_fundamentals/11_distributed_transactions/README.md) | [Repository and unit of work](../../lld/02_design_patterns/16_repository_unit_of_work/README.md) | [Leaderboard](../../hld/03_case_studies/19_leaderboard/design.md) |
| Token bucket | [Distributed rate limiter](../../hld/02_building_blocks/01_distributed_rate_limiter/README.md) | [Rate limiter](../../lld/04_machine_coding/03_rate_limiter/README.md) | |
| One loader per key | [Caching](../../hld/01_fundamentals/03_caching_and_thundering_herd/README.md) | [Semantic cache](../../ai_ml/lld/10_semantic_cache/README.md) | |
| Slow work outside the lock | [BookMyShow](../../lld/04_machine_coding/07_bookmyshow/README.md) | [Connection pool](../../lld/04_machine_coding/24_connection_pool/README.md) | |
| Half-open time ranges | [Meeting scheduler](../../lld/04_machine_coding/19_meeting_scheduler/README.md) | [Hotel booking](../../lld/04_machine_coding/26_hotel_booking/README.md) | |
| Consistent hashing | [Sharding](../../hld/01_fundamentals/02_sharding_and_partitioning/README.md) | | [Key-value store](../../hld/03_case_studies/14_key_value_store/design.md) |

An empty cell only means that this list has no example. It does not mean that the repo has none.

## The same idea, different names

- The unclear result after a timeout is `PAYMENT_UNKNOWN` in the food delivery code, `UNKNOWN` in the wallet, and `PENDING` in the payment gateway design.
- The number that stops an old worker is a `fencing_token` in the job scheduler and a `lease_epoch` in image generation.
- "One loader per key" on the caching page is called *single-flight* in the semantic cache.

In an interview, explain the idea first and give the name after it.
