"""
Online Auction / Bidding - SDE-III Machine Coding Solution

One lock per auction: checking a bid and accepting it is a single atomic step, and
busy auctions do not slow each other down. Time is checked on every bid, so a late
background timer can never let a late bid in.
Observers are called outside the lock.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum, auto
import itertools
import logging
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


class AuctionError(Exception):
    """Base error for auctions."""


class AuctionNotFoundError(AuctionError):
    pass


class AuctionClosedError(AuctionError):
    pass


class BidTooLowError(AuctionError):
    pass


class InvalidBidderError(AuctionError):
    pass


class EventType(Enum):
    OUTBID = auto()
    EXTENDED = auto()
    CLOSED = auto()


@dataclass(frozen=True)
class Bid:
    bidder: str
    amount: int  # smallest currency unit, never float


@dataclass(frozen=True)
class AuctionEvent:
    type: EventType
    auction_id: int
    user: Optional[str] = None  # who to tell: the outbid user, or the winner
    amount: Optional[int] = None


@dataclass(frozen=True)
class AuctionResult:
    auction_id: int
    winner: Optional[str]
    price: Optional[int]


@dataclass(frozen=True)
class AuctionRules:
    min_increment: int = 1
    snipe_window_s: float = 30
    extension_s: float = 60


@dataclass
class _Auction:
    auction_id: int
    seller: str
    item: str
    reserve_price: int
    ends_at: float
    rules: AuctionRules
    bids: List[Bid] = field(default_factory=list)  # each accepted bid is higher than the last
    result: Optional[AuctionResult] = None
    lock: threading.Lock = field(default_factory=threading.Lock)


Observer = Callable[[AuctionEvent], None]


class AuctionService:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._auctions: Dict[int, _Auction] = {}
        self._ids = itertools.count(1)
        self._observers: List[Observer] = []
        self._lock = threading.Lock()

    def subscribe(self, observer: Observer) -> None:
        with self._lock:
            self._observers.append(observer)

    def create(self, seller: str, item: str, reserve_price: int, duration_s: float,
               rules: AuctionRules = AuctionRules()) -> int:
        if reserve_price < 0 or duration_s <= 0 or rules.min_increment < 1:
            raise AuctionError("invalid auction settings")
        with self._lock:
            auction_id = next(self._ids)
            self._auctions[auction_id] = _Auction(
                auction_id, seller, item, reserve_price, self._clock() + duration_s, rules)
            return auction_id

    def place_bid(self, auction_id: int, bidder: str, amount: int) -> Bid:
        auction, events = self._get(auction_id), []
        with auction.lock:
            now = self._clock()
            if auction.result or now >= auction.ends_at:
                raise AuctionClosedError(f"auction {auction_id} has ended")
            if bidder == auction.seller:
                raise InvalidBidderError("sellers cannot bid on their own item")
            leader = auction.bids[-1] if auction.bids else None
            minimum = leader.amount + auction.rules.min_increment if leader else 1
            if amount < minimum:
                raise BidTooLowError(f"the bid must be at least {minimum}")
            bid = Bid(bidder, amount)
            auction.bids.append(bid)
            if leader and leader.bidder != bidder:
                events.append(AuctionEvent(EventType.OUTBID, auction_id, leader.bidder, amount))
            if auction.ends_at - now <= auction.rules.snipe_window_s:
                auction.ends_at += auction.rules.extension_s
                events.append(AuctionEvent(EventType.EXTENDED, auction_id))
        self._publish(events)
        return bid

    def close_due(self) -> List[AuctionResult]:
        """Call this from a timer. Running it twice, or from two servers' threads, is safe."""
        with self._lock:
            auctions = list(self._auctions.values())
        closed = []
        for auction in auctions:
            with auction.lock:
                if auction.result or self._clock() < auction.ends_at:
                    continue
                auction.result = result = self._decide(auction)
            closed.append(result)
            self._publish([AuctionEvent(EventType.CLOSED, result.auction_id, result.winner, result.price)])
        return closed

    def leading_bid(self, auction_id: int) -> Tuple[Optional[Bid], float]:
        auction = self._get(auction_id)
        with auction.lock:
            return (auction.bids[-1] if auction.bids else None), auction.ends_at

    @staticmethod
    def _decide(auction: _Auction) -> AuctionResult:
        best = auction.bids[-1] if auction.bids else None
        if best is None or best.amount < auction.reserve_price:
            return AuctionResult(auction.auction_id, None, None)
        return AuctionResult(auction.auction_id, best.bidder, best.amount)

    def _get(self, auction_id: int) -> _Auction:
        with self._lock:
            if auction_id not in self._auctions:
                raise AuctionNotFoundError(str(auction_id))
            return self._auctions[auction_id]

    def _publish(self, events: List[AuctionEvent]) -> None:
        with self._lock:
            observers = list(self._observers)
        for event in events:
            for observer in observers:
                try:
                    observer(event)
                except Exception:
                    logger.exception("auction observer failed")  # the bid already counts


if __name__ == "__main__":
    logger.disabled = True
    now = [0.0]
    events: List[AuctionEvent] = []
    service = AuctionService(clock=lambda: now[0])
    service.subscribe(lambda _e: 1 / 0)  # broken observer
    service.subscribe(events.append)

    def rejects(error: type, action: Callable[[], object]) -> None:
        try:
            action()
        except error:
            return
        raise AssertionError(f"expected {error.__name__}")

    print("=== Bid rules and outbid events ===")
    a = service.create("sam", "Guitar", reserve_price=100, duration_s=300, rules=AuctionRules(min_increment=5))
    service.place_bid(a, "ann", 50)
    rejects(BidTooLowError, lambda: service.place_bid(a, "bob", 54))
    rejects(InvalidBidderError, lambda: service.place_bid(a, "sam", 500))
    rejects(AuctionNotFoundError, lambda: service.place_bid(99, "bob", 1))
    service.place_bid(a, "bob", 120)
    assert events == [AuctionEvent(EventType.OUTBID, a, "ann", 120)]

    print("=== Sniping extends the auction, every time ===")
    now[0] = 269
    service.place_bid(a, "ann", 130)
    assert service.leading_bid(a)[1] == 300  # 31 s left: no extension
    now[0] = 270
    service.place_bid(a, "bob", 140)
    assert service.leading_bid(a)[1] == 360
    now[0] = 359
    service.place_bid(a, "ann", 150)
    assert service.leading_bid(a)[1] == 420

    print("=== A bid at the closing time is late even if the timer has not run ===")
    now[0] = 420
    rejects(AuctionClosedError, lambda: service.place_bid(a, "bob", 999))
    assert service.close_due() == [AuctionResult(a, "ann", 150)]
    assert service.close_due() == []
    assert events[-1] == AuctionEvent(EventType.CLOSED, a, "ann", 150)

    print("=== Reserve not met, or no bids: no winner ===")
    low = service.create("sam", "Vase", 100, 60)
    service.create("sam", "Lamp", 0, 60)
    service.place_bid(low, "ann", 99)
    now[0] += 60
    assert [r.winner for r in service.close_due()] == [None, None]

    print("=== 200 parallel bids: accepted bids only go up, the highest wins ===")
    hot = service.create("sam", "Car", 0, 1000)
    accepted: List[int] = []

    def bid(amount: int) -> None:
        try:
            service.place_bid(hot, f"user{amount}", amount)
            accepted.append(amount)
        except BidTooLowError:
            pass

    threads = [threading.Thread(target=bid, args=((n * 37) % 200 + 1,)) for n in range(200)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    history = [b.amount for b in service._get(hot).bids]
    assert history == sorted(set(history)) and history[-1] == 200
    assert sorted(accepted) == history
    print("Auction system verified!")
