"""Run a YOLO model (exported to OpenVINO) on a camera frame.

This is the only file that touches the model. Everything after it works on
plain ``Detection`` objects, so it can be tested without a camera or a model.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Detection:
    """One box the model found."""

    label: str   # the model's class name: "AS", "10H", "marker", ...
    x: float     # box center, as a fraction of the frame width (0..1)
    y: float     # box center, as a fraction of the frame height (0..1)
    box: tuple[float, float, float, float] = (0, 0, 0, 0)  # x1, y1, x2, y2 in pixels, for drawing
    conf: float = 1.0  # the model's confidence (0..1)


# Boxes weaker than this are dropped by the model itself. The booth's own threshold
# (``vision.confidence``) is applied later, so the Test detection tab can still show the
# weak boxes it ignored.
FLOOR = 0.15


class Detector:
    """A YOLO model. ``model_path`` is the folder written by ``scripts/export_detector.py``."""

    def __init__(self, model_path: str, device: str | None = None):
        from ultralytics import YOLO  # imported here so the booth runs without it in simulated mode

        import threading

        self.model = YOLO(model_path, task="detect")
        self.device = device
        # One model, called by the camera thread and by web requests (/train's deck scan): YOLO
        # isn't safe to run from two threads at once, so the calls take turns.
        self.lock = threading.Lock()

    def detect(self, frame, region: tuple[float, float, float, float] | None = None) -> list[Detection]:
        with self.lock:
            return self._detect(frame, region)

    def _detect(self, frame, region: tuple[float, float, float, float] | None = None) -> list[Detection]:
        """Boxes in the frame, or only in ``region`` (x1, y1, x2, y2 as fractions of the frame).

        The model shrinks what it is given to 640 pixels wide, so a small region keeps more
        of the camera's pixels on each card than the whole frame does.
        """
        height, width = frame.shape[:2]
        ox, oy = 0, 0
        if region:
            ox, oy = int(region[0] * width), int(region[1] * height)
            frame = frame[oy:int(region[3] * height), ox:int(region[2] * width)]
            if frame.size == 0:
                return []
        extra = {"device": self.device} if self.device else {}
        result = self.model.predict(frame, conf=FLOOR, verbose=False, **extra)[0]
        boxes = result.boxes
        return [
            Detection(label=result.names[int(cls)],
                      x=(ox + (x1 + x2) / 2) / width, y=(oy + (y1 + y2) / 2) / height,
                      box=(ox + x1, oy + y1, ox + x2, oy + y2), conf=conf)
            for (x1, y1, x2, y2), cls, conf in zip(boxes.xyxy.tolist(), boxes.cls.tolist(), boxes.conf.tolist())
        ]
