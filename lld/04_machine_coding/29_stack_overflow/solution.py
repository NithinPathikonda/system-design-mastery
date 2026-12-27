"""
Stack Overflow Q&A Platform - SDE-III Machine Coding Solution

Highlights:
- Questions, answers, comments, tags, and inverted tag/keyword search index.
- Atomic idempotent voting (UP / DOWN / switch / unvote) with self-vote prevention and exact
  reputation accounting via pluggable ReputationPolicy (reputation floored at 1).
- Single accepted answer per question: switching acceptance atomically reverses prior
  acceptance reputation before awarding the new answer (self-acceptance awards 0).
- Idempotent question/answer posting, question closing, and fault-isolated event listeners
  executed strictly outside the service lock.
"""

from __future__ import annotations

import itertools
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import Enum, IntEnum, auto
from typing import Protocol

# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------


class QAError(Exception):
    """Base error for Q&A platform."""


class InvalidInputError(QAError):
    """Raised on empty titles/bodies, invalid tags, or malformed arguments."""


class NotFoundError(QAError):
    """Raised when a user, question, answer, or post does not exist."""


class DuplicateError(QAError):
    """Raised when registering an already existing user ID."""


class SelfVoteError(QAError):
    """Raised when a user attempts to vote on their own question or answer."""


class PermissionDeniedError(QAError):
    """Raised when a non-author attempts to accept an answer or close a question."""


class QuestionClosedError(QAError):
    """Raised when posting an answer to a closed question."""


class IdempotencyConflictError(QAError):
    """Raised when an idempotency_key is reused with different post details."""


# ---------------------------------------------------------------------------
# Enums & Immutable Models
# ---------------------------------------------------------------------------


class VoteType(IntEnum):
    UP = 1
    DOWN = -1


class PostKind(Enum):
    QUESTION = auto()
    ANSWER = auto()


class QAEventKind(Enum):
    QUESTION_POSTED = auto()
    ANSWER_POSTED = auto()
    ANSWER_ACCEPTED = auto()
    POST_VOTED = auto()


@dataclass(frozen=True)
class User:
    user_id: str
    username: str
    reputation: int


@dataclass(frozen=True)
class Comment:
    comment_id: str
    post_id: str
    author_id: str
    body: str
    created_at: float


@dataclass(frozen=True)
class Answer:
    answer_id: str
    question_id: str
    author_id: str
    body: str
    score: int
    accepted: bool
    created_at: float
    comments: tuple[Comment, ...] = ()


@dataclass(frozen=True)
class Question:
    question_id: str
    author_id: str
    title: str
    body: str
    tags: frozenset[str]
    score: int
    accepted_answer_id: str | None
    closed: bool
    created_at: float
    answers: tuple[Answer, ...] = ()
    comments: tuple[Comment, ...] = ()


@dataclass(frozen=True)
class QAEvent:
    kind: QAEventKind
    actor_id: str
    target_id: str


# ---------------------------------------------------------------------------
# Reputation Policy Protocol
# ---------------------------------------------------------------------------


class ReputationPolicy(Protocol):
    def author_vote_delta(self, post_kind: PostKind, vote: VoteType) -> int: ...
    def voter_vote_delta(self, post_kind: PostKind, vote: VoteType) -> int: ...
    def accepted_answer_author_delta(self) -> int: ...
    def accepted_answer_acceptor_delta(self) -> int: ...


class DefaultReputationPolicy:
    """Standard Q&A reputation deltas: +10 upvote, -2 downvote, -1 voter penalty on answer downvote, +15/+2 accept."""

    def author_vote_delta(self, post_kind: PostKind, vote: VoteType) -> int:
        del post_kind
        return 10 if vote is VoteType.UP else -2

    def voter_vote_delta(self, post_kind: PostKind, vote: VoteType) -> int:
        return -1 if (post_kind is PostKind.ANSWER and vote is VoteType.DOWN) else 0

    def accepted_answer_author_delta(self) -> int:
        return 15

    def accepted_answer_acceptor_delta(self) -> int:
        return 2


QAListener = Callable[[QAEvent], None]
ListenerErrorHook = Callable[[QAListener, Exception], None]


# ---------------------------------------------------------------------------
# Internal Mutable Records
# ---------------------------------------------------------------------------


_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


def _clean_tags(tags: Sequence[str]) -> frozenset[str]:
    if isinstance(tags, str):  # a str is also a sequence, so "sql" would become the tags s, q and l
        raise InvalidInputError("tags must be a list of strings, not one string")
    if not tags:
        raise InvalidInputError("at least one tag is required")
    cleaned: set[str] = set()
    for t in tags:
        if not isinstance(t, str) or not t.strip():
            raise InvalidInputError("tags must be non-empty strings")
        cleaned.add(t.strip().lower())
    if len(cleaned) > 5:
        raise InvalidInputError("at most 5 tags per question")
    return frozenset(cleaned)


@dataclass
class _UserRecord:
    user_id: str
    username: str
    raw_reputation: int = 1  # tracked uncapped so undoing a negative vote restores exact history

    @property
    def reputation(self) -> int:
        return max(1, self.raw_reputation)

    def snapshot(self) -> User:
        return User(self.user_id, self.username, self.reputation)


@dataclass
class _PostRecord:
    post_id: str
    kind: PostKind
    author_id: str
    body: str
    created_at: float
    votes: dict[str, VoteType] = field(default_factory=dict)
    comments: list[Comment] = field(default_factory=list)
    score: int = 0


@dataclass
class _AnswerRecord(_PostRecord):
    question_id: str = ""
    accepted: bool = False

    def snapshot(self) -> Answer:
        return Answer(
            answer_id=self.post_id,
            question_id=self.question_id,
            author_id=self.author_id,
            body=self.body,
            score=self.score,
            accepted=self.accepted,
            created_at=self.created_at,
            comments=tuple(self.comments),
        )


@dataclass
class _QuestionRecord(_PostRecord):
    title: str = ""
    tags: frozenset[str] = frozenset()
    answer_ids: list[str] = field(default_factory=list)
    accepted_answer_id: str | None = None
    closed: bool = False


# ---------------------------------------------------------------------------
# Stack Overflow Service
# ---------------------------------------------------------------------------


class QAService:
    def __init__(
        self,
        reputation_policy: ReputationPolicy | None = None,
        clock: Callable[[], float] = time.time,
        on_listener_error: ListenerErrorHook | None = None,
    ) -> None:
        self._rep_policy: ReputationPolicy = reputation_policy or DefaultReputationPolicy()
        self._clock = clock
        self._on_listener_error = on_listener_error

        self._users: dict[str, _UserRecord] = {}
        self._questions: dict[str, _QuestionRecord] = {}
        self._answers: dict[str, _AnswerRecord] = {}
        self._posts: dict[str, _PostRecord] = {}  # unified lookup for voting & comments
        self._tag_index: dict[str, set[str]] = {}
        self._word_index: dict[str, set[str]] = {}
        self._idem: dict[str, tuple[tuple[object, ...], str]] = {}
        self._listeners: list[QAListener] = []
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    def register_user(self, user_id: str, username: str) -> User:
        if not isinstance(user_id, str) or not user_id.strip():
            raise InvalidInputError("user_id must be non-empty")
        if not isinstance(username, str) or not username.strip():
            raise InvalidInputError("username must be non-empty")
        with self._lock:
            if user_id in self._users:
                raise DuplicateError(f"user '{user_id}' already exists")
            rec = _UserRecord(user_id=user_id, username=username.strip())
            self._users[user_id] = rec
            return rec.snapshot()

    def add_listener(self, listener: QAListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def get_user(self, user_id: str) -> User:
        with self._lock:
            return self._require_user_locked(user_id).snapshot()

    def get_question(self, question_id: str) -> Question:
        with self._lock:
            return self._question_snapshot_locked(self._require_question_locked(question_id))

    def post_question(
        self,
        author_id: str,
        title: str,
        body: str,
        tags: Sequence[str],
        idempotency_key: str | None = None,
    ) -> Question:
        if not isinstance(title, str) or not title.strip():
            raise InvalidInputError("title must be non-empty")
        if not isinstance(body, str) or not body.strip():
            raise InvalidInputError("body must be non-empty")
        if idempotency_key is not None and (not isinstance(idempotency_key, str) or not idempotency_key):
            raise InvalidInputError("idempotency_key must be non-empty when provided")
        clean_tags = _clean_tags(tags)
        fp: tuple[object, ...] = ("question", author_id, title.strip(), body.strip(), clean_tags)

        with self._lock:
            self._require_user_locked(author_id)
            if idempotency_key is not None and idempotency_key in self._idem:
                prev_fp, prev_qid = self._idem[idempotency_key]
                if prev_fp != fp:
                    raise IdempotencyConflictError(f"idempotency_key '{idempotency_key}' reused with different details")
                return self._question_snapshot_locked(self._questions[prev_qid])

            qid = f"q-{next(self._seq)}"
            rec = _QuestionRecord(
                post_id=qid,
                kind=PostKind.QUESTION,
                author_id=author_id,
                title=title.strip(),
                body=body.strip(),
                tags=clean_tags,
                created_at=self._clock(),
            )
            self._questions[qid] = rec
            self._posts[qid] = rec
            for tag in clean_tags:
                self._tag_index.setdefault(tag, set()).add(qid)
            for token in _tokenize(rec.title) | _tokenize(rec.body):
                self._word_index.setdefault(token, set()).add(qid)
            if idempotency_key is not None:
                self._idem[idempotency_key] = (fp, qid)
            snap = self._question_snapshot_locked(rec)
            listeners = list(self._listeners)

        self._notify(QAEvent(QAEventKind.QUESTION_POSTED, author_id, qid), listeners)
        return snap

    def post_answer(
        self,
        author_id: str,
        question_id: str,
        body: str,
        idempotency_key: str | None = None,
    ) -> Answer:
        if not isinstance(body, str) or not body.strip():
            raise InvalidInputError("body must be non-empty")
        if idempotency_key is not None and (not isinstance(idempotency_key, str) or not idempotency_key):
            raise InvalidInputError("idempotency_key must be non-empty when provided")
        fp: tuple[object, ...] = ("answer", author_id, question_id, body.strip())

        with self._lock:
            self._require_user_locked(author_id)
            if idempotency_key is not None and idempotency_key in self._idem:
                prev_fp, prev_aid = self._idem[idempotency_key]
                if prev_fp != fp:
                    raise IdempotencyConflictError(f"idempotency_key '{idempotency_key}' reused with different details")
                return self._answers[prev_aid].snapshot()

            q = self._require_question_locked(question_id)
            if q.closed:
                raise QuestionClosedError(f"question '{question_id}' is closed")
            aid = f"a-{next(self._seq)}"
            ans = _AnswerRecord(
                post_id=aid,
                kind=PostKind.ANSWER,
                author_id=author_id,
                question_id=question_id,
                body=body.strip(),
                created_at=self._clock(),
            )
            self._answers[aid] = ans
            self._posts[aid] = ans
            q.answer_ids.append(aid)
            if idempotency_key is not None:
                self._idem[idempotency_key] = (fp, aid)
            snap = ans.snapshot()
            listeners = list(self._listeners)

        self._notify(QAEvent(QAEventKind.ANSWER_POSTED, author_id, aid), listeners)
        return snap

    def add_comment(self, author_id: str, post_id: str, body: str) -> Comment:
        if not isinstance(body, str) or not body.strip():
            raise InvalidInputError("comment body must be non-empty")
        with self._lock:
            self._require_user_locked(author_id)
            post = self._require_post_locked(post_id)
            cid = f"c-{next(self._seq)}"
            comment = Comment(cid, post_id, author_id, body.strip(), self._clock())
            post.comments.append(comment)
            return comment

    def vote(self, voter_id: str, post_id: str, vote_type: VoteType) -> int:
        """Cast or switch a vote atomically; repeating the same vote is an idempotent no-op."""
        if not isinstance(vote_type, VoteType):
            raise InvalidInputError("vote_type must be a VoteType")
        with self._lock:
            voter = self._require_user_locked(voter_id)
            post = self._require_post_locked(post_id)
            if post.author_id == voter_id:
                raise SelfVoteError("users cannot vote on their own posts")
            prev = post.votes.get(voter_id)
            if prev is vote_type:
                return post.score

            # Ask the policy for every number first: if it raises, nothing has changed yet.
            author_change = self._rep_policy.author_vote_delta(post.kind, vote_type)
            voter_change = self._rep_policy.voter_vote_delta(post.kind, vote_type)
            score_change = int(vote_type)
            if prev is not None:
                author_change -= self._rep_policy.author_vote_delta(post.kind, prev)
                voter_change -= self._rep_policy.voter_vote_delta(post.kind, prev)
                score_change -= int(prev)

            post.votes[voter_id] = vote_type
            post.score += score_change
            self._users[post.author_id].raw_reputation += author_change
            voter.raw_reputation += voter_change
            new_score = post.score
            listeners = list(self._listeners)

        self._notify(QAEvent(QAEventKind.POST_VOTED, voter_id, post_id), listeners)
        return new_score

    def unvote(self, voter_id: str, post_id: str) -> int:
        with self._lock:
            voter = self._require_user_locked(voter_id)
            post = self._require_post_locked(post_id)
            prev = post.votes.get(voter_id)
            if prev is None:
                return post.score
            author_change = self._rep_policy.author_vote_delta(post.kind, prev)
            voter_change = self._rep_policy.voter_vote_delta(post.kind, prev)
            del post.votes[voter_id]
            post.score -= int(prev)
            self._users[post.author_id].raw_reputation -= author_change
            voter.raw_reputation -= voter_change
            return post.score

    def accept_answer(self, actor_id: str, question_id: str, answer_id: str) -> Question:
        """Mark one answer accepted; switching acceptance reverses prior acceptance reputation."""
        with self._lock:
            q = self._require_question_locked(question_id)
            if actor_id != q.author_id:
                raise PermissionDeniedError("only the question author can accept an answer")
            ans = self._answers.get(answer_id)
            if ans is None or ans.question_id != question_id:
                raise NotFoundError(f"answer '{answer_id}' not found on question '{question_id}'")
            if q.accepted_answer_id == answer_id:
                return self._question_snapshot_locked(q)

            author_bonus = self._rep_policy.accepted_answer_author_delta()
            acceptor_bonus = self._rep_policy.accepted_answer_acceptor_delta()
            acceptor = self._users[actor_id]

            if q.accepted_answer_id is not None:
                old_ans = self._answers[q.accepted_answer_id]
                old_ans.accepted = False
                if old_ans.author_id != actor_id:
                    self._users[old_ans.author_id].raw_reputation -= author_bonus
                    acceptor.raw_reputation -= acceptor_bonus

            ans.accepted = True
            q.accepted_answer_id = answer_id
            if ans.author_id != actor_id:
                self._users[ans.author_id].raw_reputation += author_bonus
                acceptor.raw_reputation += acceptor_bonus

            snap = self._question_snapshot_locked(q)
            listeners = list(self._listeners)

        self._notify(QAEvent(QAEventKind.ANSWER_ACCEPTED, actor_id, answer_id), listeners)
        return snap

    def close_question(self, actor_id: str, question_id: str) -> Question:
        with self._lock:
            q = self._require_question_locked(question_id)
            if actor_id != q.author_id:
                raise PermissionDeniedError("only the question author can close the question")
            q.closed = True
            return self._question_snapshot_locked(q)

    def search(
        self,
        query: str | None = None,
        tag: str | None = None,
        author_id: str | None = None,
    ) -> list[Question]:
        """Filter questions via tag & word inverted indexes, ranked by score then recency."""
        tokens = _tokenize(query) if query else set()
        if query and not tokens:
            return []  # for example "???": there is no word to look up
        norm_tag = tag.strip().lower() if tag else None

        with self._lock:
            postings = [self._word_index.get(tok, set()) for tok in tokens]
            if norm_tag is not None:
                postings.append(self._tag_index.get(norm_tag, set()))
            postings.sort(key=len)  # start with the rarest term, so the work stays small
            candidate_ids = set(postings[0]) if postings else set(self._questions)
            for hits in postings[1:]:
                candidate_ids &= hits

            matched: list[Question] = []
            for qid in candidate_ids:
                q = self._questions[qid]
                if author_id is not None and q.author_id != author_id:
                    continue
                matched.append(self._question_snapshot_locked(q))

        return sorted(matched, key=lambda q: (-q.score, -q.created_at, q.question_id))

    # -- Internal helpers --

    def _require_user_locked(self, user_id: str) -> _UserRecord:
        u = self._users.get(user_id)
        if u is None:
            raise NotFoundError(f"user '{user_id}' not found")
        return u

    def _require_question_locked(self, question_id: str) -> _QuestionRecord:
        q = self._questions.get(question_id)
        if q is None:
            raise NotFoundError(f"question '{question_id}' not found")
        return q

    def _require_post_locked(self, post_id: str) -> _PostRecord:
        p = self._posts.get(post_id)
        if p is None:
            raise NotFoundError(f"post '{post_id}' not found")
        return p

    def _question_snapshot_locked(self, q: _QuestionRecord) -> Question:
        ans_snaps = tuple(
            sorted(
                (self._answers[aid].snapshot() for aid in q.answer_ids),
                key=lambda a: (not a.accepted, -a.score, a.created_at),
            )
        )
        return Question(
            question_id=q.post_id,
            author_id=q.author_id,
            title=q.title,
            body=q.body,
            tags=q.tags,
            score=q.score,
            accepted_answer_id=q.accepted_answer_id,
            closed=q.closed,
            created_at=q.created_at,
            answers=ans_snaps,
            comments=tuple(q.comments),
        )

    def _notify(self, event: QAEvent, listeners: list[QAListener]) -> None:
        for listener in listeners:
            try:
                listener(event)
            except Exception as exc:
                if self._on_listener_error is not None:
                    try:
                        self._on_listener_error(listener, exc)
                    except Exception:
                        pass


# ---------------------------------------------------------------------------
# Verification Suite
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    from concurrent.futures import ThreadPoolExecutor

    def rejects(error: type[Exception], action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    print("=== 1. Questions, answers, voting, reputation switching, and acceptance ===")
    now = [100.0]
    listener_errors: list[Exception] = []
    qa = QAService(clock=lambda: now[0], on_listener_error=lambda _l, e: listener_errors.append(e))
    qa.add_listener(lambda _e: (_ for _ in ()).throw(RuntimeError("broken feed")))

    qa.register_user("alice", "Alice")
    qa.register_user("bob", "Bob")
    qa.register_user("cara", "Cara")

    q1 = qa.post_question("alice", "How does MVCC work?", "Snapshot isolation in Postgres", ["postgres", "db"], "q-key")
    assert qa.post_question("alice", "How does MVCC work?", "Snapshot isolation in Postgres", ["postgres", "db"], "q-key").question_id == q1.question_id
    rejects(IdempotencyConflictError, lambda: qa.post_question("alice", "Other", "Body", ["db"], "q-key"))

    a1 = qa.post_answer("bob", q1.question_id, "Postgres stores xmin/xmax row versions.", "a-key")
    a2 = qa.post_answer("cara", q1.question_id, "Each transaction sees a consistent snapshot.")
    qa.add_comment("alice", a1.answer_id, "Great detail on xmin/xmax!")

    # Self-vote rejected
    rejects(SelfVoteError, lambda: qa.vote("bob", a1.answer_id, VoteType.UP))

    # Upvote idempotency + switch UP -> DOWN + unvote restores exact reputation
    assert qa.vote("cara", a1.answer_id, VoteType.UP) == 1
    assert qa.vote("cara", a1.answer_id, VoteType.UP) == 1  # idempotent repeat
    assert qa.get_user("bob").reputation == 11  # 1 + 10
    assert qa.vote("cara", a1.answer_id, VoteType.DOWN) == -1
    assert qa.get_user("bob").reputation == 1   # raw=1-2=-1, floored at 1
    assert qa.unvote("cara", a1.answer_id) == 0
    assert qa.get_user("bob").reputation == 1   # raw back to 1
    assert qa.get_user("cara").reputation == 1  # voter downvote -1 reversed cleanly

    # Accept answer a1 (+15 to bob, +2 to alice), then switch to a2 (reverses bob, awards cara)
    rejects(PermissionDeniedError, lambda: qa.accept_answer("bob", q1.question_id, a1.answer_id))
    qa.accept_answer("alice", q1.question_id, a1.answer_id)
    assert qa.get_user("bob").reputation == 16 and qa.get_user("alice").reputation == 3
    q_switched = qa.accept_answer("alice", q1.question_id, a2.answer_id)
    assert q_switched.accepted_answer_id == a2.answer_id
    assert q_switched.answers[0].answer_id == a2.answer_id  # accepted answer sorted first
    assert qa.get_user("bob").reputation == 1
    assert qa.get_user("cara").reputation == 16
    assert qa.get_user("alice").reputation == 3

    # Search by tag & keyword
    assert [q.question_id for q in qa.search(query="postgres snapshot", tag="db")] == [q1.question_id]
    assert qa.search(tag="rust") == [] and qa.search(query="???") == []
    rejects(InvalidInputError, lambda: qa.vote("cara", q1.question_id, 100))  # type: ignore[arg-type]
    rejects(InvalidInputError, lambda: qa.post_question("alice", "T", "B", "sql"))

    # Close question blocks new answers
    qa.close_question("alice", q1.question_id)
    rejects(QuestionClosedError, lambda: qa.post_answer("bob", q1.question_id, "Late answer"))
    assert listener_errors, "broken listener must be isolated"

    class BrokenPolicy(DefaultReputationPolicy):
        def voter_vote_delta(self, post_kind: PostKind, vote: VoteType) -> int:
            raise RuntimeError("policy bug")

    broken = QAService(BrokenPolicy())
    broken.register_user("a", "A")
    broken.register_user("b", "B")
    bq = broken.post_question("a", "Title", "Body", ["x"])
    rejects(RuntimeError, lambda: broken.vote("b", bq.question_id, VoteType.UP))
    assert broken.get_question(bq.question_id).score == 0 and broken.get_user("a").reputation == 1

    print("=== 2. Concurrency: 20 users concurrently vote on the same answer ===")
    race_qa = QAService()
    race_qa.register_user("author", "Author")
    rq = race_qa.post_question("author", "Race question", "Testing votes", ["concurrency"])
    ra = race_qa.post_answer("author", rq.question_id, "Answer body")
    for i in range(20):
        race_qa.register_user(f"v{i}", f"Voter {i}")
    barrier = threading.Barrier(20)

    def cast(i: int) -> None:
        barrier.wait(5)
        # Half vote up twice (idempotent), half vote up then switch down
        race_qa.vote(f"v{i}", ra.answer_id, VoteType.UP)
        if i % 2 == 0:
            race_qa.vote(f"v{i}", ra.answer_id, VoteType.UP)
        else:
            race_qa.vote(f"v{i}", ra.answer_id, VoteType.DOWN)

    with ThreadPoolExecutor(20) as pool:
        list(pool.map(cast, range(20)))
    # 10 UP (+10 each) and 10 DOWN (-2 each) -> score = 0, author rep = 1 + 100 - 20 = 81
    assert race_qa.get_question(rq.question_id).answers[0].score == 0
    assert race_qa.get_user("author").reputation == 81
    print("All Stack Overflow Q&A tests passed!")
