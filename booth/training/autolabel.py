"""Find the boxes in a training photo, so nobody draws them by hand.

* **Cards**: you hold up one card and say which one it is. The current card
  model already finds where the card's corners are, even when it names the
  wrong card, so every box it finds is kept and renamed to the card you chose.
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
