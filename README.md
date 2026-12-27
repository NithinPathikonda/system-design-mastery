# SDE-III LLD & HLD Mastery: Personalized Mentor & Tracker

[![Python 3.15](https://img.shields.io/badge/Python-3.15-blue.svg)](https://www.python.org/)
[![Track Progress](https://img.shields.io/badge/Interactive%20Tracker-index.html-brightgreen)](./index.html)
[![Target Role](https://img.shields.io/badge/Level-SDE--III%20%2F%20Staff%20Engineer-purple.svg)](#)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)

> A personalized, production-grade repository designed to take you from foundational system concepts to **SDE-III / Staff Software Engineer** mastery in **Low-Level Design (Python)**, **High-Level Design** and **AI/ML system design**.

---

## 📑 Table of Contents
1. [What Separates SDE-II from SDE-III?](#-what-separates-sde-ii-from-sde-iii)
2. [Study plan (28 weeks, with dates)](./STUDY_PLAN.md) and [why each phase matters](./ROADMAP.md)
3. [Interactive Progress Dashboard (`index.html`)](#-interactive-progress-dashboard-indexhtml)
4. [Low-Level Design (LLD) Curriculum](#-low-level-design-lld-python)
   - [OOP Foundations in Python](#0-oop-foundations-in-python)
   - [SOLID Principles](#1-solid-principles-in-python)
   - [Core Design Patterns](#2-gof-design-patterns)
   - [Concurrency & Thread Safety](#3-concurrency--multithreading)
   - [30 Machine Coding Problems](#4-30-curated-sde-iii-machine-coding-problems)
   - [Testing](#5-testing)
5. [High-Level Design (HLD) Curriculum](#-high-level-system-design-hld)
   - [Distributed Systems Fundamentals](#1-distributed-fundamentals)
   - [Core Building Blocks](#2-core-building-blocks)
   - [27 End-to-End System Design Case Studies](#3-27-end-to-end-system-design-case-studies)
6. [AI/ML System Design Track (HLD + LLD)](#-aiml-system-design-track)
7. [SDE-III Python Engineering Standards](#-sde-iii-python-engineering-standards)
8. [Interactive Mentorship Workflow](#-interactive-mentorship-workflow)

---

## 🎯 What Separates SDE-II from SDE-III?

| Evaluation Dimension | SDE-II Expectation | SDE-III / Staff Engineer Bar |
| :--- | :--- | :--- |
| **LLD Architecture** | Can write code that runs and implements basic OOP. | Writes modular, loosely coupled code (SOLID) extensible via design patterns (Strategy, Factory, State) without modifying existing classes. |
| **Concurrency & Thread Safety** | Mentions locks or basic threads without depth. | Identifies race conditions, starvation, deadlocks; designs thread-safe domain entities with fine-grained locking (`RLock`, `Condition`) or lock-free concurrency. |
| **Typing & Clean Code** | Standard dynamic code. | Strict type hinting (`typing`, `Protocol`, `ABC`), custom domain exceptions, immutable value objects (`@dataclass(frozen=True)`). |
| **HLD Scope Leadership** | Follows standard tutorial diagrams (Web server -> DB). | Proactively drives trade-offs (CAP, consistency models, partition keys, hot keys, replication lag, blast radius, failure modes, cost). |
| **Resilience & Production** | Assumes the network and components never fail. | Designs circuit breakers, rate limiters, dead-letter queues, idempotent retry policies, and observability (metrics/distributed tracing). |

---

## 📅 Start Here
👉 **[Study plan with dates, starting Monday 28 December 2026](./STUDY_PLAN.md)**

**Interview kit:** [when to use what](./interview_kit/when_to_use_what.md) · [question bank](./interview_kit/question_bank.md) · [intuition drills](./interview_kit/intuition_drills.md) · [mock interviews](./interview_kit/mock_interviews.md) · [behavioural guide](./interview_kit/behavioural_guide.md) · [LLD guide](./interview_kit/lld_interview_guide.md) · [how to draw](./interview_kit/drawing_guide.md) · [cheat sheets](./interview_kit/one_page_cheatsheets.md)

Short of time? [P0-only path](./STUDY_PLAN.md#short-path-p0-only). Progress on content: [milestones](./MILESTONES.md)

Lost in the repo? The [wiki](./openwiki/quickstart.md) is a short map: where things are, and which topics share the same idea.

---

## 🧭 Why This Order?
The study plan above is the one to follow. The [roadmap](./ROADMAP.md) explains what each phase teaches and why it matters. It starts from the basics and builds up to SDE-III.

---

## 🚀 Interactive Progress Dashboard (`index.html`)

The repository includes a single-page, zero-dependency, dark-mode tracking web app built with modern CSS glassmorphism and local storage persistence.

Open `index.html` in any browser. It needs no server and no internet connection.

- **Computer**: download the repository and double-click `index.html`.
- **Phone**: GitHub shows the code of the page, not the page itself. Download the file and open it in your browser, or tick topics off in the [study plan](./STUDY_PLAN.md) instead.

Progress is saved only in the browser you use. Export it now and then, and import it on another device.

### Dashboard Highlights:
- 📈 **Real-Time SDE-III Readiness Metric**: Automatically computes your overall mastery index across all LLD & HLD modules.
- 🔍 **Instant Search & Filter**: Real-time filtering across LLD Machine Coding, Design Patterns, HLD Case Studies, and Fundamentals.
- ⭐ **Confidence & Status Tracker**: Track status (*Not Started*, *In Progress*, *Solved*, *Needs Revision*) and rate confidence from 1 to 5 stars.
- 📝 **Architectural Notes & Rubric Drawer**: Save design trade-offs, edge cases, and personal learnings per problem (stored in `localStorage`).
- 💾 **Data Backup**: Export and Import your tracking progress via JSON anytime.

---

## 📐 Low-Level Design (LLD) [Python]

### 0. OOP Foundations in Python
- [Encapsulation, Abstraction, Composition over Inheritance, Polymorphism & Type Hints](./lld/00_oop_foundations/README.md)

### 1. SOLID Principles in Python
- [Single Responsibility Principle (SRP)](./lld/01_solid_principles/01_single_responsibility/README.md)
- [Open/Closed Principle (OCP)](./lld/01_solid_principles/02_open_closed/README.md)
- [Liskov Substitution Principle (LSP)](./lld/01_solid_principles/03_liskov_substitution/README.md)
- [Interface Segregation Principle (ISP)](./lld/01_solid_principles/04_interface_segregation/README.md)
- [Dependency Inversion Principle (DIP)](./lld/01_solid_principles/05_dependency_inversion/README.md)

### 2. GoF Design Patterns
- [Strategy Pattern](./lld/02_design_patterns/01_strategy/README.md)
- [Factory & Abstract Factory](./lld/02_design_patterns/02_factory/README.md)
- [Observer / Event Bus](./lld/02_design_patterns/03_observer/README.md)
- [Decorator Pattern](./lld/02_design_patterns/04_decorator/README.md)
- [State Pattern & FSM](./lld/02_design_patterns/05_state/README.md)
- [Chain of Responsibility](./lld/02_design_patterns/06_chain_of_responsibility/README.md)
- [Builder Pattern](./lld/02_design_patterns/07_builder/README.md)
- [Adapter & Facade Pattern](./lld/02_design_patterns/08_adapter_facade/README.md)
- [Singleton](./lld/02_design_patterns/09_singleton/README.md)
- [Command](./lld/02_design_patterns/10_command/README.md)
- [Template Method](./lld/02_design_patterns/11_template_method/README.md)
- [Proxy](./lld/02_design_patterns/12_proxy/README.md)
- [Composite](./lld/02_design_patterns/13_composite/README.md)
- [Iterator](./lld/02_design_patterns/14_iterator/README.md)
- [Mediator](./lld/02_design_patterns/15_mediator/README.md)
- [Repository & Unit of Work](./lld/02_design_patterns/16_repository_unit_of_work/README.md)
- [Five More: Flyweight, Prototype, Bridge, Visitor, Memento](./lld/02_design_patterns/17_five_more_patterns/README.md)

### 3. Concurrency & Multithreading
- [Locks, Deadlocks & Thread-Safety](./lld/03_concurrency/01_locks_and_deadlocks/README.md)
- [Producer-Consumer with Condition Variables](./lld/03_concurrency/02_producer_consumer/README.md)
- [Custom Thread Pool & Worker Queues](./lld/03_concurrency/03_thread_pool/README.md)
- [Read-Write Lock](./lld/03_concurrency/04_read_write_lock/README.md)
- [asyncio vs Threads vs Processes](./lld/03_concurrency/05_asyncio_vs_threads/README.md)
- [Classic Concurrency Problems](./lld/03_concurrency/06_classic_problems/README.md)

### 4. 30 Curated SDE-III Machine Coding Problems

Each problem includes requirements, edge cases, SDE-III rubrics, and a tested Python solution to compare with after your own attempt:

| # | Problem | Difficulty | Key Patterns / Focus | Folder | Solution |
|---|---|---|---|---|---|
| **01** | Multilevel Parking Lot | `Hard` | Strategy (Fee & Allocation), Concurrency | [README](./lld/04_machine_coding/01_parking_lot/README.md) | [solution.py](./lld/04_machine_coding/01_parking_lot/solution.py) |
| **02** | Splitwise / Expense Sharing | `Hard` | Strategy, Debt Simplification Graph | [README](./lld/04_machine_coding/02_splitwise/README.md) | [solution.py](./lld/04_machine_coding/02_splitwise/solution.py) |
| **03** | Distributed Rate Limiter | `SDE-III Bar Raiser` | Token Bucket, Sliding Window, Thread Safety | [README](./lld/04_machine_coding/03_rate_limiter/README.md) | [solution.py](./lld/04_machine_coding/03_rate_limiter/solution.py) |
| **04** | In-Memory LRU & LFU Cache | `Hard` | Doubly Linked List, $O(1)$ Operations, RLock | [README](./lld/04_machine_coding/04_lru_lfu_cache/README.md) | [solution.py](./lld/04_machine_coding/04_lru_lfu_cache/solution.py) |
| **05** | Elevator Control System | `Hard` | State Pattern, LOOK/SCAN Dispatcher | [README](./lld/04_machine_coding/05_elevator_system/README.md) | [solution.py](./lld/04_machine_coding/05_elevator_system/solution.py) |
| **06** | Notification Service | `Medium` | Observer, Decorator (RateLimit, Retry) | [README](./lld/04_machine_coding/06_notification_service/README.md) | [solution.py](./lld/04_machine_coding/06_notification_service/solution.py) |
| **07** | BookMyShow (Seat Booking) | `SDE-III Bar Raiser` | Pessimistic/Optimistic Seat Locks, TTL Expiry | [README](./lld/04_machine_coding/07_bookmyshow/README.md) | [solution.py](./lld/04_machine_coding/07_bookmyshow/solution.py) |
| **08** | Cricbuzz / Live Score Tracker | `Hard` | Observer, Ball-by-ball State Machine | [README](./lld/04_machine_coding/08_cricbuzz/README.md) | [solution.py](./lld/04_machine_coding/08_cricbuzz/solution.py) |
| **09** | Task Scheduler / Cron Engine | `SDE-III Bar Raiser` | PriorityQueue, Worker Pool, Condition Variables | [README](./lld/04_machine_coding/09_task_scheduler/README.md) | [solution.py](./lld/04_machine_coding/09_task_scheduler/solution.py) |
| **10** | Logging Framework (Log4j-lite)| `Medium` | Chain of Responsibility, Async Sink Queue | [README](./lld/04_machine_coding/10_logging_framework/README.md) | [solution.py](./lld/04_machine_coding/10_logging_framework/solution.py) |
| **11** | Chess Game Engine | `Hard` | Command Pattern, Move Undo/Redo Stack | [README](./lld/04_machine_coding/11_chess/README.md) | [solution.py](./lld/04_machine_coding/11_chess/solution.py) |
| **12** | Vending Machine | `Medium` | State Pattern, Coin Denomination Greedy | [README](./lld/04_machine_coding/12_vending_machine/README.md) | [solution.py](./lld/04_machine_coding/12_vending_machine/solution.py) |
| **13** | Online Auction / Bidding | `Hard` | Observer, Concurrency Lock, Timer Snipe | [README](./lld/04_machine_coding/13_auction_system/README.md) | [solution.py](./lld/04_machine_coding/13_auction_system/solution.py) |
| **14** | Snake and Ladder Game | `Medium` | Strategy (Dice), Circular Queue | [README](./lld/04_machine_coding/14_snake_ladder/README.md) | [solution.py](./lld/04_machine_coding/14_snake_ladder/solution.py) |
| **15** | Pub-Sub Messaging Broker | `SDE-III Bar Raiser` | Consumer Groups, Topic Offsets, Async Workers | [README](./lld/04_machine_coding/15_pub_sub/README.md) | [solution.py](./lld/04_machine_coding/15_pub_sub/solution.py) |
| **16** | Tic-Tac-Toe | `Medium` | O(1) win check, idempotent moves | [README](./lld/04_machine_coding/16_tic_tac_toe/README.md) | [solution.py](./lld/04_machine_coding/16_tic_tac_toe/solution.py) |
| **17** | Key-Value Store with Transactions | `SDE-III Bar Raiser` | Snapshot isolation, nested transactions | [README](./lld/04_machine_coding/17_kv_store_transactions/README.md) | [solution.py](./lld/04_machine_coding/17_kv_store_transactions/solution.py) |
| **18** | In-Memory File System | `Hard` | Composite tree, quotas, watchers | [README](./lld/04_machine_coding/18_file_system/README.md) | [solution.py](./lld/04_machine_coding/18_file_system/solution.py) |
| **19** | Meeting Scheduler | `Hard` | Interval conflicts, recurring booking | [README](./lld/04_machine_coding/19_meeting_scheduler/README.md) | [solution.py](./lld/04_machine_coding/19_meeting_scheduler/solution.py) |
| **20** | Food Delivery Platform | `SDE-III Bar Raiser` | Order states, stock, payment outcomes | [README](./lld/04_machine_coding/20_food_delivery/README.md) | [solution.py](./lld/04_machine_coding/20_food_delivery/solution.py) |
| **21** | Ride Matching | `SDE-III Bar Raiser` | Offers, expiry, spatial grid | [README](./lld/04_machine_coding/21_ride_matching/README.md) | [solution.py](./lld/04_machine_coding/21_ride_matching/solution.py) |
| **22** | Digital Wallet | `SDE-III Bar Raiser` | Double-entry ledger, holds | [README](./lld/04_machine_coding/22_digital_wallet/README.md) | [solution.py](./lld/04_machine_coding/22_digital_wallet/solution.py) |
| **23** | Shopping Cart and Coupons | `Hard` | Coupon strategy, idempotent checkout | [README](./lld/04_machine_coding/23_shopping_cart_coupons/README.md) | [solution.py](./lld/04_machine_coding/23_shopping_cart_coupons/solution.py) |
| **24** | Connection Pool | `Hard` | Bounded pool, leases, health checks | [README](./lld/04_machine_coding/24_connection_pool/README.md) | [solution.py](./lld/04_machine_coding/24_connection_pool/solution.py) |
| **25** | ATM Machine | `Hard` | State machine, exact change, reversal | [README](./lld/04_machine_coding/25_atm/README.md) | [solution.py](./lld/04_machine_coding/25_atm/solution.py) |
| **26** | Hotel Booking | `Hard` | Date ranges, holds, refunds | [README](./lld/04_machine_coding/26_hotel_booking/README.md) | [solution.py](./lld/04_machine_coding/26_hotel_booking/solution.py) |
| **27** | Library Management | `Medium` | Copies, waitlist, fines | [README](./lld/04_machine_coding/27_library_management/README.md) | [solution.py](./lld/04_machine_coding/27_library_management/solution.py) |
| **28** | Inventory Management | `Hard` | Reservations, warehouses, ledger | [README](./lld/04_machine_coding/28_inventory_management/README.md) | [solution.py](./lld/04_machine_coding/28_inventory_management/solution.py) |
| **29** | Stack Overflow (Q&A) | `Medium` | Votes, reputation, search index | [README](./lld/04_machine_coding/29_stack_overflow/README.md) | [solution.py](./lld/04_machine_coding/29_stack_overflow/solution.py) |
| **30** | Text Editor with Undo | `Hard` | Piece table, command pattern | [README](./lld/04_machine_coding/30_text_editor_undo/README.md) | [solution.py](./lld/04_machine_coding/30_text_editor_undo/solution.py) |

### 5. Testing
- [Unit Testing for Machine Coding Rounds](./lld/05_testing/01_unit_testing/README.md)
- [Clean Code & Refactoring](./lld/05_testing/02_clean_code_and_refactoring/README.md)

---

## 🏛️ High-Level System Design (HLD)

### 1. Distributed Fundamentals
- [CAP & PACELC Trade-Offs](./hld/01_fundamentals/01_cap_and_pacelc/README.md)
- [Database Sharding & Partitioning Strategies](./hld/01_fundamentals/02_sharding_and_partitioning/README.md)
- [Caching Strategies & Thundering Herd Mitigation](./hld/01_fundamentals/03_caching_and_thundering_herd/README.md)
- [Replication & Consistency Models](./hld/01_fundamentals/04_replication_and_consistency/README.md)
- [Networking Protocols (TCP/UDP, HTTP/1-2-3, WebSockets, gRPC, SSE)](./hld/01_fundamentals/05_networking_protocols/README.md)
- [Database Storage Engines (B-Tree vs LSM-Tree), Indexes & ACID Isolation](./hld/01_fundamentals/06_database_internals/README.md)
- [Load Balancing & Reverse Proxies (L4 vs L7, Nginx/Envoy, Consistent Hashing)](./hld/01_fundamentals/07_load_balancing/README.md)
- [Back-of-the-Envelope Estimation](./hld/01_fundamentals/08_estimation/README.md)
- [API Design](./hld/01_fundamentals/09_api_design/README.md)
- [SQL vs NoSQL & Data Modelling](./hld/01_fundamentals/10_sql_vs_nosql/README.md)
- [Distributed Transactions](./hld/01_fundamentals/11_distributed_transactions/README.md)
- [Resilience Patterns](./hld/01_fundamentals/12_resilience/README.md)
- [Consensus, Leader Election & Clocks](./hld/01_fundamentals/13_consensus_and_clocks/README.md)
- [Event-Driven Architecture & CQRS](./hld/01_fundamentals/14_event_driven_and_cqrs/README.md)
- [Stream & Batch Processing](./hld/01_fundamentals/15_stream_and_batch/README.md)
- [Observability & SLOs](./hld/01_fundamentals/16_observability_and_slo/README.md)
- [Security for System Design](./hld/01_fundamentals/17_security/README.md)
- [Probabilistic Data Structures](./hld/01_fundamentals/18_probabilistic_structures/README.md)
- [Multi-Region & Safe Deployments](./hld/01_fundamentals/19_multi_region_and_deploys/README.md)
- [Incidents, Privacy & Cost](./hld/01_fundamentals/20_incidents_privacy_and_cost/README.md)
- [GraphQL](./hld/01_fundamentals/21_graphql/README.md)
- [Kubernetes & Service Mesh](./hld/01_fundamentals/22_kubernetes_and_service_mesh/README.md)
- [Data Warehouse & Lakehouse](./hld/01_fundamentals/23_data_warehouse_and_lakehouse/README.md)
- [From Monolith to Services](./hld/01_fundamentals/24_monolith_to_services/README.md)
- [Capacity Planning](./hld/01_fundamentals/25_capacity_planning/README.md)
- [MVCC & SQL Practice](./hld/01_fundamentals/26_mvcc_and_sql_practice/README.md)

### 2. Core Building Blocks
- [Distributed Rate Limiter](./hld/02_building_blocks/01_distributed_rate_limiter/README.md)
- [Distributed Cache Architecture](./hld/02_building_blocks/02_distributed_cache/README.md)
- [Distributed Locks (Redlock vs ZooKeeper)](./hld/02_building_blocks/03_distributed_lock/README.md)
- [Distributed 64-bit Unique ID Generator (Snowflake)](./hld/02_building_blocks/04_unique_id_generator/README.md)
- [Distributed Message Queue Architecture](./hld/02_building_blocks/05_message_queue/README.md)
- [API Gateway & Service Discovery](./hld/02_building_blocks/06_api_gateway/README.md)
- [Search Index](./hld/02_building_blocks/07_search_index/README.md)
- [Object Storage & CDN](./hld/02_building_blocks/08_object_storage_and_cdn/README.md)

### 3. 27 End-to-End System Design Case Studies

Each case study contains an architectural blueprint (`design.md`) with capacity calculations, API contracts, schemas, Mermaid component diagrams, and SDE-III trade-off deep dives:

| # | System Design System | Scale & Throughput | Key SDE-III Architecture Focus | Architecture Blueprint |
|---|---|---|---|---|
| **01** | URL Shortener (TinyURL) | 100M writes/mo, 10B reads/mo | Base62 vs KGS, 301 vs 302 redirect, Cache-Aside | [design.md](./hld/03_case_studies/01_tinyurl/design.md) |
| **02** | Ride-Sharing (Uber / Lyft) | 5M drivers emitting GPS / 4s | Uber H3 Hexagonal indexing, Kafka ingestion, matching lock | [design.md](./hld/03_case_studies/02_uber/design.md) |
| **03** | Real-Time Chat (WhatsApp) | 100B msgs/day, 2B DAU | WebSocket session registry, Cassandra queues, group fanout | [design.md](./hld/03_case_studies/03_whatsapp/design.md) |
| **04** | Video Streaming (YouTube) | 500 hrs uploaded/min | Asynchronous DAG transcoding, HLS adaptive bitrate, Multi-tier CDN | [design.md](./hld/03_case_studies/04_youtube_netflix/design.md) |
| **05** | Distributed Commit Log (Kafka) | Millions events/sec | Page cache sequential append, `sendfile` zero-copy, ISR replication | [design.md](./hld/03_case_studies/05_kafka/design.md) |
| **06** | Payment Gateway (Stripe) | 100% financial correctness | Idempotency keys, Double-entry ledger, Saga orchestrator | [design.md](./hld/03_case_studies/06_payment_gateway/design.md) |
| **07** | Flash Sale (Amazon/Flipkart) | 500k QPS, 10,000 items | Atomic Redis Lua decrement, virtual waiting room, async orders | [design.md](./hld/03_case_studies/07_flash_sale/design.md) |
| **08** | Collaborative Docs (Google Docs) | Multi-editor real-time sync | Operational Transformation vs CRDT, vector clocks, snapshots | [design.md](./hld/03_case_studies/08_google_docs/design.md) |
| **09** | Distributed Web Crawler | 1B pages/month | URL Frontier politeness queues, Bloom filter & SimHash deduplication | [design.md](./hld/03_case_studies/09_web_crawler/design.md) |
| **10** | Distributed Metrics (Datadog) | 10M metrics/sec | Time-Series DB, Gorilla delta-of-delta compression, rollups | [design.md](./hld/03_case_studies/10_monitoring_datadog/design.md) |
| **11** | News Feed Timeline | 100M daily users | Hybrid fan-out, celebrity problem | [design.md](./hld/03_case_studies/11_news_feed/design.md) |
| **12** | Search Autocomplete | ~70k QPS peak | Precomputed top-K trie, snapshots | [design.md](./hld/03_case_studies/12_typeahead/design.md) |
| **13** | Notification System | 75M per day | Priority queues, deduplication, failover | [design.md](./hld/03_case_studies/13_notification_system/design.md) |
| **14** | Distributed Key-Value Store | 100 TB | Consistent hashing, quorum, LSM tree | [design.md](./hld/03_case_studies/14_key_value_store/design.md) |
| **15** | File Storage and Sync | 50M daily users | Chunking, sync journal, conflicts | [design.md](./hld/03_case_studies/15_file_storage_dropbox/design.md) |
| **16** | Distributed Job Scheduler | 100M runs per day | Sharded due scans, leases, fencing | [design.md](./hld/03_case_studies/16_job_scheduler/design.md) |
| **17** | Nearby Places (Proximity) | ~17k QPS peak | Geohash, neighbours, caching | [design.md](./hld/03_case_studies/17_proximity_service/design.md) |
| **18** | Ad Click Aggregation | 1B clicks per day | Event time, dedup, reconciliation | [design.md](./hld/03_case_studies/18_ad_click_aggregation/design.md) |
| **19** | Gaming Leaderboard | 10M daily users | Sorted sets, tie-breaking | [design.md](./hld/03_case_studies/19_leaderboard/design.md) |
| **20** | Stock Exchange Matching | 500k orders/s peak | Deterministic matching, replication | [design.md](./hld/03_case_studies/20_stock_exchange/design.md) |
| **21** | Event Ticket Booking | 500k fans, 50k seats | Waiting room, seat holds, unknown payment | [design.md](./hld/03_case_studies/21_ticket_booking/design.md) |
| **22** | Hotel Reservation | 100M searches per day | Date ranges, room types, overbooking | [design.md](./hld/03_case_studies/22_hotel_reservation/design.md) |
| **23** | Video Conferencing | 2M people at once | SFU, simulcast, TURN | [design.md](./hld/03_case_studies/23_video_conferencing/design.md) |
| **24** | Online Code Judge | ~555 submissions/s peak | Sandboxing, fair timing, leases | [design.md](./hld/03_case_studies/24_online_code_judge/design.md) |
| **25** | Live Video Comments | 1M viewers on one stream | Fan-out tree, sampling, moderation | [design.md](./hld/03_case_studies/25_live_comments/design.md) |
| **26** | Maps and Navigation | 100M users per day | Route search, live traffic, ETA | [design.md](./hld/03_case_studies/26_google_maps/design.md) |
| **27** | Email Service | 6B messages per day | SMTP, retries, sync, spam | [design.md](./hld/03_case_studies/27_email_service/design.md) |

---

## 🤖 AI/ML System Design Track

HLD and LLD specifically for AI and ML systems. 👉 **[Open the AI/ML track](./ai_ml/README.md)**

- **HLD**: [Fundamentals](./ai_ml/hld/00_fundamentals/README.md), [RAG Platform](./ai_ml/hld/01_rag_platform/design.md), [LLM Inference Serving](./ai_ml/hld/02_llm_inference_serving/design.md), [Feed Recommendations](./ai_ml/hld/03_recommendation_system/design.md), [Agent Platform](./ai_ml/hld/04_agent_platform/design.md), [Fraud Detection](./ai_ml/hld/05_fraud_detection/design.md), [Training Platform](./ai_ml/hld/06_training_platform/design.md)
- **LLD**: [Vector Index](./ai_ml/lld/01_vector_index/README.md), [Dynamic Batcher](./ai_ml/lld/02_inference_batcher/README.md), [LLM Gateway](./ai_ml/lld/03_llm_gateway/README.md), [Feature Store](./ai_ml/lld/04_feature_store/README.md), [Agent Executor](./ai_ml/lld/05_agent_executor/README.md), [Model Registry](./ai_ml/lld/06_model_registry/README.md), [Pipeline DAG Runner](./ai_ml/lld/07_ml_pipeline_dag/README.md), [Eval Harness](./ai_ml/lld/08_llm_eval_harness/README.md)
- **More HLD**: [chat assistant](./ai_ml/hld/07_chat_assistant/README.md), [semantic search](./ai_ml/hld/08_semantic_search/README.md), [ads click prediction](./ai_ml/hld/09_ads_click_prediction/README.md), [content moderation](./ai_ml/hld/10_content_moderation/README.md), [coding assistant](./ai_ml/hld/11_coding_assistant/README.md), [image generation](./ai_ml/hld/12_image_generation/README.md)
- **More LLD**: [rag pipeline](./ai_ml/lld/09_rag_pipeline/README.md), [semantic cache](./ai_ml/lld/10_semantic_cache/README.md), [conversation memory](./ai_ml/lld/11_conversation_memory/README.md), [token rate limiter](./ai_ml/lld/12_token_rate_limiter/README.md), [continuous batching scheduler](./ai_ml/lld/13_continuous_batching_scheduler/README.md), [drift detector](./ai_ml/lld/14_drift_detector/README.md), [experiment assignment](./ai_ml/lld/15_experiment_assignment/README.md), [prompt registry](./ai_ml/lld/16_prompt_registry/README.md)

---

## 🐍 SDE-III Python Engineering Standards

When solving machine coding problems in this repo, adopt the blueprint in [`templates/lld_template.py`](./templates/lld_template.py):

1. **Strict Type Annotations**: Use `list[str]`, `dict[str, int]` and `str | None`, not the older `List`, `Dict` and `Optional`. Use `typing.Protocol` or `abc.ABC` for interfaces.
2. **Value Objects**: Use `@dataclass(frozen=True)` for immutable entities (e.g., `EntityId`, `Money`, `Coordinates`).
3. **Open-Closed Principle (OCP)**: Never write monolithic `if/elif/else` branching on types. Use Strategy / Factory patterns.
4. **Concurrency & Thread Safety**: Protect mutable shared state with `threading.RLock()` or atomic queues.
5. **Custom Exceptions**: Never raise generic `Exception`. Always declare domain-specific errors (e.g., `ResourceNotFoundException`, `InvalidOperationException`).

### Checks before every commit
Set this up once per clone, on a computer with Python 3.15:

```bash
pip install pre-commit
pre-commit install
```

| When | What runs |
|---|---|
| `git commit` | `ruff` (unused imports, likely bugs, import order, old typing) and small file checks |
| `git push` | `tools/check.py --strict`: runs every Python file and checks every page |
| Pull request | Both again on GitHub, so nothing is missed when you work from a phone |

Rules are in `ruff.toml`. We do not use `ruff format`, because it would rewrite almost every file.

---

## 💡 Interactive Mentorship Workflow

When practicing with your AI mentor in chat:
1. **Pick a Topic / Problem**: Say *"Let's do Parking Lot LLD"* or *"Let's design Uber HLD"*.
2. **Interactive Mock Interview**:
   - I act as an **SDE-III Bar Raiser Interviewer**.
   - Clarify Functional & Non-Functional requirements.
   - Propose data models and class relationships.
   - Review your Python machine coding implementation line-by-line for production readiness.
   - Challenge you on edge cases, concurrent race conditions, and scalability bottlenecks.
3. **Log Your Progress**:
   - Open [`index.html`](./index.html), mark the problem status, rate your confidence (1–5 stars), and record your key learnings in the Notes drawer.
