"""Hi-Lo card counting over one deck.

The camera sees every card, and the deck has one copy of each, so the counter
also catches misreads: a card seen twice before a shuffle cannot be right.
"""

from __future__ import annotations

from .cards import Card


class Count:
    def __init__(self, decks: int = 1):
        self.decks = decks
        self.seen: list[Card] = []
        self.running = 0

    def reset(self) -> None:
        self.seen, self.running = [], 0

    def see(self, card: Card) -> bool:
        """Count a newly seen card. False if this card was already seen since the shuffle."""
        if self.decks == 1 and card in self.seen:
            return False
        self.seen.append(card)
        self.running += card.hilo
        return True

    def unsee(self, card: Card) -> None:
        """A card went back to the deck before it was played (taken back during the deal)."""
        if card in self.seen:
            self.seen.remove(card)
            self.running -= card.hilo

    @property
    def remaining(self) -> int:
        return 52 * self.decks - len(self.seen)

    @property
    def true_count(self) -> float:
        decks_left = max(self.remaining, 1) / 52
        return self.running / decks_left
