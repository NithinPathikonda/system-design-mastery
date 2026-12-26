"""
Snake and Ladder - SDE-III Machine Coding Solution

Snakes and ladders are the same thing: a jump from one cell to another. The board
resolves jump chains when it is built, so cycles are rejected early and each turn is O(1).
Strategy: dice are pluggable and take an injected random source, so games can be replayed.
"""

from __future__ import annotations
from collections import deque
from dataclasses import dataclass
import random
from typing import Deque, Dict, List, Mapping, Optional, Protocol, Sequence


class GameError(Exception):
    """Base error for the game."""


class InvalidBoardError(GameError):
    pass


class GameOverError(GameError):
    pass


class Dice(Protocol):
    def roll(self) -> int: ...


class NormalDice:
    def __init__(self, rng: Optional[random.Random] = None) -> None:
        self._rng = rng or random.Random()

    def roll(self) -> int:
        return self._rng.randint(1, 6)


class CrookedDice(NormalDice):
    """Only even numbers."""

    def roll(self) -> int:
        return self._rng.choice((2, 4, 6))


class MultiDice:
    """Composite: adds up any set of dice."""

    def __init__(self, dice: Sequence[Dice]) -> None:
        if not dice:
            raise GameError("at least one dice is needed")
        self._dice = list(dice)

    def roll(self) -> int:
        return sum(d.roll() for d in self._dice)


class Board:
    def __init__(self, size: int = 100, snakes: Optional[Mapping[int, int]] = None,
                 ladders: Optional[Mapping[int, int]] = None) -> None:
        snakes, ladders = dict(snakes or {}), dict(ladders or {})
        if size < 2:
            raise InvalidBoardError("the board needs at least 2 cells")
        if any(head <= tail for head, tail in snakes.items()):
            raise InvalidBoardError("a snake must go down")
        if any(bottom >= top for bottom, top in ladders.items()):
            raise InvalidBoardError("a ladder must go up")
        if snakes.keys() & ladders.keys():
            raise InvalidBoardError("a cell cannot start both a snake and a ladder")
        jumps = {**snakes, **ladders}
        for start, end in jumps.items():
            if not (1 <= start < size and 1 <= end <= size):
                raise InvalidBoardError(f"invalid jump {start} -> {end}")
        self.size = size
        self._destination = {start: self._follow(start, jumps) for start in jumps}

    @staticmethod
    def _follow(start: int, jumps: Mapping[int, int]) -> int:
        seen, cell = {start}, jumps[start]
        while cell in jumps:
            if cell in seen:
                raise InvalidBoardError(f"endless loop through cell {cell}")
            seen.add(cell)
            cell = jumps[cell]
        return cell

    def land_on(self, cell: int) -> int:
        return self._destination.get(cell, cell)


@dataclass(frozen=True)
class Turn:
    player: str
    rolled: int
    start: int
    end: int


class Game:
    def __init__(self, board: Board, players: Sequence[str], dice: Dice) -> None:
        if not players or len(set(players)) != len(players):
            raise GameError("players must be present and unique")
        self._board = board
        self._dice = dice
        self._queue: Deque[str] = deque(players)
        self.positions: Dict[str, int] = {p: 0 for p in players}  # 0 is off the board
        self.winner: Optional[str] = None

    def play_turn(self) -> Turn:
        if self.winner:
            raise GameOverError(f"{self.winner} already won")
        player = self._queue[0]
        rolled, start = self._dice.roll(), self.positions[player]
        target = start + rolled
        end = self._board.land_on(target) if target <= self._board.size else start  # exact roll to finish
        self.positions[player] = end
        if end == self._board.size:
            self.winner = player
        else:
            self._queue.rotate(-1)
        return Turn(player, rolled, start, end)

    def play(self, max_turns: int = 100_000) -> Optional[str]:
        """The limit matters: with even-only dice a player can be stuck on 99 forever."""
        for _ in range(max_turns):
            if self.play_turn().end == self._board.size:
                return self.winner
        return None


class ScriptedDice:
    def __init__(self, rolls: Sequence[int]) -> None:
        self._rolls = deque(rolls)

    def roll(self) -> int:
        return self._rolls.popleft()


if __name__ == "__main__":
    print("=== Turns, a ladder, a snake, exact finish ===")
    board = Board(20, snakes={15: 4}, ladders={3: 12})
    game = Game(board, ["ann", "bob"], ScriptedDice([3, 5, 3, 6, 6, 6, 6, 6, 2, 3]))
    turns: List[Turn] = [game.play_turn() for _ in range(3)]
    assert turns[0] == Turn("ann", 3, 0, 12)   # ladder
    assert turns[1] == Turn("bob", 5, 0, 5)
    assert turns[2] == Turn("ann", 3, 12, 4)   # snake
    for _ in range(5):
        game.play_turn()  # bob 11, ann 10, bob 17, ann 16, bob needs 3 but rolls 6
    assert game.positions == {"ann": 16, "bob": 17}
    game.play_turn()      # ann 18
    assert game.play_turn().end == 20 and game.winner == "bob"
    try:
        game.play_turn()
        raise AssertionError("game is over")
    except GameOverError:
        pass

    print("=== Bad boards are rejected ===")
    for config in (
        dict(snakes={10: 5}, ladders={5: 10}),            # loop
        dict(snakes={10: 2}, ladders={10: 20}),           # two jumps from one cell
        dict(snakes={5: 10}), dict(ladders={10: 5}),      # wrong direction
        dict(snakes={100: 5}), dict(ladders={90: 101}),   # last cell, outside the board
    ):
        try:
            Board(100, **config)
            raise AssertionError(config)
        except InvalidBoardError:
            pass
    assert Board(100, ladders={5: 20, 20: 40}).land_on(5) == 40  # a chain is fine

    print("=== Dice stay in range; the same seed gives the same game ===")
    rng = random.Random(1)
    assert {NormalDice(rng).roll() for _ in range(500)} == {1, 2, 3, 4, 5, 6}
    assert {CrookedDice(rng).roll() for _ in range(500)} == {2, 4, 6}
    assert {MultiDice([NormalDice(rng)] * 2).roll() for _ in range(2000)} == set(range(2, 13))
    classic = Board(100, snakes={99: 7, 62: 19, 87: 24}, ladders={2: 38, 28: 84, 80: 98})
    results = {Game(classic, ["a", "b", "c"], NormalDice(random.Random(9))).play() for _ in range(3)}
    assert len(results) == 1 and results <= {"a", "b", "c"}

    print("=== A game that cannot be won stops at the turn limit ===")
    assert Game(Board(10, ladders={2: 9, 4: 9, 6: 9}), ["a"], CrookedDice(rng)).play(1000) is None
    print("Snake and Ladder verified!")
