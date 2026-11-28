"""A simulated table for rehearsals and demos, with no cameras.

It plays the human side of the booth: a dealer who follows the next step on /play
and visitors who play (mostly basic strategy, with mistakes at a set rate).
After every physical action it reports what the overhead camera would see, as
the same ``Observation`` the vision pipeline produces, and draws that camera
view with detection boxes.

The simulator never tells the table what happened. The table infers every play
from the observations, exactly as it does with real cameras.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Iterator

from .cards import Card, shuffled_deck
from .rules import HIT, LEAVE, STAND, hand_value
from .strategy import advise
from .table import DEALER, Observation, Table


@dataclass
class Visitor:
    name: str
    mistake_rate: float = 0.15


class VirtualTable:
    def __init__(self, table: Table, visitors: list[Visitor], seed: int = 7, pause_steps: int = 4):
        self.table = table
        self.visitors = {v.name: v for v in visitors}
        self.rng = random.Random(seed)
        self.deck: list[Card] = shuffled_deck(self.rng)
        self.hands: dict[int, list[Card]] = {s.index: [] for s in table.seats}  # cards on the felt per seat
        self.dealer: list[Card] = []
        self.marker: int | str | None = None
        self.pause_steps = pause_steps
        self.action_no = 0  # counts physical actions, so a single step can wait for the next one
        self._last_action = ""
        self._script_iter: Iterator[None] = self._script()

    @property
    def last_action(self) -> str:
        return self._last_action

    @last_action.setter
    def last_action(self, text: str) -> None:
        self._last_action = text
        self.action_no += 1

    # ---- what the camera sees ------------------------------------------

    def observe(self) -> Observation:
        return Observation(seats={k: list(v) for k, v in self.hands.items() if v},
                           dealer=list(self.dealer), marker=self.marker)

    def rename(self, old: str, new: str) -> None:
        """Keep a renamed visitor playing with the same style."""
        if old in self.visitors:
            v = self.visitors.pop(old)
            v.name = new
            self.visitors[new] = v

    def step(self) -> None:
        next(self._script_iter)

    # ---- physical actions ----------------------------------------------

    def _deal(self, where: int | str) -> Card:
        card = self.deck.pop()
        if where == DEALER:
            self.dealer.append(card)
            self.last_action = f"Dealer draws {card.name} for the dealer"
        else:
            self.hands[where].append(card)
            self.last_action = f"Dealer deals {card.name} to {self.table.seats[where].name}"
        return card

    # ---- the script: one physical action per step -----------------------

    def _wait(self, cond) -> Iterator[None]:
        while not cond():
            yield

    def _script(self) -> Iterator[None]:
        t = self.table
        while True:
            yield from self._wait(lambda: t.phase == "dealing")
            if t.shuffle_due:
                self.deck = shuffled_deck(self.rng)
                self.last_action = "Dealer shuffles the deck"
                yield
            order = [s.index for s in t.seats if s.is_agent or s.name in self.visitors]
            for i in order:
                self._deal(i)
                yield
            self._deal(DEALER)
            yield
            for i in order:
                self._deal(i)
                yield

            for i in order:
                self.marker = i if t.seats[i].is_agent else None  # as at the booth: the marker only calls the agent
                self.last_action = f"Dealer puts the marker on {t.seats[i].name}" if t.seats[i].is_agent else f"{t.seats[i].name}'s turn"
                yield
                yield from self._play_seat(i)
            self.marker = None
            self.last_action = "Players done: the dealer draws"
            yield

            while t.phase == "dealer" and t.dealer_needs_card():
                self._deal(DEALER)
                yield
            yield from self._wait(lambda: t.phase == "results")
            for _ in range(self.pause_steps):
                yield
            self.last_action = "Dealer clears the cards"
            for i in self.hands:
                self.hands[i] = []
            self.dealer, self.marker = [], None
            yield

    def _play_seat(self, i: int) -> Iterator[None]:
        t = self.table
        seat = t.seats[i]
        cards = self.hands[i]
        while hand_value(cards)[0] < 21:
            if seat.is_agent:
                yield from self._wait(lambda: t.agent_action is not None or t.current is not seat)
                action = t.agent_action or (LEAVE if seat.hand and seat.hand.left else STAND)
            else:
                action = self._visitor_play(seat.name, cards)
            total = hand_value(cards)[0]
            if action == STAND:   # shown before the next player goes; the agent's call a little longer
                self.last_action = f"{seat.name} says stay on {total}"
                for _ in range(3 if seat.is_agent else 1):
                    yield
                return
            if action == LEAVE:
                self.hands[i] = []
                self.last_action = f"{seat.name} leaves on {total}; the dealer takes the cards away"
                yield
                return
            card = self._deal(i)
            self.last_action = f"{seat.name} says one more: {card.name}"
            yield

    def _visitor_play(self, name: str, cards: list[Card]) -> str:
        play = advise(cards, self.dealer[0], 0.0, can_leave=len(cards) == 2 and self.table.rules.leave).action
        if self.rng.random() < self.visitors[name].mistake_rate:
            play = STAND if play in (HIT, LEAVE) else HIT
        return play

    # ---- the camera view ------------------------------------------------

    def render_svg(self, zones: dict | None = None) -> str:
        """Overhead view with detection boxes, as the camera page shows it."""
        W, H = 1280, 720
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="Helvetica, Arial">',
               f'<rect width="{W}" height="{H}" fill="#0d5c3f"/>',
               f'<ellipse cx="{W/2}" cy="-120" rx="760" ry="700" fill="#0f6b49"/>']
        boxes = []

        def card(x, y, c: Card):
            red = c.suit in "hd"
            sym = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}[c.suit]
            rank = "10" if c.rank == "T" else c.rank
            out.append(f'<rect x="{x}" y="{y}" width="62" height="88" rx="6" fill="#fff" stroke="#333"/>'
                       f'<text x="{x+31}" y="{y+40}" text-anchor="middle" font-size="26" font-weight="700" '
                       f'fill="{"#c62828" if red else "#111"}">{rank}</text>'
                       f'<text x="{x+31}" y="{y+72}" text-anchor="middle" font-size="26" '
                       f'fill="{"#c62828" if red else "#111"}">{sym}</text>')
            boxes.append((x - 3, y - 3, 68, 94, str(c)))

        # dealer zone
        out.append(f'<rect x="440" y="40" width="400" height="140" rx="10" fill="none" stroke="#ffd100" '
                   f'stroke-dasharray="8 6" stroke-width="2"/><text x="450" y="60" fill="#ffd100" font-size="15">dealer</text>')
        for k, c in enumerate(self.dealer):
            card(470 + k * 70, 70, c)
        if self.marker == DEALER:
            out.append('<circle cx="800" cy="160" r="20" fill="#ffd100"/><text x="800" y="165" text-anchor="middle" '
                       'font-size="11" font-weight="700">TURN</text>')
            boxes.append((778, 138, 44, 44, "marker"))

        n = len(self.table.seats)
        for s in self.table.seats:
            x0 = 40 + s.index * (1200 // n)
            w = 1200 // n - 20
            out.append(f'<rect x="{x0}" y="300" width="{w}" height="380" rx="10" fill="none" stroke="#ffd100" '
                       f'stroke-dasharray="8 6" stroke-width="2"/><text x="{x0+10}" y="320" fill="#ffd100" '
                       f'font-size="15">seat {s.index + 1}: {s.name}</text>')
            for k, c in enumerate(self.hands.get(s.index, [])):
                card(x0 + 20 + k * 26, 360 + k * 22, c)
            if self.marker == s.index:
                out.append(f'<circle cx="{x0 + w - 30}" cy="340" r="20" fill="#ffd100"/><text x="{x0 + w - 30}" '
                           f'y="345" text-anchor="middle" font-size="11" font-weight="700">TURN</text>')
                boxes.append((x0 + w - 52, 318, 44, 44, "marker"))

        for x, y, w, h, label in boxes:
            out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="none" stroke="#00e5ff" stroke-width="2"/>'
                       f'<rect x="{x}" y="{y-16}" width="{8 + 7*len(label)}" height="16" fill="#00e5ff"/>'
                       f'<text x="{x+4}" y="{y-4}" font-size="12" fill="#00121a">{label}</text>')
        out.append("</svg>")
        return "".join(out)
