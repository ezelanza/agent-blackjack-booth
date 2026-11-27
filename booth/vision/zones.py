"""Overhead-camera zones: where the felt, the dealer and each seat are in the frame.

Zones are polygons with points as fractions of the frame (0..1), so they do
not depend on the camera resolution. They are drawn on the Zones tab of ``/train`` and
saved to ``zones.yaml`` (``vision.zones_file``). Until that file exists, the
rectangles in ``vision.zones`` in the config are used.

Zone names:

* ``felt``: outline of the green playing surface, found by ``detect_felt``.
  Optional and never read; it is drawn for reference and is the basis of
  ``suggest_zones``.
* ``dealer``: where the dealer's cards go.
* ``seat<N>``: one seat's cards, N counted from 0 at the dealer's left. The
  agent's seat has a zone too: its cards are on the table like everyone
  else's.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

Point = tuple[float, float]


@dataclass
class Zone:
    name: str
    points: list[Point]

    @classmethod
    def from_any(cls, name: str, value: Any) -> "Zone":
        """Accept a polygon ``[[x, y], ...]`` or a rectangle ``[x1, y1, x2, y2]``."""
        if len(value) == 4 and all(isinstance(v, (int, float)) for v in value):
            x1, y1, x2, y2 = value
            value = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
        points = [(float(x), float(y)) for x, y in value]
        if len(points) < 3:
            raise ValueError(f"zone {name} needs at least 3 points")
        if not all(0.0 <= v <= 1.0 for p in points for v in p):
            raise ValueError(f"zone {name}: points must be fractions of the frame (0..1)")
        return cls(name, points)

    def contains(self, x: float, y: float) -> bool:
        """Ray-casting point-in-polygon test."""
        inside = False
        pts = self.points
        j = len(pts) - 1
        for i in range(len(pts)):
            xi, yi = pts[i]
            xj, yj = pts[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                inside = not inside
            j = i
        return inside


def zone_names(seats: int) -> list[str]:
    """Zones the overhead camera needs for a table with ``seats`` seats."""
    return ["felt", "dealer", *(f"seat{i}" for i in range(seats))]


def load_zones(path: str | Path, fallback: dict[str, Any] | None = None) -> dict[str, Zone]:
    """Zones from ``path``; if the file does not exist, from ``fallback`` (``vision.zones``)."""
    p = Path(path)
    data = (yaml.safe_load(p.read_text()) or {}).get("zones") if p.exists() else fallback
    return {name: Zone.from_any(name, pts) for name, pts in (data or {}).items()}


def save_zones(path: str | Path, zones: dict[str, Zone]) -> None:
    lines = ["# Written by the Zones tab of /train. Points are [x, y] as fractions of the frame.", "zones:"]
    for z in zones.values():
        lines.append(f"  {z.name}: [" + ", ".join(f"[{x:.4f}, {y:.4f}]" for x, y in z.points) + "]")
    Path(path).write_text("\n".join(lines) + "\n")


def detect_felt(frame, min_area: float = 0.05) -> list[Point] | None:
    """Find the largest green area in ``frame`` and return its outline.

    Returns at most a dozen points, as fractions of the frame, or ``None`` if
    no green area covers at least ``min_area`` of the frame.
    """
    import cv2
    import numpy as np

    h, w = frame.shape[:2]
    hsv = cv2.cvtColor(cv2.GaussianBlur(frame, (7, 7), 0), cv2.COLOR_BGR2HSV)
    # Green felt: hue ~35-90 on OpenCV's 0-180 scale, saturated enough to exclude grey
    mask = cv2.inRange(hsv, np.array([35, 60, 40]), np.array([90, 255, 255]))
    k = max(15, w // 12)  # wider than a card, so cards and the marker on the edge do not dent the outline
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((15, 15), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    biggest = max(contours, key=cv2.contourArea)
    if cv2.contourArea(biggest) < min_area * w * h:
        return None
    hull = cv2.convexHull(biggest)
    eps = 0.005 * cv2.arcLength(hull, True)
    approx = cv2.approxPolyDP(hull, eps, True)
    while len(approx) > 12:
        eps *= 1.5
        approx = cv2.approxPolyDP(hull, eps, True)
    return [(round(float(x) / w, 4), round(float(y) / h, 4)) for [[x, y]] in approx]


def suggest_zones(felt: list[Point], seats: int) -> dict[str, list[Point]]:
    """A starting layout inside the felt, to drag into place on the Zones tab of ``/train``.

    Assumes the dealer is at the top of the frame. The dealer zone goes along
    the top edge and the seats along an arc in the lower part of the felt,
    seat 0 on the left of the frame, as on the simulated table.
    """
    xs, ys = [p[0] for p in felt], [p[1] for p in felt]
    cx, rx = (min(xs) + max(xs)) / 2, (max(xs) - min(xs)) / 2
    top, ry = min(ys), max(ys) - min(ys)

    def rect(x, y, hw, hh):
        return [(x - hw, y - hh), (x + hw, y - hh), (x + hw, y + hh), (x - hw, y + hh)]

    out = {"dealer": rect(cx, top + 0.18 * ry, rx * 0.30, ry * 0.13)}
    for i in range(seats):
        # spread from 160 degrees (left) to 20 degrees (right) below the dealer
        a = math.radians(160 - 140 * (i + 0.5) / seats)
        x = cx + 0.70 * rx * math.cos(a)
        y = top + 0.18 * ry + 0.62 * ry * math.sin(a)
        out[f"seat{i}"] = rect(x, y, rx * min(0.18, 0.75 / seats), ry * 0.16)
    return {n: [(round(min(1, max(0, x)), 4), round(min(1, max(0, y)), 4)) for x, y in pts]
            for n, pts in out.items()}
