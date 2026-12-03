"""Train the turn marker from ONE photo: cut it out against the empty table, then generate the photos.

Usage (the /train page runs this for you)::

    .venv/bin/python -m booth.training.marker_synth [--n 300]

``scan()`` (called by the page) takes the camera frame with the marker lying on the table and the
empty-table photo, finds what changed, and keeps the marker as a cut-out with its own mask
(``datasets/marker_scan/marker.png``, plus the empty table as ``table.jpg``).

``generate()`` writes ``synth_*`` photos into ``datasets/marker``, next to any real ones, so
**Train marker** uses both. Each photo is the whole empty table, as the camera sees it, with the
marker pasted in and around every seat's zone, evenly, so the model reads it in whichever seat the agent
sits (``table.agent_seat``, or **Ace plays** on /play) without training again after a move. It is turned and scaled a little, and the light, blur and noise vary. Some photos also get
scanned cards (from the Whole deck tab) as distractors, and some have no marker at all, so the model also
learns what is not a marker. Each run replaces the previous ``synth_*`` photos.
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

import numpy as np

from ..config import HOME, load_config
from ..vision.zones import load_zones
from .synth import _augment

DATASETS = HOME / "datasets"
SCAN = DATASETS / "marker_scan"
NO_MARKER = 0.12   # share of photos with no marker (negatives)
DISTRACTORS = 0.5  # share of photos that also get a few scanned cards


def scan(frame, empty_table, out: Path = SCAN, at: tuple[float, float] | None = None) -> dict:
    """Cut the marker out of ``frame`` against ``empty_table``; save it. Raises ValueError with a reason.

    ``at`` is where the dealer clicked the marker in the picture (fractions of width and height). Then
    only the change under the click is the marker, and anything else that changed on the table is
    ignored. Without it, the marker must be the only thing that changed."""
    import cv2

    if empty_table is None:
        raise ValueError("photograph the empty table first")
    if frame is None:
        raise ValueError("no camera picture yet")
    if frame.shape != empty_table.shape:
        raise ValueError("the camera picture changed size: photograph the empty table again")
    diff = cv2.absdiff(cv2.GaussianBlur(frame, (5, 5), 0), cv2.GaussianBlur(empty_table, (5, 5), 0))
    mask = (diff.max(axis=2) > 35).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    h, w = frame.shape[:2]
    blobs = [c for c in contours if cv2.contourArea(c) > 0.0002 * w * h]
    if not blobs:
        raise ValueError("no marker found: put it on the table, inside the camera's view")
    if at is not None:
        px, py = at[0] * w, at[1] * h
        reach = 0.03 * w  # a click just beside the marker's edge still picks it
        dist = [(-cv2.pointPolygonTest(c, (px, py), True), c) for c in blobs]  # <= 0: the click is inside
        near = [(d, c) for d, c in dist if d <= reach]
        if not near:
            raise ValueError("nothing changed where you clicked: click right on the marker, "
                             "or photograph the empty table again without it")
        biggest = min(near, key=lambda dc: dc[0])[1]
        if cv2.contourArea(biggest) > 0.05 * w * h:
            raise ValueError("what you clicked is too big to be the marker (it touches something else, or the light "
                             "changed there): move the marker apart, or photograph the empty table again")
    else:
        biggest = max(blobs, key=cv2.contourArea)
        if cv2.contourArea(biggest) > 0.05 * w * h:
            raise ValueError("too much changed since the empty-table photo: click the marker in the picture instead")
        others = [c for c in blobs if c is not biggest and cv2.contourArea(c) > 0.3 * cv2.contourArea(biggest)]
        if others:
            raise ValueError(f"{len(others) + 1} things changed on the table: click the marker in the picture instead")
    x, y, bw, bh = cv2.boundingRect(biggest)
    pad = 4
    x0, y0, x1, y1 = max(0, x - pad), max(0, y - pad), min(w, x + bw + pad), min(h, y + bh + pad)
    shape = np.zeros((h, w), np.uint8)
    cv2.drawContours(shape, [biggest], -1, 255, -1)
    shape = cv2.GaussianBlur(shape, (5, 5), 0)  # soft edge, so the paste doesn't leave a hard outline
    cut = np.dstack([frame[y0:y1, x0:x1], shape[y0:y1, x0:x1]])
    out.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out / "marker.png"), cut)
    cv2.imwrite(str(out / "table.jpg"), empty_table, [cv2.IMWRITE_JPEG_QUALITY, 92])
    ok, jpg = cv2.imencode(".jpg", frame[y0:y1, x0:x1])
    return {"size": [int(bw), int(bh)], "at": [round((x + bw / 2) / w, 3), round((y + bh / 2) / h, 3)],
            "thumb": jpg.tobytes() if ok else b""}


def _rotate(img, angle: float, scale: float):
    """Turn and scale a BGRA cut-out around its centre, growing the canvas so nothing is clipped."""
    import cv2

    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, scale)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos) + 2, int(h * cos + w * sin) + 2
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    return cv2.warpAffine(img, m, (nw, nh), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))


def _paste(canvas, cut, cx: float, cy: float):
    """Alpha-blend ``cut`` (BGRA) onto ``canvas`` centred at (cx, cy); returns its box in pixels, or None."""
    H, W = canvas.shape[:2]
    h, w = cut.shape[:2]
    x0, y0 = int(cx - w / 2), int(cy - h / 2)
    if x0 < 0 or y0 < 0 or x0 + w > W or y0 + h > H:
        return None
    alpha = cut[:, :, 3:4].astype(np.float32) / 255
    roi = canvas[y0:y0 + h, x0:x0 + w].astype(np.float32)
    canvas[y0:y0 + h, x0:x0 + w] = (roi * (1 - alpha) + cut[:, :, :3].astype(np.float32) * alpha).astype(np.uint8)
    ys, xs = np.nonzero(cut[:, :, 3] > 128)
    if not len(xs):
        return None
    return x0 + xs.min(), y0 + ys.min(), x0 + xs.max(), y0 + ys.max()


def _card_cutouts(datasets: Path) -> list:
    """Scanned cards from the Whole deck tab, as BGRA cut-outs, for distractors (none if nothing is scanned)."""
    import cv2

    out = []
    for p in sorted((datasets / "deck").glob("*.png"))[:52]:
        img = cv2.imread(str(p))
        if img is not None:
            out.append(np.dstack([img, np.full(img.shape[:2], 255, np.uint8)]))
    return out


def _zone_box(zone, W: int, H: int):
    xs = [p[0] * W for p in zone.points]
    ys = [p[1] * H for p in zone.points]
    return min(xs), min(ys), max(xs), max(ys)


def generate(n: int, datasets: Path = DATASETS, seed: int | None = None) -> int:
    import cv2

    scan_dir = datasets / "marker_scan"
    marker = cv2.imread(str(scan_dir / "marker.png"), cv2.IMREAD_UNCHANGED)
    table = cv2.imread(str(scan_dir / "table.jpg"))
    if marker is None or table is None or marker.shape[2] != 4:
        sys.exit("No marker scan yet: on /train, Turn marker tab, photograph the empty table and scan the marker.")
    H, W = table.shape[:2]
    cfg = load_config()
    zones = load_zones(HOME / cfg["vision"].get("zones_file", "zones.yaml"), cfg["vision"].get("zones"))
    seats = [z for name, z in zones.items() if name.startswith("seat")]   # the agent can sit in any of them
    others = [z for name, z in zones.items() if name != "felt"]
    if not seats and not others:
        sys.exit("No zones: draw them on the Zones tab of /train first.")
    cards = _card_cutouts(datasets)
    card_h = marker.shape[0]
    deck_meta = datasets / "deck" / "deck.json"
    if deck_meta.exists():
        import json
        px = json.loads(deck_meta.read_text()).get("card_px") or []
        if px:
            card_h = float(np.median(px))
    out = datasets / "marker"
    for split in ("train", "val"):
        (out / "images" / split).mkdir(parents=True, exist_ok=True)
        (out / "labels" / split).mkdir(parents=True, exist_ok=True)
    for old in list(out.glob("images/*/synth_*.jpg")) + list(out.glob("labels/*/synth_*.txt")):
        old.unlink()
    rng = random.Random(seed)
    print(f"Generating {n} photos from the marker scan ({marker.shape[1]}x{marker.shape[0]} px), "
          f"{len(seats)} seat zones (the agent can sit in any), {len(cards)} scanned cards as distractors", flush=True)
    made = 0
    while made < n:
        canvas = table.copy()
        if cards and rng.random() < DISTRACTORS:
            for _ in range(rng.randint(1, 4)):
                z = rng.choice(others)
                x1, y1, x2, y2 = _zone_box(z, W, H)
                card = cards[rng.randrange(len(cards))]
                s = card_h * rng.uniform(0.92, 1.08) / card.shape[0]
                _paste(canvas, _rotate(card, rng.uniform(-30, 30), s), rng.uniform(x1, x2), rng.uniform(y1, y2))
        labels = []
        if rng.random() >= NO_MARKER:
            z = rng.choice(seats) if seats and rng.random() < 0.85 else rng.choice(others or seats)
            x1, y1, x2, y2 = _zone_box(z, W, H)
            grow = 0.15 * max(x2 - x1, y2 - y1)  # in and around the zone: the marker counts near it too
            cut = _rotate(marker, rng.uniform(0, 360), rng.uniform(0.85, 1.15))
            for _ in range(10):
                box = _paste(canvas, cut, rng.uniform(x1 - grow, x2 + grow), rng.uniform(y1 - grow, y2 + grow))
                if box:
                    bx1, by1, bx2, by2 = box
                    labels.append((0, (bx1 + bx2) / 2 / W, (by1 + by2) / 2 / H, (bx2 - bx1) / W, (by2 - by1) / H))
                    break
            if not labels:
                continue
        img = _augment(canvas, rng)
        split = "val" if made % 10 == 9 else "train"
        stem = f"synth_{made:05d}"
        cv2.imwrite(str(out / "images" / split / f"{stem}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 90])
        (out / "labels" / split / f"{stem}.txt").write_text(
            "".join(f"{c} {x:.6f} {y:.6f} {w:.6f} {h:.6f}\n" for c, x, y, w, h in labels))
        made += 1
        if made % 50 == 0:
            print(f"  {made} of {n}", flush=True)
    print(f"Done: {made} photos in {out}. Now click Train marker.", flush=True)
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--n", type=int, default=300, help="how many photos (default 300)")
    parser.add_argument("--seed", type=int, default=None)
    a = parser.parse_args()
    generate(a.n, seed=a.seed)


if __name__ == "__main__":
    main()
