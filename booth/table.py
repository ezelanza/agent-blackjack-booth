"""The round, inferred from what the overhead camera sees. Nobody types anything.

There are no bets. Each observation lists the cards in each seat's zone, the
dealer's cards, and where the turn marker is. The table compares it with what
it already knows and infers what happened:

==============================  =============================================
Camera sees                     Table infers
==============================  =============================================
The first card dealt            A new round; every seat dealt in plays it
A new card on a hand            One more (hit); every hand before it stayed
A hand over 21                  That player busts and loses the round
The marker put on the agent     The agent's turn: every visitor stayed
A new dealer card               Every player hand stayed; the dealer draws
Table cleared of cards          Round over; the next round starts with the next card
==============================  =============================================

The agent sits last. The dealer deals the visitors one more card until each
stays, without telling the table: a stay changes nothing it can see, and the
next player's card shows it. The turn marker is only for the agent: when the
dealer puts it on the agent's spot, the table asks the agent for its call
(again after each card it takes) and shows it on /play; the dealer carries it
out. With ``rules.leave``, a visitor's cards taken away on the first two cards
is a leave.

Because there is one deck, every card is unique. A card seen twice before a
shuffle is a misread, and /play says so.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .cards import Card
from .counting import Count
from .rules import HIT, LEAVE, POINTS, SAY, STAND, Rules, dealer_should_draw, hand_value, is_blackjack, outcome, tiebreak, versus
from .strategy import advise

DEALER = "dealer"


@dataclass
class Observation:
    seats: dict[int, list[Card]] = field(default_factory=dict)  # cards per seat, left to right
    dealer: list[Card] = field(default_factory=list)
    marker: int | str | None = None  # seat index, "dealer", or None if not seen
    loose: list[Card] = field(default_factory=list)  # cards the camera sees outside every zone (between zones)

    def all_cards(self) -> list[Card]:
        return [c for cards in self.seats.values() for c in cards] + list(self.dealer)


@dataclass
class Hand:
    cards: list[Card] = field(default_factory=list)
    done: bool = False
    left: bool = False
    outcome: str | None = None  # blackjack, win, push, left, lose, bust
    actions: list[str] = field(default_factory=list)
    count_plays: list[str] = field(default_factory=list)  # calls the count changed, e.g. "stand 16 against T ..."
    points: float | None = None  # outcome points plus the count bonus, once the round is over

    @property
    def total(self) -> int:
        return hand_value(self.cards)[0]

    @property
    def soft(self) -> bool:
        return hand_value(self.cards)[1]

    @property
    def blackjack(self) -> bool:
        return is_blackjack(self.cards)

    def view(self) -> dict[str, Any]:
        d = asdict(self)
        d["cards"] = [str(c) for c in self.cards]
        d.update(total=self.total, soft=self.soft, blackjack=self.blackjack)
        return d



def _names(names: list[str]) -> str:
    """ "Ana", "Ana and Bo", "Ana, Bo and Cy" """
    return " and ".join(names) if len(names) <= 2 else ", ".join(names[:-1]) + " and " + names[-1]

@dataclass
class Seat:
    index: int
    name: str
    is_agent: bool = False
    hand: Hand | None = None  # None: not in this round
    record: dict[str, int] = field(default_factory=lambda: {"beat": 0, "tie": 0, "lost": 0})  # against the agent
    score: float = 0.0  # every hand's points against the dealer, added up (rules.POINTS, plus count plays)


class Table:
    def __init__(self, players: list[str], agent_name: str = "Ace", agent_seat: int | None = None,
                 rules: Rules | None = None):
        self.rules = rules or Rules()
        names = list(players)
        pos = len(names) if agent_seat is None else min(agent_seat, len(names))
        names.insert(pos, agent_name)
        self.seats = [Seat(i, n, is_agent=(i == pos)) for i, n in enumerate(names)]
        self.agent_seat = pos
        self.count = Count(self.rules.decks)
        self.round_no = 0
        self.log: list[dict[str, Any]] = []
        self.last_round: dict[str, Any] | None = None
        self.marker_seen: int | str | None = None  # where the camera sees the marker now, across rounds
        self._start_round()

    # ---- players and the tally ------------------------------------------

    def rename(self, index: int, name: str) -> str:
        """Give a visitor's seat a new name. Returns the old name."""
        name = " ".join(name.split())
        if not 0 <= index < len(self.seats):
            raise ValueError("no such seat")
        seat = self.seats[index]
        if seat.is_agent:
            raise ValueError(f"{seat.name} is the agent; its name is set in config.yaml")
        if not name or len(name) > 20:
            raise ValueError("a name needs 1 to 20 characters")
        if any(s.name.lower() == name.lower() for s in self.seats if s is not seat):
            raise ValueError(f"{name} is already at the table")
        old, seat.name = seat.name, name
        return old

    def move_agent(self, seat: int) -> None:
        """Seat the agent at ``seat`` (0 = first from the dealer's left), swapping places with the visitor
        there, so only those two change chairs. Names and scores go with each player. Between rounds only."""
        if not 0 <= seat < len(self.seats):
            raise ValueError("no such seat")
        if self.phase != "dealing" or self.dealer or any(s.hand for s in self.seats):
            raise ValueError(f"Move {self.agent.name} between rounds, with no cards on the table")
        old = self.agent_seat
        self.seats[old], self.seats[seat] = self.seats[seat], self.seats[old]
        for i, s in enumerate(self.seats):
            s.index = i
        self.agent_seat = seat

    def reset_scores(self) -> None:
        """Start the tally against the agent again from zero."""
        for s in self.seats:
            s.record = {"beat": 0, "tie": 0, "lost": 0}
            s.score = 0.0

    def restart_round(self) -> None:
        """The dealer's way out when the screen and the table disagree: forget this round's cards
        (back to the deck, so out of the count unless the round was already scored), and deal again.
        Same round number; nothing is scored."""
        if self.phase != "results":
            for c in list(self.on_table):
                self.count.unsee(c)
        self.round_no -= 1
        self._start_round()

    # ---- round lifecycle -------------------------------------------------

    def _start_round(self) -> None:
        self.round_no += 1
        self.phase = "dealing"
        self.dealer: list[Card] = []
        self.on_table: set[Card] = set()
        self.alerts: list[str] = []
        self.warnings: list[str] = []  # live: what is wrong on the table right now, gone once it is fixed
        self.agent_action: str | None = None
        self.agent_cards_on_table = False
        self.agent_called = False  # the dealer put the marker on the agent this round (during play)
        self.marker_off_in_play = False  # the marker was away from the agent at some point during play
        self.shuffle_due = False
        for s in self.seats:
            s.hand = None
        if (self.rules.shuffle_every_round and self.count.seen) or self.count.remaining < self.rules.reshuffle_below:
            self.count.reset()
            self.shuffle_due = True
            self._event(None, "shuffle")

    def _event(self, seat: Seat | None, action: str, **extra: Any) -> None:
        self.log.append({"round": self.round_no, "seat": seat.index if seat else None,
                         "name": seat.name if seat else "Dealer", "action": action, **extra})

    def _alert(self, text: str) -> None:
        if text not in self.alerts:
            self.alerts.append(text)

    @property
    def agent(self) -> Seat:
        return self.seats[self.agent_seat]

    def in_round(self) -> list[Seat]:
        return [s for s in self.seats if s.hand]

    # ---- the agent -------------------------------------------------------

    @property
    def need_agent(self) -> bool:
        """True when it is the agent's turn and it has not made its call yet."""
        return (self.phase == "playing" and self.current is self.agent and self.agent_called
                and self.marker_seen == self.agent_seat and self.agent_action is None)

    def set_agent_action(self, action: str) -> None:
        if self.current is not self.agent:
            return
        legal = self.legal(self.agent)
        if action not in legal:
            action = STAND
        hand = self.agent.hand
        self.agent_action = action
        self._event(self.agent, f"says {SAY[action].lower()}")
        if action == STAND:
            self._stand(self.agent)
        elif action == LEAVE:
            self._leave(self.agent)
        if action != HIT:
            self.agent_action = None
        self._advance()

    def legal(self, seat: Seat) -> list[str]:
        h = seat.hand
        if not h or h.done or len(h.cards) < 2:
            return []
        return [HIT, STAND, LEAVE] if len(h.cards) == 2 and self.rules.leave else [HIT, STAND]

    # ---- turn order ------------------------------------------------------

    @property
    def current(self) -> Seat | None:
        """The seat whose turn it is, while players are playing."""
        if self.phase != "playing":
            return None
        return next((s for s in self.in_round() if not s.hand.done), None)

    def _judge(self, seat: Seat, action: str, cards: list[Card], unseen: Card | None = None) -> None:
        """Record a count play: the call differs from basic strategy and matches the index play.

        ``unseen`` is a card the camera saw in the same reading but that came
        after the call (the card a hit was dealt, or the next player's card),
        so it is left out of the count the call was made with.
        """
        if not self.rules.count_bonus or not self.dealer:
            return
        running, remaining = self.count.running, self.count.remaining
        if unseen is not None and unseen in self.count.seen:
            running, remaining = running - unseen.hilo, remaining + 1
        true_count = running / (max(remaining, 1) / 52)
        adv = advise(cards, self.dealer[0], true_count, can_leave=len(cards) == 2 and self.rules.leave)
        if adv.deviation and action == adv.action:
            seat.hand.count_plays.append(adv.deviation)
            self._event(seat, "makes a count play", play=adv.deviation)

    def _stand(self, seat: Seat, unseen: Card | None = None) -> None:
        hand = seat.hand
        if not hand or hand.done:
            return
        self._judge(seat, STAND, hand.cards, unseen)
        hand.done = True
        hand.actions.append(STAND)
        self._event(seat, "stays", total=hand.total)

    def _leave(self, seat: Seat) -> None:
        hand = seat.hand
        self._judge(seat, LEAVE, hand.cards)
        hand.done = hand.left = True
        hand.actions.append(LEAVE)
        self._event(seat, "leaves", total=hand.total)

    def _stand_before(self, seat_index: int, unseen: Card | None = None) -> None:
        """Every seat before this one stayed."""
        for s in self.in_round():
            if s.index >= seat_index:
                break
            self._stand(s, unseen)

    def _stand_all(self, unseen: Card | None = None) -> None:
        for s in self.in_round():
            self._stand(s, unseen)

    def _advance(self) -> None:
        if self.phase == "playing" and self.current is None:
            self._enter_dealer()

    # ---- observations ----------------------------------------------------

    def observe(self, obs: Observation) -> None:
        self.warnings = [f"{c.name} is between zones. Move it fully into a player's spot or the dealer's spot."
                         for c in obs.loose]
        self._reread(obs)
        seen = obs.all_cards()
        for c in {c for c in seen if seen.count(c) > 1}:
            self._alert(f"The camera reads {c.name} in two places, but the deck has one {c.name}. Check those cards.")
        for c in seen:
            if c not in self.on_table:
                self.on_table.add(c)
                if not self.count.see(c):
                    self._alert(f"{c.name} was already seen since the shuffle. Check the camera's read of that card.")
        self.agent_cards_on_table = bool(obs.seats.get(self.agent_seat))
        # The marker calls the agent only when it is put on (or near) the agent's spot during play: one left
        # there from the deal or the last hand calls nobody until it is lifted and put back. The agent then
        # decides only while the marker is there; the visitors are never assumed done before that.
        on_agent = obs.marker == self.agent_seat
        if self.phase == "playing" and on_agent and self.marker_off_in_play and not self.agent_called:
            self.agent_called = True
            self._event(self.agent, "is called (marker)")
        self.marker_seen = obs.marker
        handler = getattr(self, f"_on_{self.phase}")
        handler(obs)
        if self.phase == "playing" and not on_agent:
            self.marker_off_in_play = True

    def _reread(self, obs: Observation) -> None:
        """The camera changed its mind about a card (6H read as 6D): same zone, no more cards than the
        table already holds there, one known card gone and one new card in its place. That is the same
        card read again, not a new one: swap it in the hand (and the count), whatever the phase.
        Only the dealer's spot: in a fanned seat hand a new card can cover the corner of the card under
        it, and swapping there would turn a real "one more" into a re-read."""
        zones = [(self.dealer, obs.dealer)]
        known_anywhere = set(self.dealer) | {c for s in self.in_round() for c in s.hand.cards}
        for held, now in zones:
            if not held or len(now) > len(held):
                continue
            gone = [c for c in held if c not in now]
            new = [c for c in now if c not in known_anywhere]
            for old, card in zip(gone, new):
                held[held.index(old)] = card
                self.on_table.discard(old)
                self.on_table.add(card)
                self.count.unsee(old)
                self.count.see(card)
                self._event(None, "camera re-read", card=str(card), was=str(old))

    def _new_cards(self, obs: Observation) -> list[tuple[int | str, Card]]:
        """Cards not seen in this round yet, as (seat or "dealer", card), in turn order."""
        known = {c for s in self.seats if s.hand for c in s.hand.cards} | set(self.dealer)
        out = [(si, c) for si in sorted(obs.seats) for c in obs.seats[si] if c not in known]
        return out + [(DEALER, c) for c in obs.dealer if c not in known]

    # dealing

    def _on_dealing(self, obs: Observation) -> None:
        self._take_back(obs)
        for where, card in self._new_cards(obs):
            self.shuffle_due = False
            if where == DEALER:
                # The deal can go in any order. A second dealer card ends the deal only once players
                # already have both cards (the camera missed one); before that it was dealt early by
                # mistake and simply stays in the dealer's hand.
                if self.dealer and self._deal_over_early(card):
                    return
                self.dealer.append(card)
                continue
            if where >= len(self.seats):
                continue
            seat = self.seats[where]
            if not seat.hand:
                seat.hand = Hand()
                self._event(seat, "is dealt in")
            if len(seat.hand.cards) >= 2:
                self._alert(f"{seat.name} has two cards. Finish the deal before anyone takes one more.")
                continue
            seat.hand.cards.append(card)

        if self.dealer and self.agent.hand and all(len(s.hand.cards) >= 2 for s in self.in_round()):
            self.phase = "playing"
            for s in self.in_round():
                if s.hand.blackjack:
                    s.hand.done = True
                    self._event(s, "blackjack")
            self._advance()

    def _deal_over_early(self, card: Card) -> bool:
        """The dealer draws while the screen still shows the deal (the camera missed a player's card).
        The dealer only draws after the players, so the deal and every turn are over: score what is seen."""
        if not self.agent.hand or not any(len(s.hand.cards) >= 2 for s in self.in_round()):
            return False
        short = [s.name for s in self.in_round() if len(s.hand.cards) < 2]
        if short:
            self._alert(f"The camera sees one card for {', '.join(short)}. Scored as seen; check those cards.")
        self.phase = "playing"
        for s in self.in_round():
            if s.hand.blackjack:
                s.hand.done = True
        self._stand_all(unseen=card)
        self._advance()
        self._dealer_card(card)
        return True

    def _take_back(self, obs: Observation) -> None:
        """During the deal, what the camera sees is the truth: nobody has played yet. A card taken
        off the table (a test, a misdeal) leaves its hand and the count, so dealing it again is
        not a second sighting; an emptied hand is no longer dealt in."""
        for s in self.seats:
            if not s.hand:
                continue
            still = obs.seats.get(s.index, [])
            gone = [c for c in s.hand.cards if c not in still]
            for c in gone:
                s.hand.cards.remove(c)
                self._returned(c)
            if not s.hand.cards:
                s.hand = None
        for c in [c for c in self.dealer if c not in obs.dealer]:
            self.dealer.remove(c)
            self._returned(c)

    def _returned(self, card: Card) -> None:
        self.on_table.discard(card)
        self.count.unsee(card)

    # playing

    def _on_playing(self, obs: Observation) -> None:
        if self.agent_called and self.agent.hand:
            self._stand_before(self.agent_seat)  # the marker on the agent: every visitor stayed
            self._advance()

        self._detect_leaves(obs)

        for where, card in self._new_cards(obs):
            if self.phase != "playing":
                if where == DEALER:
                    self._dealer_card(card)
                else:
                    self._alert(f"{card.name} reached a player after the players finished.")
                continue
            if where == DEALER:  # a dealer card ends the players' turns
                self._stand_all(unseen=card)
                self._advance()
                self._dealer_card(card)
                continue
            if where < len(self.seats):
                self._player_card(self.seats[where], card)
        self._advance()

    def _detect_leaves(self, obs: Observation) -> None:
        """A visitor's cards taken off the table, on their turn or before it: they left."""
        if not self.rules.leave:
            return
        cur = self.current
        for s in self.in_round():
            if s.is_agent or s.hand.done or obs.seats.get(s.index) or cur is None or s.index < cur.index:
                continue
            if len(s.hand.cards) != 2:
                self._alert(f"{s.name}'s cards are gone, but a player can leave only on the first two cards. "
                            "Put them back.")
                continue
            self._stand_before(s.index)
            self._leave(s)
            cur = self.current
        self._advance()

    def _player_card(self, seat: Seat, card: Card) -> None:
        hand = seat.hand
        if not hand:
            self._alert(f"{card.name} was dealt to {seat.name}, who is not in this round.")
            return
        if hand.done:
            self._alert(f"{card.name} was dealt to {seat.name}, who already played. Take it back.")
            return
        self._stand_before(seat.index, unseen=card)  # anyone skipped stayed

        if seat.is_agent and self.agent_action is None:
            self._alert(f"Wait for {seat.name}'s call before dealing to it: put the marker on {seat.name}.")
        self._judge(seat, HIT, hand.cards, unseen=card)
        hand.cards.append(card)
        hand.actions.append(HIT)
        self._event(seat, "takes one more", card=str(card), total=hand.total)
        if hand.total > 21:
            hand.done, hand.outcome = True, "bust"
            self._event(seat, "busts", total=hand.total)
        elif hand.total == 21:
            hand.done = True
        if seat.is_agent:
            self.agent_action = None

    # dealer

    def _live_hands(self) -> list[Hand]:
        return [s.hand for s in self.in_round() if s.hand.outcome != "bust" and not s.hand.left]

    def _enter_dealer(self) -> None:
        self.phase = "dealer"
        if not self.dealer_needs_card():
            self._settle()

    def dealer_needs_card(self) -> bool:
        if self.phase != "dealer":
            return False
        live = self._live_hands()
        if not live:
            return False
        if all(h.blackjack for h in live):  # only a dealer blackjack matters now
            return len(self.dealer) < 2 and self.dealer[0].value >= 10
        return dealer_should_draw(self.dealer, self.rules)

    def _on_dealer(self, obs: Observation) -> None:
        for where, card in self._new_cards(obs):
            if where == DEALER:
                self._dealer_card(card)
            else:
                self._alert(f"{card.name} reached a player after the players finished.")

    def _dealer_card(self, card: Card) -> None:
        if self.phase != "dealer":
            return
        if not self.dealer_needs_card():
            self._alert(f"The dealer stands on {hand_value(self.dealer)[0]}; {card.name} is extra.")
            return
        self.dealer.append(card)
        self._event(None, "draws", card=str(card), total=hand_value(self.dealer)[0])
        if not self.dealer_needs_card():
            self._settle()

    # results

    def _settle(self) -> None:
        results = []
        for s in self.in_round():
            h = s.hand
            h.outcome = outcome(h.cards, h.left, self.dealer)
            h.points = POINTS[h.outcome] + self.rules.count_bonus * len(h.count_plays)
            s.score += h.points
            results.append({"seat": s.index, "name": s.name, "is_agent": s.is_agent, "hand": h.view()})
        agent = self.agent.hand
        if agent:
            for r in results:
                if not r["is_agent"]:
                    r["versus_agent"] = versus(r["hand"]["points"], agent.points,
                                               tiebreak(r["hand"], agent.view(), self.rules))
                    self.seats[r["seat"]].record[r["versus_agent"]] += 1
        self.phase = "results"
        self.last_round = {"round": self.round_no, "dealer": [str(c) for c in self.dealer],
                           "dealer_total": hand_value(self.dealer)[0], "dealer_blackjack": is_blackjack(self.dealer),
                           "results": results}
        self._event(None, "settles", total=hand_value(self.dealer)[0])

    def _on_results(self, obs: Observation) -> None:
        if not obs.all_cards():
            self._start_round()

    # ---- views -----------------------------------------------------------

    @property
    def instruction(self) -> str:
        a = self.agent
        if self.phase == "dealing":
            lift = f"Take the marker off {a.name}'s spot. " if self.marker_seen == self.agent_seat else ""
            return lift + self._deal_instruction()
        take_away = (f"Take {a.name}'s cards off the table. "
                     if a.hand and a.hand.left and self.agent_cards_on_table else "")
        if self.phase == "playing":
            seat = self.current
            if seat.is_agent:
                if not self.agent_called:
                    before = [x.name for x in self.seats[:self.agent_seat] if x.hand]
                    return (f"{_names(before)} done? " if before else "") + f"Put the marker on {seat.name} for its call."
                if self.agent_action is None and self.marker_seen != self.agent_seat:
                    return f"Put the marker back on {seat.name} for its next call."
                if self.agent_action is None:
                    return f"{seat.name} is deciding."
                return f"{seat.name} says ONE MORE. Deal {seat.name} one card."
            lift = (f"The marker is by {a.name} since the deal: lift it, and put it back when it's {a.name}'s turn. "
                    if self.marker_seen == self.agent_seat and not self.marker_off_in_play else "")
            # The next player, by the name they chose. The marker stays where it is after the agent's turn.
            if not a.hand or a.hand.done:
                return take_away + f"Play with {seat.name}."
            last_before = not any(x.hand and not x.hand.done for x in self.seats[seat.index + 1:self.agent_seat])
            return (take_away + lift + f"Play with {seat.name}."
                    + (f" Then put the marker on {a.name}'s spot to ask {a.name}." if last_before else ""))
        if self.phase == "dealer":
            return take_away + ("Dealer: draw a card." if self.dealer_needs_card() else "Dealer stands.")
        if self.phase == "results":
            return take_away + "Clear the cards and the marker for the next hand."
        return ""

    def _deal_instruction(self) -> str:
        a = self.agent
        if self.shuffle_due:
            return "Shuffle the deck, then deal."
        if self.dealer and not a.hand:
            return f"Deal {a.name} in: two cards, like every player."
        return "Deal one card to each player, one to the dealer, then a second card to each player."

    def public_state(self) -> dict[str, Any]:
        """Everything on the table. With no hole card, every card is face-up and public."""
        cur = self.current
        return {
            "round": self.round_no, "phase": self.phase,
            "rules": asdict(self.rules),
            "seats": [{"seat": s.index, "name": s.name, "is_agent": s.is_agent, "record": dict(s.record), "score": s.score,
                       "hand": s.hand.view() if s.hand else None} for s in self.seats],
            "dealer": {"cards": [str(c) for c in self.dealer], "total": hand_value(self.dealer)[0]},
            "current": cur.index if cur else None,
            "agent_seat": self.agent_seat, "agent_action": self.agent_action, "agent_called": self.agent_called,
            "marker": self.marker_seen,
            "legal": self.legal(self.agent) if cur is self.agent else [],
            "cards_seen": [str(c) for c in self.count.seen], "cards_remaining": self.count.remaining,
            "shuffle_due": self.shuffle_due,
            "instruction": self.instruction, "alerts": list(self.alerts), "warnings": list(self.warnings),
            "log": [e for e in self.log if e["round"] == self.round_no],
            "last_round": self.last_round,
        }


_VERSUS_TEXT = {"beat": "beats", "tie": "ties with", "lost": "loses to"}
