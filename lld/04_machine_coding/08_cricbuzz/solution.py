"""
Cricbuzz / Live Score Tracker - SDE-III Machine Coding Solution

Observer     : subscribers receive every ball; a broken one cannot stop scoring.
State machine: an innings or match rejects balls once it is over.
Rule table   : each extra type says whether it is legal, faced and charged to the bowler.

Simplifications: no free hits, follow-on, penalty runs or DLS.
"""

from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Dict, List, Optional, Sequence


class CricketError(Exception):
    """Base error for scoring."""


class InvalidDeliveryError(CricketError):
    pass


class InningsClosedError(CricketError):
    pass


@dataclass(frozen=True)
class MatchFormat:
    name: str
    overs: Optional[int]  # None means unlimited
    innings_per_side: int

    @property
    def max_overs_per_bowler(self) -> Optional[int]:
        return None if self.overs is None else -(-self.overs // 5)


T20 = MatchFormat("T20", 20, 1)
ODI = MatchFormat("ODI", 50, 1)
TEST = MatchFormat("Test", None, 2)


@dataclass(frozen=True)
class ExtraRule:
    penalty: int            # automatic runs
    is_legal: bool          # counts towards the six balls
    is_faced: bool          # counts as a ball faced by the batter
    runs_to_batter: bool    # runs are credited to the batter
    runs_to_bowler: bool    # runs count in the bowler's figures


class Extra(Enum):
    NONE = ExtraRule(0, True, True, True, True)
    WIDE = ExtraRule(1, False, False, False, True)
    NO_BALL = ExtraRule(1, False, True, True, True)
    BYE = ExtraRule(0, True, True, False, False)


class Wicket(Enum):
    BOWLED = "bowled"
    CAUGHT = "caught"
    LBW = "lbw"
    STUMPED = "stumped"
    RUN_OUT = "run out"


ALLOWED_WICKETS = {
    Extra.NONE: set(Wicket),
    Extra.WIDE: {Wicket.STUMPED, Wicket.RUN_OUT},
    Extra.NO_BALL: {Wicket.RUN_OUT},
    Extra.BYE: {Wicket.STUMPED, Wicket.RUN_OUT},
}


@dataclass(frozen=True)
class Delivery:
    bowler: str
    runs: int = 0  # off the bat or run, without the automatic penalty
    extra: Extra = Extra.NONE
    wicket: Optional[Wicket] = None
    out_player: Optional[str] = None  # for run outs; default is the striker


@dataclass
class BatterStats:
    runs: int = 0
    balls: int = 0
    is_out: bool = False

    @property
    def strike_rate(self) -> float:
        return 100 * self.runs / self.balls if self.balls else 0.0


@dataclass
class BowlerStats:
    runs: int = 0
    legal_balls: int = 0
    wickets: int = 0

    @property
    def economy(self) -> float:
        return 6 * self.runs / self.legal_balls if self.legal_balls else 0.0


@dataclass(frozen=True)
class ScoreEvent:
    team: str
    score: str
    overs: str
    commentary: str


@dataclass(frozen=True)
class Team:
    name: str
    players: Sequence[str]


class Innings:
    def __init__(self, batting: Team, bowling: Team, fmt: MatchFormat, target: Optional[int] = None) -> None:
        self.batting, self.bowling = batting, bowling
        self._format = fmt
        self.target = target
        self.runs = self.wickets = self.legal_balls = 0
        self.is_closed = False
        self.batters: Dict[str, BatterStats] = {p: BatterStats() for p in batting.players[:2]}
        self.bowlers: Dict[str, BowlerStats] = {}
        self.striker, self.non_striker = batting.players[0], batting.players[1]
        self._waiting = list(batting.players[2:])
        self._over_bowler: Optional[str] = None
        self._last_over_bowler: Optional[str] = None

    @property
    def overs(self) -> str:
        return f"{self.legal_balls // 6}.{self.legal_balls % 6}"

    @property
    def score(self) -> str:
        return f"{self.runs}/{self.wickets}"

    def declare(self) -> None:
        self._require_open()
        self.is_closed = True

    def bowl(self, ball: Delivery) -> ScoreEvent:
        self._validate(ball)  # reject before changing anything
        rule, striker = ball.extra.value, self.striker
        batter = self.batters[striker]
        bowler = self.bowlers.setdefault(ball.bowler, BowlerStats())
        self._over_bowler = ball.bowler

        total = ball.runs + rule.penalty
        self.runs += total
        batter.balls += rule.is_faced
        batter.runs += ball.runs if rule.runs_to_batter else 0
        bowler.runs += total if rule.runs_to_bowler else 0
        if ball.runs % 2:
            self._swap_ends()
        if ball.wicket:
            self._take_wicket(ball, bowler, striker)
        if rule.is_legal:
            self.legal_balls += 1
            bowler.legal_balls += 1
            if self.legal_balls % 6 == 0:
                self._swap_ends()
                self._last_over_bowler, self._over_bowler = ball.bowler, None
        self._close_if_over()
        return ScoreEvent(self.batting.name, self.score, self.overs, self._describe(ball, striker))

    def _validate(self, ball: Delivery) -> None:
        self._require_open()
        if not 0 <= ball.runs <= 6:
            raise InvalidDeliveryError("runs must be between 0 and 6")
        if ball.bowler not in self.bowling.players:
            raise InvalidDeliveryError(f"{ball.bowler} is not in the bowling side")
        if ball.wicket and ball.wicket not in ALLOWED_WICKETS[ball.extra]:
            raise InvalidDeliveryError(f"cannot be out {ball.wicket.value} on a {ball.extra.name}")
        if ball.out_player is not None:
            if ball.wicket is not Wicket.RUN_OUT or ball.out_player not in (self.striker, self.non_striker):
                raise InvalidDeliveryError("only a batter at the crease can be named, for a run out")
        if self._over_bowler not in (None, ball.bowler):
            raise InvalidDeliveryError("the same bowler must finish the over")
        if self._over_bowler is None:
            if ball.bowler == self._last_over_bowler:
                raise InvalidDeliveryError("a bowler cannot bowl two overs in a row")
            limit, stats = self._format.max_overs_per_bowler, self.bowlers.get(ball.bowler)
            if limit is not None and stats is not None and stats.legal_balls >= limit * 6:
                raise InvalidDeliveryError(f"{ball.bowler} has used all {limit} overs")

    def _require_open(self) -> None:
        if self.is_closed:
            raise InningsClosedError("the innings is over")

    def _swap_ends(self) -> None:
        self.striker, self.non_striker = self.non_striker, self.striker

    def _take_wicket(self, ball: Delivery, bowler: BowlerStats, striker: str) -> None:
        out = ball.out_player or striker
        self.wickets += 1
        self.batters[out].is_out = True
        if ball.wicket is not Wicket.RUN_OUT:
            bowler.wickets += 1
        if not self._waiting:
            return  # all out
        new = self._waiting.pop(0)
        self.batters[new] = BatterStats()
        if self.striker == out:
            self.striker = new
        else:
            self.non_striker = new

    def _close_if_over(self) -> None:
        all_out = self.wickets == len(self.batting.players) - 1
        overs_done = self._format.overs is not None and self.legal_balls == self._format.overs * 6
        chased = self.target is not None and self.runs >= self.target
        self.is_closed = all_out or overs_done or chased

    @staticmethod
    def _describe(ball: Delivery, striker: str) -> str:
        text = f"{ball.bowler} to {striker}: {ball.runs} run(s)"
        if ball.extra is not Extra.NONE:
            text += f", {ball.extra.name.lower().replace('_', ' ')}"
        return text + (f", OUT {ball.wicket.value}" if ball.wicket else "")


Subscriber = Callable[[ScoreEvent], None]


class Match:
    def __init__(self, first: Team, second: Team, fmt: MatchFormat) -> None:
        self._teams, self._format = (first, second), fmt
        self.innings: List[Innings] = [Innings(first, second, fmt)]
        self.result: Optional[str] = None
        self._subscribers: List[Subscriber] = []

    @property
    def current(self) -> Innings:
        return self.innings[-1]

    def subscribe(self, subscriber: Subscriber) -> Callable[[], None]:
        self._subscribers.append(subscriber)
        return lambda: self._subscribers.remove(subscriber)

    def bowl(self, ball: Delivery) -> ScoreEvent:
        if self.result:
            raise InningsClosedError("the match is over")
        event = self.current.bowl(ball)
        self._advance()
        for subscriber in list(self._subscribers):
            try:
                subscriber(event)
            except Exception:
                pass  # production code would log this and drop repeat offenders
        return event

    def declare(self) -> None:
        self.current.declare()
        self._advance()

    def _total(self, team: Team) -> int:
        return sum(i.runs for i in self.innings if i.batting is team)

    def _advance(self) -> None:
        if not self.current.is_closed:
            return
        batting, bowling = self.current.batting, self.current.bowling
        lead = self._total(bowling) - self._total(batting)  # of the side that bats next
        played, total = len(self.innings), 2 * self._format.innings_per_side
        if played == total:
            if lead == 0:
                self.result = "Match tied"
            elif lead < 0:
                left = len(batting.players) - 1 - self.current.wickets
                self.result = f"{batting.name} won by {left} wicket(s)"
            else:
                self.result = f"{bowling.name} won by {lead} run(s)"
        elif played == total - 1 and lead > 0:
            self.result = f"{bowling.name} won by an innings and {lead} run(s)"
        else:
            target = 1 - lead if played == total - 1 else None
            self.innings.append(Innings(bowling, batting, self._format, target))


if __name__ == "__main__":
    india = Team("India", [f"I{i}" for i in range(1, 12)])
    aus = Team("Australia", [f"A{i}" for i in range(1, 12)])

    def rejects(ball: Delivery, on: Match) -> None:
        before = (on.current.score, on.current.overs)
        try:
            on.bowl(ball)
        except CricketError:
            assert (on.current.score, on.current.overs) == before
            return
        raise AssertionError("delivery should be rejected")

    print("=== Extras, strike rotation and figures ===")
    match, feed = Match(india, aus, T20), []
    match.subscribe(lambda _e: 1 / 0)  # broken subscriber
    unsubscribe = match.subscribe(feed.append)
    inn = match.current
    match.bowl(Delivery("A1", 1))                         # I1 scores, I2 on strike
    assert inn.striker == "I2"
    match.bowl(Delivery("A1", 0, Extra.WIDE))             # no ball faced, over not advanced
    match.bowl(Delivery("A1", 4, Extra.NO_BALL))          # 5 to the team, 4 to I2
    match.bowl(Delivery("A1", 2, Extra.BYE))              # not charged to the bowler
    assert (inn.score, inn.overs) == ("9/0", "0.2")
    assert (inn.batters["I2"].runs, inn.batters["I2"].balls) == (4, 2)
    assert inn.bowlers["A1"].runs == 7 and inn.bowlers["A1"].economy == 21.0
    assert inn.batters["I2"].strike_rate == 200.0
    assert len(feed) == 4
    unsubscribe()

    print("=== Illegal deliveries are rejected and change nothing ===")
    rejects(Delivery("A1", 0, Extra.WIDE, Wicket.BOWLED), match)
    rejects(Delivery("A1", 0, Extra.NO_BALL, Wicket.CAUGHT), match)
    rejects(Delivery("A2"), match)          # bowler changed in the middle of an over
    rejects(Delivery("I5"), match)          # wrong side
    rejects(Delivery("A1", 9), match)

    print("=== Wicket, end of over, no two overs in a row ===")
    match.bowl(Delivery("A1", wicket=Wicket.BOWLED))
    assert inn.striker == "I3" and inn.bowlers["A1"].wickets == 1
    match.bowl(Delivery("A1", 1, wicket=Wicket.RUN_OUT, out_player="I1"))
    assert inn.bowlers["A1"].wickets == 1   # run out is not the bowler's wicket
    assert {inn.striker, inn.non_striker} == {"I3", "I4"}
    match.bowl(Delivery("A1"))
    match.bowl(Delivery("A1"))
    assert inn.overs == "1.0" and len(feed) == 4
    rejects(Delivery("A1"), match)

    print("=== Overs run out, target is set, chase wins ===")
    short = MatchFormat("2-over", 2, 1)

    def play_first(m: Match) -> None:
        for bowler in ("A1", "A2"):
            for _ in range(6):
                m.bowl(Delivery(bowler, 1))

    chase = Match(india, aus, short)
    play_first(chase)
    assert chase.current.batting is aus and chase.current.target == 13
    for _ in range(3):
        chase.bowl(Delivery("I1", 6))
        if chase.result:
            break
    assert chase.result == "Australia won by 10 wicket(s)"
    rejects(Delivery("I1"), chase)

    print("=== Bowling quota, defended total, tie ===")
    quota = Match(india, aus, MatchFormat("5-over", 5, 1))
    for bowler in ("A1", "A2"):
        for _ in range(6):
            quota.bowl(Delivery(bowler))
    rejects(Delivery("A1"), quota)
    for runs, expected in ((0, "India won by 12 run(s)"), (1, "Match tied")):
        game = Match(india, aus, short)
        play_first(game)
        for bowler in ("I1", "I2"):
            for _ in range(6):
                game.bowl(Delivery(bowler, runs))
        assert game.result == expected

    print("=== Test match: declaration, and an innings win ===")
    test = Match(india, aus, TEST)
    test.bowl(Delivery("A1", 6))
    test.declare()
    test.declare()  # Australia 0
    assert test.current.batting is india
    test.declare()
    assert test.current.target == 7

    big = Match(india, aus, TEST)
    big.declare()                      # India 0
    big.bowl(Delivery("I1", 4))
    big.declare()                      # Australia 4
    big.declare()                      # India 0 again
    assert big.result == "Australia won by an innings and 4 run(s)"
    print("Cricbuzz verified!")
