"""Turn detections into what the table shows, zone by zone.

Two steps, each a plain function or class with no camera involved:

1. ``read_frame``: one frame's detections -> an ``Observation``: the dealer's
   cards, each seat's cards, and where the turn marker is.
2. ``Stabilizer``: report a zone's reading only once it has held for most of
   the recent frames, so a hand passing over the table is ignored. Each zone
   is judged on its own, so a card flickering in one seat does not hold back
   the others.

A card model usually finds a card's two corner indexes, so one card can give
two boxes. With one deck every card is unique, so boxes with the same label
are merged into one card. Cards in a zone are listed left to right.
"""

from __future__ import annotations

from collections import Counter, deque

from ..cards import Card, parse
from ..table import DEALER, Observation
from .detector import Detection
from .zones import Zone

MARKER = "marker"


def kind_of(label: str) -> str:
    """What a model label means: "card", "marker", or "unknown"."""
    if label == MARKER:
        return "marker"
    try:
        parse(label)
        return "card"
    except ValueError:
        return "unknown"


def zone_of(x: float, y: float, zones: list[Zone]) -> str | None:
    """Name of the zone that contains the point, or None."""
    return next((z.name for z in zones if z.contains(x, y)), None)


def seat_number(zone_name: str | None) -> int | None:
    """"seat2" -> 2; anything else -> None."""
    if zone_name and zone_name.startswith("seat"):
        return int(zone_name[4:])
    return None


def read_frame(detections: list[Detection], zones: list[Zone]) -> Observation:
    """One frame's detections -> what is in each zone."""
    # 1. Merge boxes of the same card, and place each card in its zone.
    boxes_per_card: dict[Card, list[Detection]] = {}
    for d in detections:
        if kind_of(d.label) == "card":
            boxes_per_card.setdefault(parse(d.label), []).append(d)

    cards_in_zone: dict[str, list[tuple[float, Card]]] = {}  # zone -> [(x, card)]
    for card, boxes in boxes_per_card.items():
        x = sum(b.x for b in boxes) / len(boxes)
        y = sum(b.y for b in boxes) / len(boxes)
        zone = zone_of(x, y, zones)
        if zone:
            cards_in_zone.setdefault(zone, []).append((x, card))

    obs = Observation()
    for d in detections:
        if kind_of(d.label) == "marker":
            zone = zone_of(d.x, d.y, zones)
            obs.marker = DEALER if zone == DEALER else seat_number(zone)

    # 2. Each zone's cards, left to right.
    for zone, cards in cards_in_zone.items():
        in_order = [card for _, card in sorted(cards)]
        if zone == DEALER:
            obs.dealer = in_order
        elif seat_number(zone) is not None:
            obs.seats[seat_number(zone)] = in_order
    return obs


class Stabilizer:
    """Keeps each zone's reading steady.

    A zone's reading changes only when the new reading appears in at least
    ``min_hits`` of the last ``window`` frames. Zones are the dealer, each
    seat, and the turn marker, each judged on its own.
    """

    def __init__(self, seats: list[int], window: int = 10, min_hits: int = 7):
        self.keys = [DEALER, MARKER, *seats]
        self.history = {key: deque(maxlen=window) for key in self.keys}
        self.steady: dict = {key: _empty(key) for key in self.keys}
        self.min_hits = min_hits

    def push(self, obs: Observation) -> Observation:
        """Add one frame; return the steady reading of every zone."""
        for key in self.keys:
            history = self.history[key]
            history.append(_zone_value(obs, key))
            value, hits = Counter(history).most_common(1)[0]
            if hits >= self.min_hits:
                self.steady[key] = value
        return self.observation()

    def observation(self) -> Observation:
        seats = {key: list(value) for key, value in self.steady.items() if isinstance(key, int) and value}
        return Observation(seats=seats, dealer=list(self.steady[DEALER]), marker=self.steady[MARKER])


def _zone_value(obs: Observation, key):
    """A zone's reading as a hashable value, so equal readings can be counted."""
    if key == DEALER:
        return tuple(obs.dealer)
    if key == MARKER:
        return obs.marker
    return tuple(obs.seats.get(key, []))


def _empty(key):
    return None if key == MARKER else ()
