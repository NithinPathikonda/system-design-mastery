# Machine Coding: Stack Overflow (Q&A Platform)
**Difficulty**: `SDE-III` | **Language**: `Python 3.15` (standard library only)

---

## The idea
- **Hard part**: keeping votes, accepted-answer switches, reputation scores, and keyword/tag search consistent without double voting or reputation-floor exploits.
- **Picture it**: a community bulletin board with signed upvote stickers and one movable "accepted answer" ribbon. Each member gets one sticker per post, moving the ribbon shifts points between authors, and an index notebook lists posts by tag and word.
- **Key idea**: index questions and answers in one unified `_PostRecord` map with per-post `votes`, store uncapped `raw_reputation` internally (exposing `max(1, raw)`), and intersect *inverted tag and word indexes* smallest-first for search.
- **Why the simple way fails**: if the stored score is clamped at 1, a new user with 1 point loses nothing from a `-2` downvote, but `unvote()` still gives `+2` back. If 100 people downvote and then all undo it, the user ends with 201 points instead of 1.
- **Remember**: "Store uncapped `raw_reputation` behind a `max(1, raw)` view, unify voting across posts, and intersect inverted index sets from smallest first."

---

## 1. Functional Requirements (FR)
- Register users with reputation tracking (floored at minimum reputation `1`).
- Post questions (with 1–5 normalized tags), post answers, and comment on either questions or answers.
- Cast upvotes and downvotes on questions and answers with one vote per `(user, post)`, supporting idempotent repeat votes, vote switching (`UP <-> DOWN`), and `unvote()`, while forbidding self-voting.
- Allow only the question author to accept one answer (atomically reversing prior acceptance reputation if switched) and close a question against new answers.
- Search questions by keyword, tag, and author using inverted tag and word indexes, ranked by score then recency.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Exact vote & reputation accounting under concurrency**: concurrent votes, switches, and unvotes never lose score or leak reputation; raw reputation is tracked internally so undoing a downvote after hitting the floor of `1` restores exact deltas.
- **No self-abuse**: self-voting raises `SelfVoteError`, and self-accepting awards zero acceptance bonus.
- **Idempotent writes**: `post_question()` and `post_answer()` accept `idempotency_key` and reject payload mismatches with `IdempotencyConflictError`.
- **Isolated listeners**: `QAListener`s execute strictly outside `self._lock` and listener errors never fail a committed post or vote.

---

## 3. Recommended Design Patterns
- **Strategy**: pluggable `ReputationPolicy` (`DefaultReputationPolicy`) centralizes scoring rules cleanly.
- **Unified Base Model (`_PostRecord`)**: `_QuestionRecord` and `_AnswerRecord` share voting, score, and comment storage so `vote()`, `unvote()`, and `add_comment()` work uniformly across both post types.
- **Inverted Index**: `_tag_index` and `_word_index` give fast set-intersection search without full-corpus scans.
- **Observer**: fault-isolated `QAEvent` dispatch outside locks.

---

## 4. Edge Cases to Cover
1. Repeating the same `VoteType` from the same user is an idempotent no-op (no double score or double reputation).
2. Switching `UP -> DOWN` and calling `unvote()` reverses both author and voter reputation cleanly, even if reputation hit the floor of `1`.
3. Self-voting raises `SelfVoteError`; non-author trying to accept an answer or close a question raises `PermissionDeniedError`.
4. Switching accepted answer from A to B un-accepts A, reverses A's `+15` reputation, and awards `+15` to B without double-awarding the acceptor's `+2`.
5. Posting an answer to a closed question raises `QuestionClosedError`.
6. An unknown vote value, empty title/body, >5 tags, tags given as one string, duplicate user IDs, and broken listeners are rejected or isolated cleanly.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `_UserRecord` (`raw_reputation`), `_PostRecord`, `_QuestionRecord`, `_AnswerRecord` | Ask: can an author upvote their own post, and can reputation drop below 1? |
| 10–25 | `post_question()`, `post_answer()`, `add_comment()`, `close_question()` | Index questions and answers in one `_posts` map so voting and comments stay unified |
| 25–40 | `vote()`, `unvote()`, `accept_answer()`, and `DefaultReputationPolicy` | Compute all reputation deltas before mutating state; keep `raw_reputation` uncapped |
| 40–50 | Inverted `_tag_index` and `_word_index` plus `search()` | Sort posting lists smallest-first before intersecting, then sort matched results outside lock |
| 50–60 | Idempotency keys, fault-isolated listeners, concurrency tests | Test downvote/unvote floor exploits and concurrent vote toggling |

| Operation | Cost | Why |
|---|---|---|
| `register_user()`, `add_comment()`, `unvote()` | O(1) | Direct dictionary lookups under lock |
| `vote()` or `post_answer()` | O(1 + listeners) | Updates vote map and reputation, then notifies listeners outside lock |
| `post_question()` | O(len(text) + T_q + listeners) | Tokenizes title and body, indexes `T_q` unique terms and up to 5 tags, notifies listeners |
| `get_question()`, `close_question()`, `accept_answer()` | O(A_q log A_q + C_q + listeners) | Builds a question snapshot sorting its `A_q` answers and copying `C_q` comments (`get_question`/`close_question` skip listeners) |
| `search()` | O(len(query) + m log m + m × P_min + M log M + snap) | Intersects `m` posting lists starting from smallest size `P_min` (or scans all `Q` questions if unfiltered), snapshots matched `M` questions, and sorts outside lock |
| Memory | O(users + questions + answers + votes + comments + indexed_terms + idempotency_keys) | All posts, votes, inverted indexes, and idempotency keys stay in memory |

---

## 6. Follow-Up Interview Questions
1. **Why track `raw_reputation` internally and expose `max(1, raw_reputation)` instead of clamping on every update?**
   If a user starts at `1`, gets downvoted (`-2`), and you clamped the stored value to `1`, then when the voter immediately calls `unvote()` (`+2`), the user's reputation would jump to `3`—creating an infinite reputation exploit from repeated downvote/unvote cycles. Storing uncapped `raw_reputation` guarantees that undoing any vote restores the exact prior balance.
2. **How does the unified `_PostRecord` map make voting work for both questions and answers without duplicate code?**
   Both `_QuestionRecord` and `_AnswerRecord` inherit `_PostRecord` (`votes`, `score`, `comments`, `author_id`, `kind`) and are indexed in `self._posts` by unique ID (`q-N` or `a-N`). `vote()`, `unvote()`, and `add_comment()` look up `self._posts[post_id]` once and pass `post.kind` to `ReputationPolicy` for post-type-specific deltas.
3. **Why does search intersect `_tag_index` and `_word_index` sets instead of scanning every question?**
   Set intersection over inverted indexes narrows the candidate set to questions matching every query term and tag by starting from the smallest posting list, avoiding O(total_questions × body_length) scans as the corpus grows.
4. **How would you handle hot-question vote contention and search indexing at Stack Overflow scale?**
   Store votes in a relational table with `PRIMARY KEY (post_id, user_id)` so the database enforces one vote per user, buffer or batch `posts.score` counter updates asynchronously via Kafka/Redis to avoid row-lock contention on viral posts, and index question text/tags asynchronously into Elasticsearch/OpenSearch with BM25 ranking.

---

## 7. Practise, Then Compare
Try implementing the service yourself first, then compare with [solution.py](./solution.py).

```bash
python3 lld/04_machine_coding/29_stack_overflow/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class QAService {
        +register_user(user_id, username) User
        +post_question(author_id, title, body, tags, idempotency_key) Question
        +post_answer(author_id, question_id, body, idempotency_key) Answer
        +add_comment(author_id, post_id, body) Comment
        +vote(voter_id, post_id, vote_type) int
        +unvote(voter_id, post_id) int
        +accept_answer(actor_id, question_id, answer_id) Question
        +close_question(actor_id, question_id) Question
        +search(query, tag, author_id) list
    }
    class _UserRecord {
        +str user_id
        +str username
        +int raw_reputation
        +snapshot() User
    }
    class _PostRecord {
        +str post_id
        +PostKind kind
        +str author_id
        +int score
        +dict votes
    }
    class _QuestionRecord {
        +str title
        +frozenset tags
        +str accepted_answer_id
        +bool closed
    }
    class _AnswerRecord {
        +str question_id
        +bool accepted
        +snapshot() Answer
    }
    class Comment {
        +str comment_id
        +str post_id
        +str author_id
        +str body
    }
    class ReputationPolicy {
        <<interface>>
        +author_vote_delta(post_kind, vote) int
        +voter_vote_delta(post_kind, vote) int
        +accepted_answer_author_delta() int
        +accepted_answer_acceptor_delta() int
    }
    class DefaultReputationPolicy {
        +author_vote_delta(post_kind, vote) int
        +voter_vote_delta(post_kind, vote) int
    }
    QAService "1" *-- "many" _UserRecord
    QAService "1" *-- "many" _PostRecord
    _PostRecord <|-- _QuestionRecord
    _PostRecord <|-- _AnswerRecord
    _PostRecord "1" *-- "many" Comment
    QAService --> ReputationPolicy
    ReputationPolicy <|.. DefaultReputationPolicy
```

### Casting or switching a vote
```mermaid
flowchart TD
    A["vote(voter_id, post_id, vote_type), under the lock"] --> B{"voter is post author?"}
    B -->|yes| X["SelfVoteError"]
    B -->|no| C{"same VoteType already recorded?"}
    C -->|yes| R["return current score unchanged"]
    C -->|no| D{"previous opposite vote exists?"}
    D -->|yes| E["changes = new deltas minus old deltas"]
    D -->|no| H["changes = new deltas"]
    H --> F["store vote, apply changes to score and author/voter raw_reputation"]
    E --> F
    F --> G["unlock, notify listeners, return new score"]
```

**Say while drawing:** `_QuestionRecord` and `_AnswerRecord` both inherit `_PostRecord`, so voting and commenting share one atomic path. Storing uncapped `raw_reputation` prevents downvote-then-unvote exploits at the floor of 1.
