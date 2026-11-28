"""Generate training photos: the scanned deck, dealt in overlapped hands on the booth's own table.

Usage (the /train page runs this for you)::

    .venv/bin/python -m booth.training.synth [--n 1200]

It reads the scanned deck (``datasets/deck``: each card upright, the empty table, and where the
corner index sits), the zones (``zones.yaml``), and writes ``synth_*`` photos into
``datasets/cards``, next to the real ones, so **Train cards** uses both. Each run replaces the
previous ``synth_*`` photos.

Each photo is one zone, cut the way the booth reads it (the zone's box, a little larger), with a
hand of 1 to 4 cards, staggered or in an abanico (fanned around a point near the bottom). Because the generator places every card, it knows exactly where each
corner index is; a corner mostly covered by a later card is not labelled. Light, blur and noise
vary from photo to photo.
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

import numpy as np

from ..config import HOME, load_config
from ..vision.zones import load_zones
from .dataset import CARD_CLASSES
from .deck import CARD_H, CARD_W, Deck

DATASETS = HOME / "datasets"
MIN_VISIBLE = 0.65   # a corner index at least this visible is labelled
MARGIN = 0.03        # the same margin the camera adds around each zone (camera._regions)


def _regions(zones) -> list[tuple[str, tuple[float, float, float, float], object]]:
    out = []
    for z in zones:
        if z.name == "felt":
            continue
        xs, ys = [p[0] for p in z.points], [p[1] for p in z.points]
        out.append((z.name, (max(0.0, min(xs) - MARGIN), max(0.0, min(ys) - MARGIN),
                             min(1.0, max(xs) + MARGIN), min(1.0, max(ys) + MARGIN)), z))
    return out


def _corner_boxes(template) -> list[np.ndarray]:
    """Both corner indexes of an upright card, as 4 points each, in card pixels."""
    x1, y1, x2, y2 = template
    tl = np.array([[x1, y1], [x2, y1], [x2, y2], [x1, y2]]) * [CARD_W, CARD_H]
    br = np.array([[1 - x2, 1 - y2], [1 - x1, 1 - y2], [1 - x1, 1 - y1], [1 - x2, 1 - y1]]) * [CARD_W, CARD_H]
    return [tl, br]


def _augment(img, rng: random.Random):
    import cv2

    img = img.astype(np.float32)
    img = img * rng.uniform(0.7, 1.25) + rng.uniform(-25, 25)          # contrast, brightness
    img = img * np.array([rng.uniform(0.9, 1.1) for _ in range(3)])   # a little colour cast
    img = np.clip(img, 0, 255).astype(np.uint8)
    if rng.random() < 0.5:
        k = rng.choice([3, 5])
        img = cv2.GaussianBlur(img, (k, k), 0)
    if rng.random() < 0.4:
        noise = np.random.default_rng(rng.randrange(1 << 30)).normal(0, rng.uniform(3, 9), img.shape)
        img = np.clip(img + noise, 0, 255).astype(np.uint8)
    return img


def make_one(table, cards: dict, template, card_h: float, region, zone, rng: random.Random,
             focus: list[str] | None = None):
    """One photo of one zone: (image, [(class_id, cx, cy, w, h) normalised])."""
    import cv2

    H, W = table.shape[:2]
    rx1, ry1, rx2, ry2 = int(region[0] * W), int(region[1] * H), int(region[2] * W), int(region[3] * H)
    canvas = table[ry1:ry2, rx1:rx2].copy()
    ch, cw = canvas.shape[:2]
    if ch < 40 or cw < 40:
        return None
    scale = card_h * rng.uniform(0.92, 1.08) / CARD_H                  # the card's size on this table
    n = rng.choices([1, 2, 3, 4], weights=[1, 4, 3, 1])[0]
    if focus:  # every hand has one or more of these cards, anywhere in the hand (on top, or partly covered)
        m = rng.randint(1, min(n, len(focus)))
        hand = rng.sample(sorted(focus), m) + rng.sample(sorted(c for c in cards if c not in focus), n - m)
        rng.shuffle(hand)
    else:
        hand = rng.sample(sorted(cards), n)
    # where the hand starts: a point inside the zone, in canvas pixels
    zx = [p[0] * W - rx1 for p in zone.points]
    zy = [p[1] * H - ry1 for p in zone.points]
    x0 = rng.uniform(min(zx) + 0.2 * (max(zx) - min(zx)), min(zx) + 0.55 * (max(zx) - min(zx)))
    y0 = rng.uniform(min(zy) + 0.25 * (max(zy) - min(zy)), min(zy) + 0.7 * (max(zy) - min(zy)))
    base_angle = rng.uniform(-25, 25)
    # Two ways hands lie on a table: staggered (each card slid sideways), or an abanico (a fan:
    # the cards turn around one point near their bottom, each a few more degrees, corners on an arc).
    fan = rng.random() < 0.5
    fan_step = rng.uniform(8, 20) * rng.choice([-1, 1])
    step = (rng.uniform(0.18, 0.32) * CARD_W * scale, rng.uniform(-0.08, 0.10) * CARD_H * scale)
    placed = []   # (label, corner polygons in canvas pixels, card mask)
    for i, label in enumerate(hand):
        if fan:
            # all cards share a pivot 10% above their bottom edge, at the card's middle
            angle = base_angle - (i - (n - 1) / 2) * fan_step + rng.uniform(-2, 2)
            pivot = (CARD_W / 2, CARD_H * 0.9)
            M = cv2.getRotationMatrix2D(pivot, angle, scale)
            M[0, 2] += x0 - pivot[0]
            M[1, 2] += y0 + 0.4 * CARD_H * scale - pivot[1]
        else:
            angle = base_angle + rng.uniform(-8, 8)
            cx, cy = x0 + i * step[0], y0 + i * step[1]
            M = cv2.getRotationMatrix2D((CARD_W / 2, CARD_H / 2), angle, scale)
            M[0, 2] += cx - CARD_W / 2
            M[1, 2] += cy - CARD_H / 2
        card = cards[label]
        warped = cv2.warpAffine(card, M, (cw, ch), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        mask = cv2.warpAffine(np.full((CARD_H, CARD_W), 255, np.uint8), M, (cw, ch))
        canvas[mask > 127] = warped[mask > 127]
        corners = [cv2.transform(poly.reshape(-1, 1, 2).astype(np.float32), M).reshape(-1, 2)
                   for poly in _corner_boxes(template)]
        placed.append((label, corners, mask))
    labels = []
    for i, (label, corners, _mask) in enumerate(placed):
        above = np.zeros((ch, cw), np.uint8)
        for _l, _c, m in placed[i + 1:]:
            above |= (m > 127).astype(np.uint8)
        for poly in corners:
            region_mask = np.zeros((ch, cw), np.uint8)
            cv2.fillPoly(region_mask, [poly.astype(np.int32)], 1)
            area = region_mask.sum()
            if area < 12:
                continue
            visible = (region_mask & (1 - above)).sum() / area
            if visible < MIN_VISIBLE:
                continue
            x1, y1 = np.clip(poly.min(axis=0), 0, [cw - 1, ch - 1])
            x2, y2 = np.clip(poly.max(axis=0), 0, [cw - 1, ch - 1])
            if x2 - x1 < 3 or y2 - y1 < 3:
                continue
            labels.append((CARD_CLASSES.index(label), (x1 + x2) / 2 / cw, (y1 + y2) / 2 / ch, (x2 - x1) / cw, (y2 - y1) / ch))
    return _augment(canvas, rng), labels


def generate(n: int, datasets: Path = DATASETS, seed: int | None = None, focus: str | list[str] | None = None,
             out: Path | None = None, prefix: str = "synth_") -> int:
    """``n`` photos into ``out`` (default ``datasets/cards``), replacing earlier ``<prefix>*`` photos there.
    With ``focus`` (a card or a list of cards), every hand includes at least one of them (to retrain just those)."""
    if isinstance(focus, str):
        focus = [focus]
    import cv2

    deck = Deck(datasets / "deck")
    names = deck.cards()
    table = cv2.imread(str(deck.root / "table.jpg"))
    if table is None:
        sys.exit("No empty-table photo yet: scan the deck on the Whole deck tab of /train first.")
    if len(names) < 10:
        sys.exit(f"Only {len(names)} cards scanned; scan at least 10 (all 52 is best) on the Whole deck tab.")
    cfg = load_config()
    zones = list(load_zones(HOME / cfg["vision"].get("zones_file", "zones.yaml"), cfg["vision"].get("zones")).values())
    regions = _regions(zones)
    if not regions:
        sys.exit("No zones: draw them on the Zones tab of /train first.")
    card_h = deck.card_height_px()
    if not card_h:
        sys.exit("The cards' size on this table isn't known yet: lay 6 to 8 cards and click Find the cards once "
                 "(after a new empty-table photo, the size is measured again).")
    template = deck.corner_template()
    cards = {k: cv2.imread(str(deck.root / f"{k}.png")) for k in names}
    unscanned = [c for c in focus or [] if c not in names]
    if unscanned:
        sys.exit(f"{', '.join(unscanned)} isn't scanned yet: scan it on the Some cards tab first.")
    out = out or datasets / "cards"
    for split in ("train", "val"):
        (out / "images" / split).mkdir(parents=True, exist_ok=True)
        (out / "labels" / split).mkdir(parents=True, exist_ok=True)
    for old in list(out.glob(f"images/*/{prefix}*.jpg")) + list(out.glob(f"labels/*/{prefix}*.txt")):
        old.unlink()
    rng = random.Random(seed)
    print(f"Generating {n} photos from {len(names)} scanned cards, {len(regions)} zones, "
          f"card height {card_h:.0f}px, corner {tuple(round(v, 2) for v in template)}", flush=True)
    made = 0
    while made < n:
        name, region, zone = rng.choice(regions)
        one = make_one(table, cards, template, card_h, region, zone, rng, focus)
        if not one or not one[1]:
            continue
        img, labels = one
        split = "val" if made % 10 == 9 else "train"
        stem = f"{prefix}{made:05d}"
        cv2.imwrite(str(out / "images" / split / f"{stem}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 90])
        (out / "labels" / split / f"{stem}.txt").write_text(
            "\n".join(f"{c} {x:.6f} {y:.6f} {w:.6f} {h:.6f}" for c, x, y, w, h in labels) + "\n")
        made += 1
        if made % 100 == 0:
            print(f"  {made} of {n}", flush=True)
    print(f"Done: {made} photos in {out}." + (" Now click Train cards." if prefix == "synth_" else ""), flush=True)
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--n", type=int, default=1200, help="how many photos (default 1200: about 30-60 min to train on a NUC)")
    parser.add_argument("--seed", type=int, default=None)
    generate(parser.parse_args().n, seed=parser.parse_args().seed)


if __name__ == "__main__":
    main()
