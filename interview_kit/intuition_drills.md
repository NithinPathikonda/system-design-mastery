# Intuition Drills (40)

In a real interview, the first design is only the start. Then the interviewer says, "Now imagine that…" These drills train exactly that moment: **one requirement changes. What breaks first, and what do you change?**

## How to use them
1. Do the topic page first. A drill continues from the design on that page.
2. Read the change. Take 3 minutes without opening the answer.
3. Say three things out loud: **what breaks first**, **what you change**, and **what stays the same**.
4. Open the answer and compare. Yours can be different and still be right, if you can say what it costs.

**Score**: 1 point for what breaks, 1 for a change that works, and 1 for what stays. Repeat every drill with 0 or 1 point after a week.

Saying what stays the same matters. It shows that you change one part and do not throw the design away.

Numbers in *italics* are new assumptions. The others come from the topic page.

---

## 1. Coding problems (1 to 15)

**1. Parking lot.** A bus arrives. It needs three large spots next to each other.

<details><summary>Answer</summary>

- **Breaks first**: the heap of free spots. It gives the nearest single spot, and three nearest spots are often not neighbours.
- **Change**: replace the heap for large spots with a sorted list per floor, so you can look for three in a row. (A heap can only remove its first item quickly.) Take all three in one step under the same lock, or take none. The ticket now holds a list of spots, so that leaving frees all three.
- **Stays**: the fee strategy, and one lock for "find and take".

Topic: [Parking lot](../lld/04_machine_coding/01_parking_lot/README.md)
</details>

**2. Rate limiter.** Every customer has two limits at the same time: 10 requests per second and 1,000 per day.

<details><summary>Answer</summary>

- **Breaks first**: two checks, one after the other. The first limiter takes its coin, then the second one says no. The request was refused, but the coin is gone.
- **Change**: look at both limits first, and take from both or from neither, in one step under one lock. If a request is refused, tell the client the longer of the two waiting times. Ask whether "per day" means a calendar day or the last 24 hours.
- **Stays**: each limiter's own rule, and working out the coins from the time that has passed.

Topic: [Rate limiter](../lld/04_machine_coding/03_rate_limiter/README.md)
</details>

**3. LRU cache.** The limit is now 100 MB, not 1,000 items. One item can be 1 KB or 10 MB.

<details><summary>Answer</summary>

- **Breaks first**: the check "is the number of items too high?". 1,000 items of 10 MB are 10 GB.
- **Change**: store the size of each item and a running total. Before you insert, remove the oldest items until the new one fits, so one `put` can remove many. Refuse an item that is larger than the whole cache before you remove anything. When a key is overwritten, first take away its old size.
- **Stays**: the hash map and the linked list. `get` is still O(1).

Topic: [LRU cache](../lld/04_machine_coding/04_lru_lfu_cache/README.md)
</details>

**4. BookMyShow.** A customer wants seats for two shows, and only if both work.

<details><summary>Answer</summary>

- **Breaks first**: one lock per show. If Ann locks show 1 then 2, and Bob locks show 2 then 1, they wait for each other for ever.
- **Change**: always take the locks in the same order, for example by show id, then check both and hold both. Or hold seats in show 1, then in show 2, and release the first hold if the second fails. That never needs two locks, but another customer may see seats blocked for a moment.
- **Stays**: the hold with an end time, and payment without a lock. Both holds must be frozen before the payment starts.

Topic: [BookMyShow](../lld/04_machine_coding/07_bookmyshow/README.md)
</details>

**5. Elevator.** There is a fire alarm. Every car must go to the ground floor and ignore all buttons.

<details><summary>Answer</summary>

- **Breaks first**: LOOK. It still wants to serve the stops it has. If you add `if fire` in every method, one place will be forgotten.
- **Change**: give each car a mode (*State pattern*): normal or fire. In fire mode a car drops its stops, refuses new ones, goes to the ground floor and opens its doors. Decide what ends the alarm, for example only a key.
- **Stays**: the dispatcher and the LOOK rule for normal days. They do not know about fire.

Topic: [Elevator](../lld/04_machine_coding/05_elevator_system/README.md)
</details>

**6. Splitwise.** Two people pay one bill together. Dinner costs 90: Ann pays 60, Bob pays 30, and Cid shares the meal but pays nothing.

<details><summary>Answer</summary>

- **Breaks first**: the idea that an expense has one payer. "Everybody owes the payer" has no meaning now.
- **Change**: for each person, work out *paid minus share*. Shares are 30 each, so Ann has +30, Bob 0 and Cid -30. Cid pays Ann 30. Check that the amounts paid add up to the total before you save anything.
- **Stays**: whole cents, the rule for leftover cents, and the step that suggests fewer payments. It already works on totals per person.

Topic: [Splitwise](../lld/04_machine_coding/02_splitwise/README.md)
</details>

**7. Task scheduler.** Jobs get a priority. An urgent job must run before normal jobs that are also waiting.

<details><summary>Answer</summary>

- **Breaks first**: the single heap. If you sort it by priority first, an urgent job for tomorrow sits on top and hides a normal job that is due now.
- **Change**: use two structures. A *time heap* holds jobs that are not due yet. When a job is due, it moves to a *ready queue* sorted by priority, and workers take from there. Let old jobs rise slowly in priority, or normal jobs may never run.
- **Stays**: the condition variable that wakes up for the earliest time or for a new job.

Topic: [Task scheduler](../lld/04_machine_coding/09_task_scheduler/README.md)
</details>

**8. Logging framework.** One destination is now a log server on the network. Each call to it takes *500 ms*.

<details><summary>Answer</summary>

- **Breaks first**: the single writer. It waits 500 ms for each call, and the local file waits with it. With 100 records per call, it can do at most 200 records per second. Above that, the shared queue fills up and good records are dropped.
- **Change**: give each destination its own bounded queue and worker. Count dropped records for each destination. When the server is down, stop calling it for a while (*circuit breaker*).
- **Stays**: the log call only puts a record on a queue and never waits. The network destination already sends records in batches; at most, change the batch size.

Topic: [Logging framework](../lld/04_machine_coding/10_logging_framework/README.md)
</details>

**9. Vending machine.** Customers can also pay by card.

<details><summary>Answer</summary>

- **Breaks first**: the state "has money". With a card there are no coins in the machine, and the answer can be slow or never arrive.
- **Change**: add a state that waits for the card company. First *authorise* (reserve the money), then drop the product, then *capture* (take the money). If the motor jams, cancel the authorisation. If there is no answer, do not drop the product, and find out later what happened.
- **Stays**: stock, prices, and the rule that all checks come before anything changes. Exact change is needed only for coins.

Topic: [Vending machine](../lld/04_machine_coding/12_vending_machine/README.md)
</details>

**10. Chess.** Each player has 5 minutes in total. Whoever runs out of time loses.

<details><summary>Answer</summary>

- **Breaks first**: the idea that the game changes only when somebody moves. A losing player can simply stop, and the game never ends.
- **Change**: store the time left and when the turn began. On every move, first check the clock, then the move. A timer ends the game when nobody moves. Move and timer use the same lock, and the timer checks again that it is still the same turn. Pass the clock in from outside, so tests do not wait.
- **Stays**: the rules of the pieces, the king test and undo. If you allow undo, decide what happens to the time.

Topic: [Chess](../lld/04_machine_coding/11_chess/README.md)
</details>

**11. Auction.** There are 5 identical items. The 5 best bidders each win one.

<details><summary>Answer</summary>

- **Breaks first**: "the highest bid" as one value. There are now up to 5 leading bids.
- **Change**: keep the best 5 bids in a small *min-heap*, at most one per bidder. While there is room, any valid bid enters. Then a new bid must beat the lowest of the five and replaces it. A bidder who raises replaces their own bid. For equal bids, the earlier one wins. Ask if each winner pays their own bid or all pay the same.
- **Stays**: one lock per auction, the check of the clock on every bid, and the extra time after a late bid.

Topic: [Auction](../lld/04_machine_coding/13_auction_system/README.md)
</details>

**12. Pub-sub.** A message can say "deliver me in 10 minutes".

<details><summary>Answer</summary>

- **Breaks first**: one position per group. If message 5 must wait, either 6 and 7 wait behind it, or the group moves past 5 and never sees it.
- **Change**: do not put it in the log yet. Keep delayed messages in a separate heap, sorted by time, and add each one to the log when it is due. If they must survive a restart, store that heap too.
- **Stays**: the log and the groups do not change at all. Say that such a message gets its place in the order when it is due, not when it was sent.

Topic: [Pub-sub](../lld/04_machine_coding/15_pub_sub/README.md)
</details>

**13. Digital wallet.** A user may send at most 500 per day.

<details><summary>Answer</summary>

- **Breaks first**: "check, then act". Two transfers of 300 start together, both read "0 sent today", and both pass.
- **Change**: keep the amount sent today in the account, and check and raise it under the same account lock as the balance. A bank payout with an unknown outcome keeps counting until it is reconciled. If it failed, give the amount back to the day it came from. Ask which time zone decides when a day starts.
- **Stays**: sorted locks, the ledger, and idempotency. A repeated request with the same key must not count twice.

Topic: [Digital wallet](../lld/04_machine_coding/22_digital_wallet/README.md)
</details>

**14. Meeting scheduler.** A weekly meeting must stay at 10:00 local time all year.

<details><summary>Answer</summary>

- **Breaks first**: adding 7 × 24 hours. In the week when clocks go forward, the next meeting lands at 11:00 local time.
- **Change**: store the local time, the time zone name (such as `Europe/Berlin`) and the rule "every week". Work out each date in local time, and then convert it to UTC. Decide what to do with a time that does not exist or exists twice on the day of the change.
- **Stays**: the overlap check on `[start, end)`, sorted by start, and "book all or none".

Topic: [Meeting scheduler](../lld/04_machine_coding/19_meeting_scheduler/README.md)
</details>

**15. Inventory.** Milk has a best-before date. Sell the oldest first, and never sell milk that is too old.

<details><summary>Answer</summary>

- **Breaks first**: one number per product and warehouse. "100 available" can hide 40 that expire tomorrow.
- **Change**: store stock per *lot*: warehouse, product and expiry date. Choose the lot that expires first and is still good on the delivery day. A reservation must name its lots, so an expired hold returns to the right one. Lots that are too old no longer count as available.
- **Stays**: `on_hand - reserved`, planning outside the lock, and checking every line again under it.

Topic: [Inventory](../lld/04_machine_coding/28_inventory_management/README.md)
</details>

---

## 2. System designs (16 to 30)

**16. TinyURL.** A dangerous link must stop working everywhere within *5 seconds*.

<details><summary>Answer</summary>

- **Breaks first**: the copies. The database is changed at once, but Redis and the small caches inside each server still know the link.
- **Change**: send a "delete this code" event to all regions, but do not trust it alone, because an event can get lost. So every server also keeps a short list of blocked codes, loads it again every *2 seconds*, and checks it before each redirect. If the block list cannot be refreshed, decide whether to stop redirects or accept the risk.
- **Stays**: code creation, the database, and the long cache time for normal links. Also `302`: with `301`, a browser may remember the link and never ask us again.

Topic: [TinyURL](../hld/03_case_studies/01_tinyurl/README.md)
</details>

**17. Uber.** Shared rides: two riders who do not know each other use the same car.

<details><summary>Answer</summary>

- **Breaks first**: the claim `status = 'AVAILABLE'`. After the first rider the driver is not available any more, and there is room for only one trip id.
- **Change**: store free seats and a list of stops. Claim with one conditional update: free seats must be enough and the version must be unchanged, because the route may have changed since you looked. Rank cars by the detour for everybody in the car, not only by distance.
- **Stays**: locations in memory, the cells, and a state machine for each rider's trip.

Topic: [Uber](../hld/03_case_studies/02_uber/README.md)
</details>

**18. WhatsApp.** Groups can now have 100,000 members, not 1,000.

<details><summary>Answer</summary>

- **Breaks first**: pushing to every member. *10 messages per second* in one such group are up to 1 million pushes per second. The whole service has about 700,000 messages per second at its peak.
- **Change**: treat it like a channel. Send only a light "something is new" signal, at most once every few seconds, and let the phones of people who open the group fetch the messages. Show a number of readers instead of a receipt per member.
- **Stays**: the message is still stored once, with a `seq` per conversation and a "read up to" number for each member.

Topic: [WhatsApp](../hld/03_case_studies/03_whatsapp/README.md)
</details>

**19. YouTube.** Live video, at most 5 seconds behind the event.

<details><summary>Answer</summary>

- **Breaks first**: "process the file, then publish it": there is no finished file. With segments of *6 seconds* and a player that waits for *3* of them, viewers are already 18 seconds behind.
- **Change**: encode while the video arrives, in all qualities at the same time. Use very short segments or parts of segments, and let the CDN cache the playlist only for a moment, because it changes all the time. All viewers ask for the newest part together, so the origin shield must merge equal requests.
- **Stays**: adaptive bitrate, the CDN, and normal files afterwards, so people can watch it again.

Topic: [YouTube](../hld/03_case_studies/04_youtube_netflix/README.md)
</details>

**20. Kafka.** One customer suddenly sends 40% of all records, and the key is the customer id.

<details><summary>Answer</summary>

- **Breaks first**: the one partition of that customer. 40% of 1 GB/s is 400 MB/s, and one partition takes about 10 MB/s. More partitions do not help, because one key still goes to one partition.
- **Change**: split only this key into parts, for example `customer#0` to `customer#99`. Each part is then 4 MB/s, and the other customers add about 2 MB/s per partition, so there is room below 10. Put the 100 parts on 100 different partitions yourself, because normal hashing would put some of them on the same one. Choose the part from the order id, so events of one order stay together. Tell consumers that this customer's records now come from many partitions.
- **Stays**: copies, acknowledgements and consumer groups. Order per customer is lost, and only order per part remains. Ask if that is enough.

Topic: [Kafka](../hld/03_case_studies/05_kafka/README.md)
</details>

**21. Payment gateway.** Subscriptions: 5 million cards must be charged on the first day of each month.

<details><summary>Answer</summary>

- **Breaks first**: the peak. All at midnight is far more than 10,000 per second, and banks have limits too. At *1,000 per second* for one provider, it takes about 83 minutes.
- **Change**: put the charges on a queue and spread them over hours, at a speed the provider allows. Keep normal customer payments on their own path. The idempotency key is subscription id plus month, so a job that runs twice cannot charge twice. Try declined cards again some days later, and an unknown outcome only after you asked for its status.
- **Stays**: the ledger, the `PENDING` state, and the daily comparison with the provider.

Topic: [Payment gateway](../hld/03_case_studies/06_payment_gateway/README.md)
</details>

**22. Flash sale.** Each customer may buy up to 4 units, not just 1.

<details><summary>Answer</summary>

- **Breaks first**: "already bought" as yes or no. The set of buyers, `DECR` by 1, and the unique `(sale_id, user_id)` all assume one unit.
- **Change**: store how many units each user has. One script checks that the stock is at least `n` and that the user's total stays at 4 or less, and then changes both. The database repeats both checks: `remaining >= n`, and a counter row per user. Now each request needs its own id, or a retry would buy twice.
- **Stays**: the layers in front, "Redis is the gate, the database is the truth", and the hold with an end time.

Topic: [Flash sale](../hld/03_case_studies/07_flash_sale/README.md)
</details>

**23. News feed.** If an author blocks a follower, the author's posts must disappear from that follower's feed at once.

<details><summary>Answer</summary>

- **Breaks first**: the posts already pushed. Their ids are in the ready-made timeline, and a clean-up job takes time.
- **Change**: check when the feed is read. While loading the posts, drop authors who have blocked this reader. Drop first and fill the page afterwards, so a page is not half empty. Clean the timeline later in the background. If the block list cannot be read, show fewer posts, not blocked ones.
- **Stays**: push for normal accounts and pull for big ones. The check covers both, because it comes after the merge.

Topic: [News feed](../hld/03_case_studies/11_news_feed/README.md)
</details>

**24. Typeahead.** Suggestions must include the user's own recent searches.

<details><summary>Answer</summary>

- **Breaks first**: the shared caches. An answer that is different for each person cannot be stored in the CDN for everybody, and a trie for each user is far too much.
- **Change**: keep the shared answer as it is, and fetch a small personal list separately: *the last 100 searches × 80 bytes* is 8 KB per user, or 400 GB for 50 million users. Merge the two in the app. It can even keep this list only on the phone. Let people delete it.
- **Stays**: the trie, its top 10 on every node, the CDN for shared answers, and the block list, which must also filter the personal list.

Topic: [Typeahead](../hld/03_case_studies/12_typeahead/README.md)
</details>

**25. Notifications.** Marketing wants to reach 20 million people at 9:00 in the morning, local time.

<details><summary>Answer</summary>

- **Breaks first**: the provider's limit. If all 20 million live in one time zone, such as India, *5,000 per second* need 4,000 seconds, more than an hour. "Exactly 9:00" is not possible for all of them. With several time zones, the largest one decides.
- **Change**: agree on a window, for example 9:00 to 11:00. Prepare the list before, grouped by time zone, and send at a steady speed. Give each message a time after which it is no longer sent, so nobody gets it at midnight after a problem. Check opt-outs just before sending, not when the list was made.
- **Stays**: the separate lane for login codes, unique keys, and `UNKNOWN` after a timeout.

Topic: [Notifications](../hld/03_case_studies/13_notification_system/README.md)
</details>

**26. Dropbox.** The company must not be able to read the files. They are encrypted on the user's device.

<details><summary>Answer</summary>

- **Breaks first**: everything on the server that looks inside: previews, search, virus checks. Saving equal chunks only once breaks too, because the same chunk encrypted with two different keys looks different.
- **Change**: cut into chunks on the device and then encrypt them. Give each shared folder its own key, and encrypt that key for each member. When somebody leaves, use a new key for new data. They may already have the old files. Say clearly that a lost key can mean lost files, or offer a recovery key.
- **Stays**: chunks, resumable uploads, the revision check, and the sync journal. File names need encryption too, if they must be secret.

Topic: [Dropbox](../hld/03_case_studies/15_file_storage_dropbox/README.md)
</details>

**27. Job scheduler.** Job C may start only when jobs A and B have finished successfully.

<details><summary>Answer</summary>

- **Breaks first**: the time index. C has no start time; it waits for events, and A and B can finish in the same moment on two workers.
- **Change**: store the dependencies and, for each run, how many are still open. Keep all jobs of one workflow on the same shard, by choosing the shard from the workflow id. Then the transaction that marks A as successful can also lower the number, exactly once. The transaction that brings it to zero creates the run of C, protected by a unique key. When jobs are saved, refuse a cycle, such as A waits for B and B waits for A. Decide what happens to C if A fails for good.
- **Stays**: leases, fencing tokens and retries for each single run. Jobs with a time still use the time index.

Topic: [Job scheduler](../hld/03_case_studies/16_job_scheduler/README.md)
</details>

**28. Leaderboard.** Rank players by their points of the last 7 days, not of the season.

<details><summary>Answer</summary>

- **Breaks first**: points that only grow. Old points must disappear, so a score can fall even when nobody plays. `ZADD` with `GT` refuses exactly this change.
- **Change**: first ask if calendar weeks are good enough: then it is simply one new sorted set per week. For a moving window, store points per player and day. Each night, take away the points of the oldest day: up to 10 million players, about 2,800 updates per second for *an hour*. Do this in a new set and switch at the end, so nobody sees a board with some old and some new totals. Until the switch, write every new score to both sets, or the scores of that hour are lost.
- **Stays**: the database as the truth, absolute scores instead of adding, and the sorted set for reading ranks. Use a version instead of `GT`.

Topic: [Leaderboard](../hld/03_case_studies/19_leaderboard/README.md)
</details>

**29. Key-value store.** A key must hold a counter that never goes above 100.

<details><summary>Answer</summary>

- **Breaks first**: `R + W > N`. Two clients both read 99, both write 100, and 101 people think that they got a place. Quorums do not make "read, then write" one step.
- **Change**: send all changes of such keys through one owner with *consensus* (Raft or Paxos), and use "set to 100 only if it is still 99". It is slower, so do it only for these keys. A *CRDT* counter would add up correctly, but it cannot promise a maximum.
- **Stays**: the ring, the copies, and fast quorum reads and writes for all other keys.

Topic: [Key-value store](../hld/03_case_studies/14_key_value_store/README.md)
</details>

**30. Proximity service.** It must also find food trucks that move. *1 million trucks* report their place every *10 seconds*.

<details><summary>Answer</summary>

- **Breaks first**: the design for places that hardly change. Writes go from about 1 per second to 100,000 per second, and the cached cells are wrong after seconds.
- **Change**: keep moving trucks out of the database and the cell cache. Put them in an in-memory index of cells, split by region, where an entry expires if a truck stops reporting. Search both indexes and merge the results.
- **Stays**: shops, the cell cache and read replicas for them, and the rule to search the neighbour cells and then measure the real distance.

Topic: [Proximity service](../hld/03_case_studies/17_proximity_service/README.md)
</details>

---

## 3. AI and ML (31 to 40)

**31. RAG platform.** Users ask, "How many support tickets did we close last month?"

<details><summary>Answer</summary>

- **Breaks first**: "find the best 8 passages". Eight tickets cannot tell you the total of thousands, and the model may still give a confident number.
- **Change**: detect questions that need counting, and send them to a tool that runs a query on the ticket database. The model may fill in safe parameters, but it does not get free access. The query runs with the user's permissions. Show the filter with the number, so people can check it.
- **Stays**: search for questions about content, permissions checked late, and "I could not find this".

Topic: [RAG platform](../ai_ml/hld/01_rag_platform/README.md)
</details>

**32. LLM serving.** Prompts grow from 2,000 to 100,000 tokens. The number of requests stays the same.

<details><summary>Answer</summary>

- **Breaks first**: reading the prompts (*prefill*). 500 × 100,000 × 50% is 25 million tokens per second, or 625 nodes at 40,000 each. Before, it was 12.5. Memory grows too: about 33 GB of KV cache per request, so only about 15 requests fit on one node.
- **Change**: raise the share that comes from the prefix cache, because long prompts often repeat the same document. At *95%*, prefill needs about 63 nodes. Then look at memory: 5,250 requests × 32.8 GB ÷ 500 GB is about 345 nodes if every request has its own cache. Requests that share a document on the same node also share that memory, so they need far less. Real nodes read very long prompts more slowly per token, so 625 and 63 are lower limits. Send only the useful parts of a document, split long prefills into pieces, and charge or limit by tokens.
- **Stays**: scheduling at every token step, and scaling on queue time.

Topic: [LLM serving](../ai_ml/hld/02_llm_inference_serving/README.md)
</details>

**33. Recommendations.** A mode for children: unsuitable videos must never appear.

<details><summary>Answer</summary>

- **Breaks first**: the score. A model says "probably fine", and that is not "never". A filter after the ranking can also leave almost nothing.
- **Change**: build a separate index that contains only approved videos, and search only there. A new video is not in it until it has been checked. Check once more just before the answer is sent. If that check fails, show a small approved list. The popular list used in emergencies must be approved as well.
- **Stays**: the funnel and the ranking. They only start from a different set.

Topic: [Recommendations](../ai_ml/hld/03_recommendation_system/README.md)
</details>

**34. Agent platform.** The agent may make refunds up to 100 dollars without asking a person.

<details><summary>Answer</summary>

- **Breaks first**: a limit per action. Ten refunds of 99 dollars all pass, by mistake or because a customer's text tricked the model.
- **Change**: add budgets over time: per customer, per agent and per day. Check and reserve them in one step in code, before the call, and ask a person above the limit. Every refund must belong to a real order and never be more than was paid. The key against double refunds comes from the order, not from the model's text.
- **Stays**: saved steps, the intent before the action, and the user's own permissions.

Topic: [Agent platform](../ai_ml/hld/04_agent_platform/README.md)
</details>

**35. Fraud detection.** Now it must protect instant bank transfers. Once the money has left, it usually cannot be called back.

<details><summary>Answer</summary>

- **Breaks first**: two things. A missed fraud now often costs the full amount, and there are no chargebacks to learn from.
- **Change**: use reports from victims and results of investigations as labels. They are fewer and come late. Add an answer between yes and no: hold the transfer for a while, warn the sender, or check that the name fits the account. Be careful with "let small payments pass" when the model is down, because one account can send many small ones.
- **Stays**: rules plus model, fresh counts of recent payments, and deciding by the cost of the two mistakes.

Topic: [Fraud detection](../ai_ml/hld/05_fraud_detection/README.md)
</details>

**36. Training platform.** Use cheap machines that can be taken away with *2 minutes'* notice.

<details><summary>Answer</summary>

- **Breaks first**: the time between failures. If each of 64 machines is taken away about once in *48 hours*, one leaves every 45 minutes, not every 11 hours.
- **Change**: at the notice, save at once: 1 TB at 20 GB/s takes 50 seconds, so it fits. Some disappear without notice, so also save about every 9 minutes (the same Young-Daly formula). Allow the job to continue with fewer machines, or keep some normal ones as spares. Compare the price per *useful* hour, not per hour.
- **Stays**: all or nothing at the start, saving in the background, and writing the manifest and `COMMITTED` last, so a half-written checkpoint is never loaded.

Topic: [Training platform](../ai_ml/hld/06_training_platform/README.md)
</details>

**37. Semantic cache.** Some questions are now personal, such as "Where is my order?"

<details><summary>Answer</summary>

- **Breaks first**: the key. The same words from two customers of one company have two different answers, so one could see the other's order.
- **Change**: decide *before* the lookup whether a question is general or personal. Do not cache personal answers. If you must, put the user id and the version of the data into the key, and keep them for a very short time. When you are not sure, treat the question as personal.
- **Stays**: the partition for company, model and system prompt, one computation for many equal questions, and the generation counter for general answers.

Topic: [Semantic cache](../ai_ml/lld/10_semantic_cache/README.md)
</details>

**38. Feature store.** The model needs "number of payments in the last 5 minutes". Until now, all features were calculated once a night.

<details><summary>Answer</summary>

- **Breaks first**: freshness: the value can be 24 hours old. Training can also go wrong without an error, if it uses the total of the whole day, which includes payments that came later.
- **Change**: count with a stream over a moving window, by the time of the event. Save each value together with the time when it became available. For training, take the value as it was just before the payment. Use one definition for training and serving.
- **Stays**: the join by time, and the nightly job for features that change slowly.

Topic: [Feature store](../ai_ml/lld/04_feature_store/README.md)
</details>

**39. Conversation memory.** A user says, "Delete what I told you about my health."

<details><summary>Answer</summary>

- **Breaks first**: the summary. The old messages were already shortened into it, so deleting messages does not remove the fact.
- **Change**: remember which messages each summary covers. If the originals still exist somewhere, delete the message and write a new summary from the rest. If they do not, throw the summary away. Raise a version number, so a summary that is being written right now cannot bring the fact back. Think of long-term memory, caches and logs too.
- **Stays**: the token budget, the newest messages in full, and the summary written outside the lock.

Topic: [Conversation memory](../ai_ml/lld/11_conversation_memory/README.md)
</details>

**40. Experiment assignment.** The product is for teams. Colleagues must always see the same version.

<details><summary>Answer</summary>

- **Breaks first**: `hash(user_id)`. Two people in one company can get different versions, and they influence each other.
- **Change**: hash the company id instead, with the same two salts. Analyse per company as well: 10,000 users in *200 companies* are nearer to 200 independent samples than to 10,000, so the test needs more companies or more time. One very large company can decide the result, so balance by size.
- **Stays**: stable assignment when traffic grows, separate salts, and logging who really saw a version.

Topic: [Experiment assignment](../ai_ml/lld/15_experiment_assignment/README.md)
</details>

---

## 4. The pattern behind the drills
Most changes are one of these. Learn to recognise the kind of change, and you know where to look first.

| When the change is about… | Look first at… | Often helps | Drills |
|---|---|---|---|
| More than one item at a time | A check written for exactly one | Take all or none in one step | 1, 2, 4, 6, 11, 17, 22 |
| A limit or a budget | "Read, check, then write" | Check and change in one step, in one place | 13, 29, 34 |
| "At once" or "never" | Copies: caches, timelines, summaries | Check when reading, clean up later | 16, 23, 33, 39 |
| Different for each person | Shared caches and shared keys | Keep the shared part, add a small personal part | 24, 37 |
| Time | A single queue or list sorted by one thing | Separate "not yet" from "ready" | 7, 10, 12, 14 |
| Much more traffic in one place | One key, one owner, one provider | Split it, or spread it over time | 18, 20, 21, 25 |
| A slow or silent partner | Work that waits for it | Its own queue, and "unknown" as a state | 8, 9 |
| Fresher data | Work done at night or in advance | Stream the small part that must be fresh | 19, 30, 38 |
