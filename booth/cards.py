"""Playing cards for a single 52-card deck."""

from __future__ import annotations

import random
from dataclasses import dataclass

RANKS = "23456789TJQKA"
SUITS = "shdc"
_RANK_ALIASES = {"10": "T", "1": "A"}


@dataclass(frozen=True, order=True)
class Card:
    rank: str  # one of RANKS
    suit: str  # one of SUITS

    def __str__(self) -> str:
        return self.rank + self.suit

    @property
    def name(self) -> str:
        """How people write it: 7♠, 10♥, A♦ (never the code 7s)."""
        return ("10" if self.rank == "T" else self.rank) + {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}.get(self.suit.lower(), self.suit)

    @property
    def words(self) -> str:
        """How people say it: 7 of spades, ace of hearts."""
        rank = {"T": "10", "J": "jack", "Q": "queen", "K": "king", "A": "ace"}.get(self.rank, self.rank)
        return f"{rank} of " + {"s": "spades", "h": "hearts", "d": "diamonds", "c": "clubs"}.get(self.suit.lower(), self.suit)

    @property
    def value(self) -> int:
        """Blackjack value; an ace counts 11 here and is reduced in ``hand_value``."""
        if self.rank == "A":
            return 11
        if self.rank in "TJQK":
            return 10
        return int(self.rank)

    @property
    def hilo(self) -> int:
        """Hi-Lo count tag: low cards +1, high cards -1."""
        if self.rank in "23456":
            return 1
        if self.rank in "TJQKA":
            return -1
        return 0


def parse(text: str) -> Card:
    """Parse ``Ah``, ``10d``, ``TD``, ``qs`` and similar labels."""
    t = text.strip()
    if len(t) < 2:
        raise ValueError(f"not a card: {text!r}")
    rank, suit = t[:-1].upper(), t[-1].lower()
    rank = _RANK_ALIASES.get(rank, rank)
    if rank not in RANKS or suit not in SUITS:
        raise ValueError(f"not a card: {text!r}")
    return Card(rank, suit)


def parse_many(items: list[str]) -> list[Card]:
    return [parse(x) for x in items]


def full_deck() -> list[Card]:
    return [Card(r, s) for r in RANKS for s in SUITS]


def shuffled_deck(rng: random.Random | None = None) -> list[Card]:
    deck = full_deck()
    (rng or random.Random()).shuffle(deck)
    return deck
