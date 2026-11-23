"""Find the boxes in a training photo, so nobody draws them by hand.

* **Cards**: you hold up one card and say which one it is. The current card
  model already finds where the card's corners are, even when it names the
  wrong card, so every box it finds is kept and renamed to the card you chose.
* **A hand, overlapped**: you lay the cards one at a time and say which card you
  just added. Boxes at the place of a card already in the hand keep its name;
  the new boxes, which appeared since the last photo, get the new card's name.
  So the model learns your deck the way hands really look in a game.
* **Turn marker**: you photograph the empty table once, then put the marker
  on it. Whatever is new compared with the empty table, and round, is the
  marker.
"""

from __future__ import annotations

from ..vision.detector import Detection
from ..vision.reading import kind_of
from .dataset import Box


def card_boxes(detections: list[Detection], card: str) -> list[Box]:
    """Every card box in the frame, renamed to ``card``. Hold up one card at a time."""
    return [Box(card, *d.box) for d in detections if kind_of(d.label) == "card"]


def marker_boxes(frame, empty_table, label: str = "marker") -> list[Box]:
    """Round, marker-sized things that were not on the empty table."""
    import cv2
    import numpy as np

    h, w = frame.shape[:2]
    if empty_table is None or empty_table.shape != frame.shape:
        return []
    diff = cv2.absdiff(cv2.GaussianBlur(frame, (5, 5), 0), cv2.GaussianBlur(empty_table, (5, 5), 0))
    mask = (diff.max(axis=2) > 40).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for c in contours:
        x, y, bw, bh = cv2.boundingRect(c)
        area = bw * bh / (w * h)
        roundness = cv2.contourArea(c) / (np.pi * (max(bw, bh) / 2) ** 2)  # 1.0 for a perfect disc
        if 0.0002 < area < 0.03 and 0.6 < bw / bh < 1.6 and roundness > 0.6:
            boxes.append(Box(label, x, y, x + bw, y + bh))
    return boxes


HAND_MIN_CONF = 0.15  # proposals weaker than this are noise, not a card corner
HAND_NEAR = 0.02      # a box this close (fraction of the frame width) to a known one is the same corner
MAX_NEW_BOXES = 4     # one card shows at most 4 corner indexes


def hand_boxes(detections: list[Detection], known: list[Box], card: str, width: float) -> tuple[list[Box], int]:
    """The boxes for the next photo of a hand being built, and how many are the new card's.

    ``known``: the hand's boxes so far, with their names. A detection near one of them is that
    card's corner (moved a little, maybe); the others are the card just added. A known box with
    no detection now is covered by the new card, and is simply left out.
    """
    near = HAND_NEAR * width
    boxes, new = [], 0
    for d in detections:
        if kind_of(d.label) != "card" or d.conf < HAND_MIN_CONF:
            continue
        x1, y1, x2, y2 = d.box
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        match = min(known, key=lambda k: abs((k.x1 + k.x2) / 2 - cx) + abs((k.y1 + k.y2) / 2 - cy), default=None)
        if match and abs((match.x1 + match.x2) / 2 - cx) < near and abs((match.y1 + match.y2) / 2 - cy) < near:
            boxes.append(Box(match.label, x1, y1, x2, y2))
        else:
            boxes.append(Box(card, x1, y1, x2, y2))
            new += 1
    return boxes, new

