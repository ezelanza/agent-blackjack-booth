"""Scan the deck once: cut each card out of a photo of the table, straightened, and name it.

The /train page's **Deck** tab uses this. Photograph the empty table, then lay 6 to 8 cards flat,
face up and apart, and photograph again: every new card-shaped thing is cut out and turned
upright, so the generator (``synth.py``) can lay it anywhere, in overlapped hands.

The current card model looks at each card to guess its name (he corrects the wrong ones) and to
show where on the card it finds the corner index; the generator boxes that same place.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import numpy as np

from ..vision.detector import Detection
from ..vision.reading import kind_of

CARD_W, CARD_H = 250, 350           # a straightened card, in pixels (poker cards are 2.5 x 3.5 in)
ASPECT = CARD_W / CARD_H
# Where the corner index (rank and suit) sits, as fractions of the upright card. Replaced by what
# the model finds on the scanned cards, once there are some (see corner_template).
DEFAULT_CORNER = (0.02, 0.02, 0.22, 0.30)


def find_cards(frame, empty_table) -> list[np.ndarray]:
    """The four corners (in frame pixels, clockwise from top-left) of each card on the table."""
    return find_cards_explained(frame, empty_table)[0]


def find_cards_explained(frame, empty_table, rejected: list | None = None) -> tuple[list[np.ndarray], dict[str, int]]:
    """find_cards, plus how many other shapes were seen and why each was left out. With ``rejected``
    (a list), each shape left out is added to it as (x, y, w, h, reason), for the live preview.

    Two ways to find a card, the second when the first finds none:
    1. what changed since the empty-table photo (any card, any surface), and
    2. the card's white face against a darker table (needs no empty-table photo, and keeps working
       when the light or the camera's exposure changed since that photo).
    """
    import cv2

    h, w = frame.shape[:2]
    why: dict[str, int] = {}
    if empty_table is not None and empty_table.shape == frame.shape:
        diff = cv2.absdiff(cv2.GaussianBlur(frame, (5, 5), 0), cv2.GaussianBlur(empty_table, (5, 5), 0))
        mask = (diff.max(axis=2) > 35).astype(np.uint8) * 255
        changed: list = []
        quads = _card_quads(mask, w, h, why, changed)
        if quads:
            if rejected is not None:
                rejected.extend(changed)
            return quads, why
    hsv = cv2.cvtColor(cv2.GaussianBlur(frame, (5, 5), 0), cv2.COLOR_BGR2HSV)
    white = ((hsv[:, :, 1] < 70) & (hsv[:, :, 2] > 150)).astype(np.uint8) * 255
    why = {}
    quads = _card_quads(white, w, h, why, rejected)
    if not quads and empty_table is not None and empty_table.shape != frame.shape:
        why["the camera picture changed size since the empty-table photo"] = 1
    return quads, why


def _card_quads(mask, w: int, h: int, why: dict[str, int], rejected: list | None) -> list[np.ndarray]:
    """Card-shaped blobs in a black-and-white mask, as four corners each; the rest go to ``why``."""
    import cv2

    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    quads = []
    for c in contours:
        area = cv2.contourArea(c) / (w * h)
        if area < 0.00005:
            continue                          # specks: not worth reporting

        def leave_out(reason: str) -> None:
            why[reason] = why.get(reason, 0) + 1
            if rejected is not None:
                rejected.append((*cv2.boundingRect(c), reason))
        if area < 0.0004:
            leave_out("too small")
            continue
        if area > 0.08:
            leave_out("too big (several cards touching, or the light changed)")
            continue
        rect = cv2.minAreaRect(c)
        (rw, rh) = rect[1]
        if min(rw, rh) == 0:
            continue
        ratio = min(rw, rh) / max(rw, rh)
        if not 0.5 < ratio < 0.9:            # card-shaped: 2.5 : 3.5 = 0.71
            leave_out("not card-shaped")
            continue
        if cv2.contourArea(c) / (rw * rh) < 0.75:  # a full rectangle, not two cards touching
            leave_out("two cards touching")
            continue
        quads.append(_order(cv2.boxPoints(rect)))
    return quads


def _order(pts: np.ndarray) -> np.ndarray:
    """Corners as top-left, top-right, bottom-right, bottom-left, with the short side on top."""
    pts = np.array(pts, dtype=np.float32)
    s, d = pts.sum(axis=1), np.diff(pts, axis=1).ravel()
    tl, br, tr, bl = pts[np.argmin(s)], pts[np.argmax(s)], pts[np.argmin(d)], pts[np.argmax(d)]
    quad = np.array([tl, tr, br, bl], dtype=np.float32)
    top, side = np.linalg.norm(quad[1] - quad[0]), np.linalg.norm(quad[3] - quad[0])
    if top > side:  # lying sideways: turn it upright
        quad = np.array([quad[3], quad[0], quad[1], quad[2]], dtype=np.float32)
    return quad


def straighten(frame, quad: np.ndarray) -> np.ndarray:
    """The card, upright, CARD_W x CARD_H."""
    import cv2

    dst = np.array([[0, 0], [CARD_W - 1, 0], [CARD_W - 1, CARD_H - 1], [0, CARD_H - 1]], dtype=np.float32)
    return cv2.warpPerspective(frame, cv2.getPerspectiveTransform(quad, dst), (CARD_W, CARD_H))


def guess(quad: np.ndarray, detections: list[Detection]) -> tuple[str | None, list[tuple[float, float, float, float]]]:
    """The model's most common name for the boxes on this card, and those boxes as fractions of the
    upright card (only the top-left ones: the bottom-right corner is the same, turned around)."""
    import cv2

    dst = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32)
    to_card = cv2.getPerspectiveTransform(quad, dst)
    names, rel = Counter(), []
    for d in detections:
        if kind_of(d.label) != "card":
            continue
        x1, y1, x2, y2 = d.box
        corners = np.array([[[x1, y1]], [[x2, y1]], [[x2, y2]], [[x1, y2]]], dtype=np.float32)
        u = cv2.perspectiveTransform(corners, to_card).reshape(-1, 2)
        ux1, uy1, ux2, uy2 = u[:, 0].min(), u[:, 1].min(), u[:, 0].max(), u[:, 1].max()
        cx, cy = (ux1 + ux2) / 2, (uy1 + uy2) / 2
        if not (0 <= cx <= 1 and 0 <= cy <= 1):
            continue
        names[d.label] += d.conf
        if cx < 0.5 and cy < 0.5:
            rel.append((float(ux1), float(uy1), float(ux2), float(uy2)))
    return (names.most_common(1)[0][0] if names else None), rel


class Deck:
    """The scanned deck: ``<card>.png`` (upright), ``table.jpg`` (the empty table), ``deck.json``."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.meta_file = self.root / "deck.json"

    def meta(self) -> dict:
        try:
            return json.loads(self.meta_file.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return {"card_px": [], "corners": []}

    def save_table(self, empty_table) -> None:
        """A new table (or camera position): keep the scanned card images, forget their size on the
        old table, which a scan on this table measures again."""
        import cv2

        cv2.imwrite(str(self.root / "table.jpg"), empty_table, [cv2.IMWRITE_JPEG_QUALITY, 92])
        m = self.meta()
        m["card_px"] = []
        self.meta_file.write_text(json.dumps(m))

    def measure(self, quads: list[np.ndarray]) -> None:
        """Learn the cards' size on this table from cards found here, even ones already scanned."""
        m = self.meta()
        m["card_px"] = (m["card_px"] + [float(np.linalg.norm(q[3] - q[0])) for q in quads])[-200:]
        self.meta_file.write_text(json.dumps(m))

    def save_card(self, label: str, image, quad: np.ndarray, rel_boxes: list) -> None:
        """Keep the card image, its size on the table, and where the model found its corner."""
        import cv2

        cv2.imwrite(str(self.root / f"{label}.png"), image)
        m = self.meta()
        m["card_px"] = (m["card_px"] + [float(np.linalg.norm(quad[3] - quad[0]))])[-200:]  # height on the table
        m["corners"] = (m["corners"] + [list(b) for b in rel_boxes])[-400:]
        self.meta_file.write_text(json.dumps(m))

    def cards(self) -> list[str]:
        return sorted(p.stem for p in self.root.glob("*.png"))

    def corner_template(self) -> tuple[float, float, float, float]:
        """Where the corner index sits on an upright card: the median of the model's boxes, never
        smaller than DEFAULT_CORNER. The model often boxes the rank alone; a label without the suit
        under it teaches the next model to read the rank and guess the suit (Q of hearts read as QD)."""
        boxes = self.meta()["corners"]
        if len(boxes) < 5:
            return DEFAULT_CORNER
        x1, y1, x2, y2 = (float(v) for v in np.median(np.array(boxes), axis=0))
        d1, e1, d2, e2 = DEFAULT_CORNER
        return (min(x1, d1), min(y1, e1), max(x2, d2), max(y2, e2))

    def card_height_px(self) -> float | None:
        px = self.meta()["card_px"]
        return float(np.median(px)) if px else None
