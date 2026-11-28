"""Table rules, hand values, and how a hand scores.

Booth rules (all set in ``config.yaml`` under ``rules``):

- One 52-card deck. At the booth the dealer puts the cards back and shuffles before every round
  (``shuffle_every_round``, on unless config.yaml turns it off), so the count starts again at 52.
  With it off, the deck is reshuffled only when fewer than ``reshuffle_below`` cards remain.
- No bets. Each player's turn has two calls: **one more** (take a card) or
  **stay** (keep the hand). With ``leave: true`` there is a third, **leave**
  (give up the hand, on the first two cards only); the booth plays without it.
- No hole card (European style): the dealer takes one face-up card during the
  deal and draws the rest after the players finish. No card is ever face-down,
  so the cameras, the visitors, and the agent all see the same cards.
- The dealer stands on soft 17.

Each hand scores points against the dealer (``POINTS``). Leaving costs half a
loss, so leaving a hand that will probably lose is a real choice.

A **count play** earns ``count_bonus`` more: a call that differs from basic
strategy because of the true count, and matches the index play for that count
(see ``strategy.py``). It rewards the decision, so it counts whatever the hand's
result. The count is on the TV (``/play``), so every player can earn it.

Each round, every visitor's points are compared with the agent's: the higher
score wins that round.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .cards import Card

HIT, STAND, LEAVE = "hit", "stand", "leave"
SAY = {HIT: "One more", STAND: "Stay", LEAVE: "Leave"}  # what the players say at the table

POINTS = {"blackjack": 1.5, "win": 1.0, "push": 0.0, "left": -0.5, "lose": -1.0, "bust": -1.0}


@dataclass
class Rules:
    decks: int = 1
    dealer_hits_soft_17: bool = False
    reshuffle_below: int = 20
    shuffle_every_round: bool = False  # config.yaml default: on (the booth reshuffles before every round)
    count_bonus: float = 0.5  # points for each count play; 0 turns it off
    leave: bool = False       # allow "leave" on the first two cards (off at the booth: one more or stay)
    tiebreak_total: bool = True  # two players who both beat the dealer with equal points: the higher total wins

    @classmethod
    def from_config(cls, cfg: dict[str, Any] | None) -> "Rules":
        cfg = dict(cfg or {})
        cfg.setdefault("shuffle_every_round", True)
        unused = sorted(k for k in cfg if k not in cls.__dataclass_fields__)
        if unused:  # e.g. min_bet from before the game dropped bets
            print(f"config.yaml rules: ignoring {', '.join(unused)}", flush=True)
        return cls(**{k: v for k, v in cfg.items() if k in cls.__dataclass_fields__})


def hand_value(cards: list[Card]) -> tuple[int, bool]:
    """Best total and whether it is soft (an ace still counted as 11)."""
    total = sum(c.value for c in cards)
    aces = sum(c.rank == "A" for c in cards)
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total, aces > 0


def is_blackjack(cards: list[Card]) -> bool:
    return len(cards) == 2 and hand_value(cards)[0] == 21


def dealer_should_draw(cards: list[Card], rules: Rules) -> bool:
    total, soft = hand_value(cards)
    if total < 17:
        return True
    return total == 17 and soft and rules.dealer_hits_soft_17


def outcome(cards: list[Card], left: bool, dealer: list[Card]) -> str:
    """How a finished hand ends against the dealer's finished hand."""
    if left:
        return "left"
    total = hand_value(cards)[0]
    if total > 21:
        return "bust"
    if is_blackjack(dealer):
        return "push" if is_blackjack(cards) else "lose"
    if is_blackjack(cards):
        return "blackjack"
    dealer_total = hand_value(dealer)[0]
    if dealer_total > 21 or total > dealer_total:
        return "win"
    return "push" if total == dealer_total else "lose"


def versus(visitor_points: float, agent_points: float,
           totals: tuple[int, int] | None = None) -> str:
    """One round of the booth game: ``beat``, ``tie``, or ``lost`` (the visitor against the agent).

    ``totals`` (visitor's, agent's) breaks a tie in points, the higher total winning. Give it only when
    both hands beat the dealer (see ``tiebreak``): a 17 that wins beats a 12 that wins, but when both
    lose, both lost.
    """
    diff = visitor_points - agent_points
    if diff == 0 and totals:
        diff = totals[0] - totals[1]
    return "beat" if diff > 0 else "lost" if diff < 0 else "tie"


def tiebreak(a: dict[str, Any], b: dict[str, Any], rules: "Rules") -> tuple[int, int] | None:
    """The two hands' totals when the total may break their tie: both hands won against the dealer
    (a plain win, not a blackjack) and ``rules.tiebreak_total`` is on. Hands are ``Hand.view()`` dicts."""
    if rules.tiebreak_total and a["outcome"] == "win" and b["outcome"] == "win":
        return a["total"], b["total"]
    return None
