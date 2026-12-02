"""Turn detections into what the table shows, zone by zone.

Two steps, each a plain function or class with no camera involved:

1. ``read_frame``: one frame's detections -> an ``Observation``: the dealer's
   cards, each seat's cards, and where the turn marker is.
2. ``Stabilizer``: count a card in a zone only once it has been seen there in
   most of the recent frames, and drop it only once it has been missing from
   most of them, so a hand passing over the table is ignored. Each card is
   judged on its own: a card partly covered by the next one, and so missed in
   some frames, does not hold back the rest of the hand.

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
LOOSE = "loose"  # cards outside every zone
MARKER_REACH = 0.06  # how close to a zone the marker counts as on it, as a fraction of the frame width
AGENT_MARKER_REACH = 0.3  # the agent's zone: the marker counts for it this far away, if it is the nearest zone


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


def _distance_to(z: Zone, x: float, y: float) -> float:
    """How far a point is from a zone's outline; 0 inside."""
    if z.contains(x, y):
        return 0.0
    best, pts = float("inf"), z.points
    for (ax, ay), (bx, by) in zip(pts, pts[1:] + pts[:1]):
        dx, dy = bx - ax, by - ay
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy or 1.0)))
        best = min(best, ((x - ax - t * dx) ** 2 + (y - ay - t * dy) ** 2) ** 0.5)
    return best


def marker_zone(x: float, y: float, zones: list[Zone], reach: float = MARKER_REACH,
                agent_zone: str | None = None, agent_reach: float = AGENT_MARKER_REACH) -> str | None:
    """Whose turn the marker shows. Inside a seat's or the dealer's zone: that one. The marker only calls
    the agent, so it counts for the agent's zone whenever that zone is the nearest one, up to
    ``agent_reach`` away (config ``vision.agent_marker_reach``, a fraction of the frame width). Next to
    another zone: the nearest within ``reach`` (``vision.marker_reach``). Farther from every zone: nobody."""
    near = [(_distance_to(z, x, y), z.name) for z in zones if z.name == DEALER or seat_number(z.name) is not None]
    if not near:
        return None
    dist, name = min(near)
    if dist <= reach or (name == agent_zone and dist <= agent_reach):
        return name
    return None


def seat_number(zone_name: str | None) -> int | None:
    """"seat2" -> 2; anything else -> None."""
    if zone_name and zone_name.startswith("seat"):
        return int(zone_name[4:])
    return None


def _iou(a: tuple, b: tuple) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def one_name_per_spot(cards: list[Detection], overlap: float = 0.6, near: float = 0.005) -> list[Detection]:
    """One card's corner read as two different cards in the same spot (6H and 6D on one box): keep
    the stronger read. Boxes of different cards in a fanned hand sit side by side and overlap far less."""
    kept: list[Detection] = []
    for d in sorted(cards, key=lambda d: -d.conf):
        def same_spot(k: Detection) -> bool:
            if any(d.box) and any(k.box):
                return _iou(d.box, k.box) >= overlap
            return abs(k.x - d.x) < near and abs(k.y - d.y) < near
        if not any(k.label != d.label and same_spot(k) for k in kept):
            kept.append(d)
    return kept


def read_frame(detections: list[Detection], zones: list[Zone], marker_reach: float = MARKER_REACH,
               agent_seat: int | None = None, agent_marker_reach: float = AGENT_MARKER_REACH) -> Observation:
    """One frame's detections -> what is in each zone."""
    # 1. Merge boxes of the same card, and place each card in its zone.
    boxes_per_card: dict[Card, list[Detection]] = {}
    for d in one_name_per_spot([d for d in detections if kind_of(d.label) == "card"]):
        boxes_per_card.setdefault(parse(d.label), []).append(d)

    cards_in_zone: dict[str, list[tuple[float, Card]]] = {}  # zone -> [(x, card)]
    for card, boxes in boxes_per_card.items():
        x = sum(b.x for b in boxes) / len(boxes)
        y = sum(b.y for b in boxes) / len(boxes)
        zone = zone_of(x, y, zones)
        cards_in_zone.setdefault(zone or LOOSE, []).append((x, card))

    obs = Observation()
    agent_zone = f"seat{agent_seat}" if agent_seat is not None else None
    markers = sorted((d for d in detections if kind_of(d.label) == "marker"), key=lambda d: d.conf)
    for d in markers:  # the most confident one wins
        zone = marker_zone(d.x, d.y, zones, marker_reach, agent_zone, agent_marker_reach)
        obs.marker = DEALER if zone == DEALER else seat_number(zone)

    # 2. Each zone's cards, left to right.
    for zone, cards in cards_in_zone.items():
        in_order = [card for _, card in sorted(cards)]
        if zone == DEALER:
            obs.dealer = in_order
        elif zone == LOOSE:
            obs.loose = in_order
        elif seat_number(zone) is not None:
            obs.seats[seat_number(zone)] = in_order
    return obs


class Stabilizer:
    """Keeps each zone's reading steady.

    Zones are the dealer, each seat, and the turn marker, each judged on its
    own. In a card zone, a card joins the reading when it is in at least
    ``min_hits`` of the last ``window`` frames, and leaves it when it is missing
    from at least ``min_hits`` of them. The marker changes when a new place
    holds for ``min_hits`` of the last ``window`` frames.
    """

    def __init__(self, seats: list[int], window: int = 10, min_hits: int = 7):
        self.keys = [DEALER, MARKER, LOOSE, *seats]
        self.history = {key: deque(maxlen=window) for key in self.keys}
        self.steady: dict = {key: _empty(key) for key in self.keys}
        self.min_hits = min_hits

    def push(self, obs: Observation) -> Observation:
        """Add one frame; return the steady reading of every zone."""
        for key in self.keys:
            history = self.history[key]
            history.append(_zone_value(obs, key))
            if key == MARKER:
                value, hits = Counter(history).most_common(1)[0]
                if hits >= self.min_hits:
                    self.steady[key] = value
            else:
                self.steady[key] = self._cards(history, self.steady[key])
        return self.observation()

    def _cards(self, history: deque, steady: tuple) -> tuple:
        """A card zone's steady cards, left to right."""
        hits = Counter(card for frame in history for card in frame)
        keep = [c for c in steady if len(history) - hits[c] < self.min_hits]  # not missing for long
        new = [c for c, n in hits.items() if n >= self.min_hits and c not in keep]
        if new:
            # The camera changed its mind about a card (6H, then 6D): the new name takes the old one's
            # place instead of joining it, unless recent frames really show that many cards.
            recent = list(history)[-self.min_hits:]
            most = max(len(f) for f in recent)
            latest_hits = Counter(c for f in recent for c in f)
            while len(keep) + len(new) > most:
                gone = [c for c in keep if c not in history[-1]]
                if not gone:
                    break
                keep.remove(min(gone, key=lambda c: latest_hits[c]))
        keep += new
        # Left to right as in the latest frame that shows them all; else the order they came in.
        full = next((f for f in reversed(history) if set(keep) <= set(f)), None)
        return tuple(sorted(keep, key=full.index)) if full else tuple(keep)

    def observation(self) -> Observation:
        seats = {key: list(value) for key, value in self.steady.items() if isinstance(key, int) and value}
        return Observation(seats=seats, dealer=list(self.steady[DEALER]), marker=self.steady[MARKER],
                           loose=list(self.steady[LOOSE]))


def _zone_value(obs: Observation, key):
    """A zone's reading as a hashable value, so equal readings can be counted."""
    if key == DEALER:
        return tuple(obs.dealer)
    if key == MARKER:
        return obs.marker
    if key == LOOSE:
        return tuple(obs.loose)
    return tuple(obs.seats.get(key, []))


def _empty(key):
    return None if key == MARKER else ()
