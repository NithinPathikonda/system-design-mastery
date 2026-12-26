"""
Chess Game Engine - SDE-III Machine Coding Solution

Polymorphism: each piece produces its own candidate moves and attacks.
Command     : MoveCommand knows how to execute and exactly undo itself.
Legality    : play the candidate, reject it if our own king is attacked, undo it.

Attack detection never calls legal-move generation, which avoids infinite recursion.
Not included: draws by repetition, the 50-move rule or insufficient material.
"""

from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, FrozenSet, Iterator, List, NamedTuple, Optional, Type


class ChessError(Exception):
    """Base error for the game."""


class IllegalMoveError(ChessError):
    pass


class GameOverError(ChessError):
    pass


class Color(Enum):
    WHITE = "w"
    BLACK = "b"

    @property
    def other(self) -> Color:
        return Color.BLACK if self is Color.WHITE else Color.WHITE

    @property
    def forward(self) -> int:
        return 1 if self is Color.WHITE else -1

    @property
    def home_rank(self) -> int:
        return 0 if self is Color.WHITE else 7


class Status(Enum):
    ACTIVE = "active"
    CHECK = "check"
    CHECKMATE = "checkmate"
    STALEMATE = "stalemate"


class Square(NamedTuple):
    file: int
    rank: int

    @classmethod
    def parse(cls, text: str) -> Square:
        if len(text) != 2 or text[0] not in "abcdefgh" or text[1] not in "12345678":
            raise IllegalMoveError(f"bad square '{text}'")
        return cls(ord(text[0]) - 97, int(text[1]) - 1)

    def __str__(self) -> str:
        return f"{'abcdefgh'[self.file]}{self.rank + 1}"

    def step(self, df: int, dr: int) -> Optional[Square]:
        f, r = self.file + df, self.rank + dr
        return Square(f, r) if 0 <= f < 8 and 0 <= r < 8 else None


class Move(NamedTuple):
    start: Square
    end: Square
    promotion: str = ""  # one of q r b n

    def __str__(self) -> str:
        return f"{self.start}{self.end}{self.promotion}"


STRAIGHT = ((1, 0), (-1, 0), (0, 1), (0, -1))
DIAGONAL = ((1, 1), (1, -1), (-1, 1), (-1, -1))


@dataclass(frozen=True)
class Piece(ABC):
    color: Color
    letter = "?"

    @abstractmethod
    def attacks(self, board: Board, at: Square) -> Iterator[Square]: ...

    def moves(self, board: Board, at: Square) -> Iterator[Move]:
        for end in self.attacks(board, at):
            target = board.pieces.get(end)
            if target is None or target.color is not self.color:
                yield Move(at, end)


class SlidingPiece(Piece):
    directions = ()

    def attacks(self, board: Board, at: Square) -> Iterator[Square]:
        for df, dr in self.directions:
            square = at.step(df, dr)
            while square is not None:
                yield square
                if square in board.pieces:
                    break
                square = square.step(df, dr)


class Rook(SlidingPiece):
    letter, directions = "r", STRAIGHT


class Bishop(SlidingPiece):
    letter, directions = "b", DIAGONAL


class Queen(SlidingPiece):
    letter, directions = "q", STRAIGHT + DIAGONAL


class SteppingPiece(Piece):
    steps = ()

    def attacks(self, board: Board, at: Square) -> Iterator[Square]:
        for df, dr in self.steps:
            square = at.step(df, dr)
            if square is not None:
                yield square


class Knight(SteppingPiece):
    letter = "n"
    steps = ((1, 2), (2, 1), (2, -1), (1, -2), (-1, -2), (-2, -1), (-2, 1), (-1, 2))


class King(SteppingPiece):
    letter, steps = "k", STRAIGHT + DIAGONAL

    def moves(self, board: Board, at: Square) -> Iterator[Move]:
        yield from super().moves(board, at)
        rank, enemy = self.color.home_rank, self.color.other
        for side, step, empty_files in (("k", 1, (5, 6)), ("q", -1, (3, 2, 1))):
            if self.color.value + side not in board.castling:
                continue
            if any(Square(f, rank) in board.pieces for f in empty_files):
                continue
            # The king may not leave, cross or land on an attacked square.
            if not any(board.is_attacked(Square(4 + step * i, rank), enemy) for i in range(3)):
                yield Move(at, Square(4 + 2 * step, rank))


class Pawn(Piece):
    letter = "p"

    def attacks(self, board: Board, at: Square) -> Iterator[Square]:
        for df in (-1, 1):
            square = at.step(df, self.color.forward)
            if square is not None:
                yield square

    def moves(self, board: Board, at: Square) -> Iterator[Move]:
        ends: List[Square] = []
        one = at.step(0, self.color.forward)
        if one is not None and one not in board.pieces:
            ends.append(one)
            two = one.step(0, self.color.forward)
            if at.rank == self.color.home_rank + self.color.forward and two not in board.pieces:
                ends.append(two)
        for square in self.attacks(board, at):
            target = board.pieces.get(square)
            if (target is not None and target.color is not self.color) or square == board.en_passant:
                ends.append(square)
        for end in ends:
            if end.rank == self.color.other.home_rank:
                yield from (Move(at, end, letter) for letter in "qrbn")
            else:
                yield Move(at, end)


PIECES: Dict[str, Type[Piece]] = {c.letter: c for c in (Pawn, Knight, Bishop, Rook, Queen, King)}


@dataclass
class Board:
    pieces: Dict[Square, Piece] = field(default_factory=dict)
    castling: FrozenSet[str] = frozenset()  # subset of {"wk", "wq", "bk", "bq"}
    en_passant: Optional[Square] = None

    def is_attacked(self, square: Square, by: Color) -> bool:
        return any(piece.color is by and square in piece.attacks(self, at) for at, piece in self.pieces.items())

    def in_check(self, color: Color) -> bool:
        king = next(at for at, p in self.pieces.items() if isinstance(p, King) and p.color is color)
        return self.is_attacked(king, color.other)


ROOK_CORNERS = {Square(7, 0): "wk", Square(0, 0): "wq", Square(7, 7): "bk", Square(0, 7): "bq"}


class MoveCommand:
    """Saves the few things a move changes, so undo is exact and cheap."""

    def __init__(self, board: Board, move: Move) -> None:
        self._board = board
        self.move = move
        self._changed: Dict[Square, Optional[Piece]] = {}
        self._castling, self._en_passant = board.castling, board.en_passant

    def _set(self, square: Square, piece: Optional[Piece]) -> None:
        self._changed.setdefault(square, self._board.pieces.get(square))
        if piece is None:
            self._board.pieces.pop(square, None)
        else:
            self._board.pieces[square] = piece

    def execute(self) -> None:
        board, (start, end, promotion) = self._board, self.move
        self._changed.clear()
        piece = board.pieces[start]
        if isinstance(piece, Pawn) and end == board.en_passant:
            self._set(Square(end.file, start.rank), None)  # the captured pawn is beside us
        self._set(start, None)
        self._set(end, PIECES[promotion](piece.color) if promotion else piece)
        if isinstance(piece, King) and abs(end.file - start.file) == 2:
            old, new = (7, 5) if end.file == 6 else (0, 3)
            self._set(Square(old, start.rank), None)
            self._set(Square(new, start.rank), Rook(piece.color))

        lost = {ROOK_CORNERS[s] for s in (start, end) if s in ROOK_CORNERS}  # rook moved or captured
        if isinstance(piece, King):
            lost |= {piece.color.value + "k", piece.color.value + "q"}
        board.castling = board.castling - lost
        is_double = isinstance(piece, Pawn) and abs(end.rank - start.rank) == 2
        board.en_passant = Square(start.file, (start.rank + end.rank) // 2) if is_double else None

    def undo(self) -> None:
        for square, piece in self._changed.items():
            if piece is None:
                self._board.pieces.pop(square, None)
            else:
                self._board.pieces[square] = piece
        self._board.castling, self._board.en_passant = self._castling, self._en_passant


class Game:
    START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -"

    def __init__(self, fen: str = START) -> None:
        """FEN is the standard one-line text form of a position."""
        rows, turn, castling, en_passant = fen.split()[:4]
        self.board = Board()
        for rank, row in zip(range(7, -1, -1), rows.split("/")):
            file = 0
            for ch in row:
                if ch.isdigit():
                    file += int(ch)
                else:
                    self.board.pieces[Square(file, rank)] = PIECES[ch.lower()](
                        Color.WHITE if ch.isupper() else Color.BLACK)
                    file += 1
        self.board.castling = frozenset(("w" if c.isupper() else "b") + c.lower() for c in castling if c != "-")
        self.board.en_passant = None if en_passant == "-" else Square.parse(en_passant)
        self.turn = Color(turn)
        self._undo: List[MoveCommand] = []
        self._redo: List[MoveCommand] = []

    def legal_moves(self) -> List[Move]:
        legal = []
        for at, piece in list(self.board.pieces.items()):
            if piece.color is not self.turn:
                continue
            for move in list(piece.moves(self.board, at)):
                command = MoveCommand(self.board, move)
                command.execute()
                if not self.board.in_check(self.turn):
                    legal.append(move)
                command.undo()
        return legal

    @property
    def status(self) -> Status:
        in_check = self.board.in_check(self.turn)
        if self.legal_moves():
            return Status.CHECK if in_check else Status.ACTIVE
        return Status.CHECKMATE if in_check else Status.STALEMATE

    def play(self, text: str) -> Status:
        """Coordinate notation: 'e2e4', castling 'e1g1', promotion 'e7e8q'."""
        move = Move(Square.parse(text[:2]), Square.parse(text[2:4]), text[4:])
        legal = self.legal_moves()
        if not legal:
            raise GameOverError(self.status.value)
        if move not in legal:
            raise IllegalMoveError(text)
        self._run(MoveCommand(self.board, move))
        self._redo.clear()  # a new move starts a new future
        return self.status

    def undo(self) -> bool:
        if not self._undo:
            return False
        command = self._undo.pop()
        command.undo()
        self._redo.append(command)
        self.turn = self.turn.other
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._run(self._redo.pop())
        return True

    def _run(self, command: MoveCommand) -> None:
        command.execute()
        self._undo.append(command)
        self.turn = self.turn.other


def perft(game: Game, depth: int) -> int:
    """Counts all move sequences of a given length: the standard test for a move generator."""
    if depth == 0:
        return 1
    total = 0
    for move in game.legal_moves():
        game._run(MoveCommand(game.board, move))
        total += perft(game, depth - 1)
        game.undo()
    game._redo.clear()
    return total


if __name__ == "__main__":
    def rejects(game: Game, move: str) -> None:
        try:
            game.play(move)
        except ChessError:
            return
        raise AssertionError(f"{move} should be illegal")

    print("=== Move counts match the published values ===")
    kiwipete = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq -"
    assert [perft(Game(), d) for d in (1, 2)] == [20, 400]
    assert [perft(Game(kiwipete), d) for d in (1, 2)] == [48, 2039]

    print("=== Checkmate and stalemate ===")
    game = Game()
    for move in ("f2f3", "e7e5", "g2g4"):
        game.play(move)
    assert game.play("d8h4") is Status.CHECKMATE
    rejects(game, "a2a3")
    assert Game("7k/5Q2/6K1/8/8/8/8/8 b - -").status is Status.STALEMATE

    print("=== Castling: moves the rook, not through check, not after the king has moved ===")
    game = Game("4k3/8/8/8/8/8/8/R3K2R w KQ -")
    game.play("e1g1")
    assert isinstance(game.board.pieces[Square.parse("f1")], Rook)
    rejects(Game("4kr2/8/8/8/8/8/8/R3K2R w KQ -"), "e1g1")
    game = Game("4k3/8/8/8/8/8/8/R3K2R w KQ -")
    for move in ("e1e2", "e8e7", "e2e1", "e7e8"):
        game.play(move)
    rejects(game, "e1g1")

    print("=== En passant only right away; promotion; pinned piece ===")
    game = Game("4k3/3p4/8/4P3/8/8/8/4K3 b - -")
    game.play("d7d5")
    game.play("e5d6")
    assert Square.parse("d5") not in game.board.pieces
    game = Game("4k3/3p4/8/4P3/8/8/8/4K3 b - -")
    for move in ("d7d5", "e1e2", "e8e7"):
        game.play(move)
    rejects(game, "e5d6")
    game = Game("7k/P7/8/8/8/8/8/K7 w - -")
    rejects(game, "a7a8")  # must choose a piece
    assert game.play("a7a8q") is Status.CHECK
    rejects(Game("4r2k/8/8/8/8/8/4N3/4K3 w - -"), "e2c3")

    print("=== Undo and redo restore everything ===")
    game = Game("r3k3/8/8/8/8/8/8/R3K2R w KQq -")
    snapshot = lambda: (dict(game.board.pieces), game.board.castling, game.board.en_passant, game.turn)
    before = snapshot()
    game.play("a1a8")  # captures a rook, so two castling rights change
    after = snapshot()
    assert game.undo() and snapshot() == before
    assert game.redo() and snapshot() == after
    game.undo()
    game.play("e1e2")
    assert not game.redo()
    print("Chess engine verified!")
