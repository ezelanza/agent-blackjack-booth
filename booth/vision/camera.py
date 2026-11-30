"""The overhead camera: grab a frame, detect, read the zones, keep it steady.

The loop, about 6 times a second::

    frame -> detector.py (boxes) -> reading.read_frame (zones) -> reading.Stabilizer -> observe()

Two models, both optional until you start a real game:

* cards (``vision.cards_model``): 52 classes named by card.
* the turn marker (``vision.marker_model``): one class, ``marker``. With
  ``marker_model: null`` there is no marker, so a stay is seen only when the
  next player takes a card or the dealer draws.

Pictures for the web pages (``jpeg()``) are made only when a page asks.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..table import Observation
from .detector import Detection, Detector
from .reading import Stabilizer, kind_of, read_frame, seat_number
from .zones import Zone, load_zones


@dataclass
class VisionSettings:
    """The ``vision`` section of config.yaml."""

    source: int | str = 0                 # camera index, stream URL, or a video file (loops)
    fps: float = 6
    width: int = 1920                     # asked of a USB camera; it gives its nearest size
    height: int = 1080
    read_by_zone: bool = True             # run the card model on each zone, not the whole frame
    cards_model: str | None = None
    marker_model: str | None = None       # None: no turn marker
    confidence: float = 0.5               # card boxes below this are ignored
    marker_confidence: float = 0.25       # the turn marker's own threshold (its model is trained on few photos)
    marker_reach: float = 0.06            # the marker counts for the nearest zone this close (fraction of frame width)
    agent_marker_reach: float = 0.3       # ...and for the agent's zone this far, whenever it is the nearest zone
    agent_seat: int | None = None         # set by the booth from the table
    device: str | None = None             # OpenVINO device, e.g. "GPU"; None: default
    zones_file: str = "zones.yaml"
    zones: dict[str, Any] = field(default_factory=dict)  # rectangles used until zones_file exists

    @classmethod
    def from_config(cls, v: dict[str, Any]) -> "VisionSettings":
        cam = v.get("camera", {})
        return cls(source=cam.get("source", 0), fps=cam.get("fps", 6),
                   width=cam.get("width", 1920), height=cam.get("height", 1080),
                   read_by_zone=v.get("read_by_zone", True),
                   cards_model=v.get("cards_model"), marker_model=v.get("marker_model"),
                   confidence=v.get("confidence", 0.5), marker_confidence=v.get("marker_confidence", 0.25), marker_reach=v.get("marker_reach", 0.06),
                   agent_marker_reach=v.get("agent_marker_reach", 0.3), device=v.get("device"),
                   zones_file=v.get("zones_file", "zones.yaml"),
                   zones=v.get("zones") or {})


class OverheadCamera(threading.Thread):
    """Runs in the background. ``observe()`` returns the steady reading of the table."""

    def __init__(self, settings: VisionSettings):
        super().__init__(daemon=True, name="overhead-camera")
        self.settings = settings
        self.models_paused = threading.Event()  # set while /train's deck scan uses the models
        self.cards: Detector | None = None
        self.marker: Detector | None = None
        self.models = {"cards": "not loaded",
                       "marker": "not loaded" if settings.marker_model else "none: no turn marker"}
        self.lock = threading.Lock()
        self.error: str | None = None
        self.frame = None                       # latest frame, for the web pages
        self.detections: list[Detection] = []  # latest frame's boxes, weak ones included
        self.reading = Observation()            # latest frame's reading, before steadying
        self.set_zones(list(load_zones(settings.zones_file, settings.zones).values()))

    # ---- setup -------------------------------------------------------------

    def load_detectors(self, reload: bool = False) -> dict[str, str]:
        """Load the models that exist. Returns each one's status: "ok", "missing: ...", or "error: ...".

        ``reload`` loads them again from disk, after training a new model.
        """
        s = self.settings
        if reload:
            self.cards = self.marker = None
        if not self.cards:
            self.cards = self._load("cards", s.cards_model, "vision.cards_model")
        if not self.marker and s.marker_model:
            self.marker = self._load("marker", s.marker_model, "vision.marker_model")
        return self.models

    def _load(self, kind: str, path: str | None, setting: str) -> Detector | None:
        if not path or not Path(path).exists():
            self.models[kind] = f"missing: {path} ({setting})"
            return None
        try:
            detector = Detector(path, self.settings.device)
        except ModuleNotFoundError as exc:  # the detector libraries are not in this Python
            import sys

            self.models[kind] = (f"error: {exc.name} is not installed in {sys.executable}. "
                                 "Start the booth from the project's environment (source .venv/bin/activate), "
                                 'or install the libraries there: pip install -e ".[vision]"')
            return None
        except Exception as exc:  # not an OpenVINO export, or a broken model
            self.models[kind] = f"error: {type(exc).__name__}: {exc}"
            return None
        self.models[kind] = "ok"
        return detector

    def set_zones(self, zones: list[Zone]) -> None:
        """Use new zones from the next frame on. The felt outline is only drawn, never read."""
        with self.lock:
            self.felt = next((z for z in zones if z.name == "felt"), None)
            self.zones = [z for z in zones if z.name != "felt"]
            seats = [n for n in (seat_number(z.name) for z in self.zones) if n is not None]
            self.stabilizer = Stabilizer(seats)

    # ---- the loop ----------------------------------------------------------

    def run(self) -> None:
        import cv2

        video = _Video(self.settings.source, cv2, (self.settings.width, self.settings.height))
        period = 1.0 / self.settings.fps
        while True:
            started = time.monotonic()
            frame = video.read()
            if frame is None:
                self.error = "no frame"
                time.sleep(1.0)
                continue
            self.error = None
            self._process(frame)
            time.sleep(max(0.0, period - (time.monotonic() - started)))

    def _process(self, frame) -> None:
        if self.models_paused.is_set():  # keep the picture fresh; the scan has the models
            with self.lock:
                self.frame = frame
            return
        detections = []
        if self.cards and self.settings.read_by_zone and self.zones:
            for region in _regions(self.zones):  # each zone at the camera's full resolution
                detections += self.cards.detect(frame, region)
            detections = _one_per_place(detections)  # zones that overlap find the same box twice
        elif self.cards:
            detections += self.cards.detect(frame)
        if self.marker:
            detections += self.marker.detect(frame)
        with self.lock:
            self.frame, self.detections = frame, detections
            if not self.cards and not self.marker:
                return  # no models yet: only pictures for the Zones tab
            confident = [d for d in detections if d.conf >= self.threshold(d.label)]
            s = self.settings
            self.reading = read_frame(confident, self.zones, s.marker_reach, s.agent_seat, s.agent_marker_reach)
            self.stabilizer.push(self.reading)

    # ---- for the booth and the web pages -------------------------------------

    def threshold(self, label: str) -> float:
        """Cards and the marker each have their own confidence threshold."""
        return self.settings.marker_confidence if kind_of(label) == "marker" else self.settings.confidence

    def observe(self) -> Observation:
        """The steady reading of the table."""
        with self.lock:
            return self.stabilizer.observation()

    def jpeg(self, annotated: bool = True) -> bytes | None:
        """The latest frame as a JPEG; ``annotated`` draws the zones and the boxes."""
        import cv2

        with self.lock:
            if self.frame is None:
                return None
            frame = self.frame.copy()
            zones = ([self.felt] if self.felt else []) + self.zones
            detections = list(self.detections)
        if annotated:
            _draw(frame, zones, detections, self.threshold, cv2)
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 95])  # the pages only; detection reads the raw frame
        return buf.tobytes() if ok else None


def _one_per_place(detections: list[Detection], near: float = 0.01) -> list[Detection]:
    """Keep the strongest of boxes with the same label at the same place."""
    kept: list[Detection] = []
    for d in sorted(detections, key=lambda d: -d.conf):
        if not any(k.label == d.label and abs(k.x - d.x) < near and abs(k.y - d.y) < near for k in kept):
            kept.append(d)
    return kept


def _regions(zones: list[Zone], margin: float = 0.03) -> list[tuple[float, float, float, float]]:
    """Each zone's bounding box, a little larger so a card on the zone's edge is read whole."""
    out = []
    for z in zones:
        xs, ys = [p[0] for p in z.points], [p[1] for p in z.points]
        out.append((max(0.0, min(xs) - margin), max(0.0, min(ys) - margin),
                    min(1.0, max(xs) + margin), min(1.0, max(ys) + margin)))
    return out


class _Video:
    """An OpenCV capture that reconnects when it fails, and loops video files."""

    def __init__(self, source: int | str, cv2, size: tuple[int, int] = (1920, 1080)):
        self.source, self.cv2, self.size = source, cv2, size
        self.is_file = isinstance(source, str) and "://" not in source
        self.cap = self._open()

    def _open(self):
        cap = self.cv2.VideoCapture(self.source)
        if isinstance(self.source, int):  # a USB camera: ask for a large picture, compressed so USB keeps up
            cap.set(self.cv2.CAP_PROP_FOURCC, self.cv2.VideoWriter_fourcc(*"MJPG"))
            cap.set(self.cv2.CAP_PROP_FRAME_WIDTH, self.size[0])
            cap.set(self.cv2.CAP_PROP_FRAME_HEIGHT, self.size[1])
        return cap

    def read(self):
        ok, frame = self.cap.read()
        if not ok and self.is_file and self.cap.isOpened():
            self.cap.set(self.cv2.CAP_PROP_POS_FRAMES, 0)  # end of the recording: start again
            ok, frame = self.cap.read()
        if not ok:
            self.cap.release()
            self.cap = self._open()
            return None
        return frame


def _draw(frame, zones: list[Zone], detections: list[Detection], threshold, cv2) -> None:
    """Zones in yellow, used boxes in cyan, ignored (weak) boxes in grey.

    Line widths and text grow with the frame, so they stay visible on a large
    camera picture shown small in the browser.
    """
    import numpy as np

    h, w = frame.shape[:2]
    scale = max(1.0, w / 960)
    line, font = max(2, round(2 * scale)), 0.6 * scale
    for z in zones:
        pts = np.array([(int(x * w), int(y * h)) for x, y in z.points], np.int32)
        cv2.polylines(frame, [pts], True, (0, 200, 255), line)
        x, y = pts.min(axis=0)
        seat = seat_number(z.name)
        label = z.name if seat is None else f"seat {seat + 1}"  # people count seats from 1
        cv2.putText(frame, label, (int(x) + line * 3, int(y) + int(28 * scale)),
                    cv2.FONT_HERSHEY_SIMPLEX, font, (0, 200, 255), line)
    for d in sorted(detections, key=lambda d: d.conf):  # strongest drawn last, on top
        used = d.conf >= (threshold(d.label) if callable(threshold) else threshold)
        color = (255, 229, 0) if used else (150, 150, 150)
        x1, y1, x2, y2 = map(int, d.box)
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, line if used else max(1, line // 2))
        cv2.putText(frame, f"{d.label} {d.conf:.2f}", (x1, max(int(20 * scale), y1 - line * 3)),
                    cv2.FONT_HERSHEY_SIMPLEX, font, color, line)
