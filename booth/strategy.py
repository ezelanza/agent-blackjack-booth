"""The math the agent plays from: basic strategy and count deviations.

Three calls: hit ("one more"), stand ("stay"), and leave. Leaving is allowed on
the first two cards and scores -0.5 instead of -1 for a loss (see
``rules.POINTS``), so it pays when the hand loses more than three times in
four. Because the dealer has no hole card, a leave works like early
surrender: it also escapes a dealer blackjack.

Basic strategy is for one deck, dealer stands on soft 17, and no hole card.
The leave table is a simplified early-surrender table: hard 14-16 against a
10, and hard 12-17 against an ace.

Deviations are Hi-Lo index plays: with the true count at or past the index,
the play changes, for example standing on 16 against a 10 once the count is
0 or higher.
"""

from __future__ import annotations

from dataclasses import dataclass

from .cards import Card
from .rules import HIT, LEAVE, STAND, hand_value

H, S, L = HIT, STAND, LEAVE


@dataclass
class Advice:
    action: str
    basic: str               # basic strategy, ignoring the count
    deviation: str | None    # the index play, if the count changed the decision
    reason: str


def _hard_play(t: int, u: int) -> str:
    if t >= 17:
        return S
    if t >= 13:
        return S if u <= 6 else H
    if t == 12:
        return S if 4 <= u <= 6 else H
    return H


def _soft_play(t: int, u: int) -> str:
    if t >= 19:
        return S
    if t == 18:
        return H if u in (9, 10) else S
    return H


def _should_leave(t: int, u: int) -> bool:
    return (u == 10 and 14 <= t <= 16) or (u == 11 and 12 <= t <= 17)


# (hard total, dealer up value) -> (index, play at or above the index, play below)
DEVIATIONS = {
    (16, 10): (0, S, H),
    (15, 10): (4, S, H),
    (16, 9): (5, S, H),
    (12, 3): (2, S, H),
    (12, 2): (3, S, H),
    (13, 2): (-1, S, H),   # hit 13 v 2 below -1
    (12, 4): (0, S, H),
    (12, 5): (-2, S, H),
    (12, 6): (-1, S, H),
    (13, 3): (-2, S, H),
}
LEAVE_DEVIATIONS = {(15, 9): 2}  # leave at or above the index


def advise(cards: list[Card], up: Card, true_count: float, can_leave: bool) -> Advice:
    u = up.value  # 2..11, ace = 11
    total, soft = hand_value(cards)
    tc = f"true count {true_count:+.1f}"
    hand = f"{'soft' if soft else 'hard'} {total} against {up.rank}"

    play = _soft_play(total, u) if soft else _hard_play(total, u)
    basic = L if can_leave and not soft and _should_leave(total, u) else play

    if can_leave and not soft and (total, u) in LEAVE_DEVIATIONS and true_count >= LEAVE_DEVIATIONS[(total, u)]:
        index = LEAVE_DEVIATIONS[(total, u)]
        deviation = f"leave {total} against {up.rank} at true count {index:+d} or higher"
        return Advice(L, basic, deviation, f"{deviation}; basic strategy says {basic} ({tc})")

    action, deviation = basic, None
    if basic != L and not soft and (total, u) in DEVIATIONS:
        index, above, below = DEVIATIONS[(total, u)]
        play = above if true_count >= index else below
        if play != basic:
            when = f"at true count {index:+d} or higher" if play == above else f"below true count {index:+d}"
            action, deviation = play, f"{play} {total} against {up.rank} {when}"

    if deviation:
        reason = f"{deviation}; basic strategy says {basic} ({tc})"
    else:
        reason = f"basic strategy: {action} {hand} ({tc})"
    return Advice(action, basic, deviation, reason)
