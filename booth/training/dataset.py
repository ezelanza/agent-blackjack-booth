"""Training photos on disk, in the folder layout YOLO trains from.

::

    datasets/cards/                    datasets/marker/
    ├── classes.txt  one name per line, the class order
    ├── data.yaml    written for training
    ├── images/train/*.jpg   images/val/*.jpg
    └── labels/train/*.txt   labels/val/*.txt   one line per box: class x y w h (fractions)

Every fifth photo goes to ``val``, so training can measure itself on photos it
has not learned from.
"""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import yaml

MARKER_CLASSES = ["marker"]
CARD_CLASSES = [f"{rank}{suit}" for rank in ["10", *"23456789", "A", "J", "K", "Q"] for suit in "CDHS"]
# The same order as the downloaded card model (10C, 10D, ... QS), so fine-tuning keeps what it learned.


@dataclass
class Box:
    label: str
    x1: float  # pixels
    y1: float
    x2: float
    y2: float


class Dataset:
    def __init__(self, root: str | Path, classes: list[str]):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        classes_file = self.root / "classes.txt"
        if classes_file.exists():  # keep the order the photos were saved with
            classes = classes_file.read_text().split()
        else:
            classes_file.write_text("\n".join(classes) + "\n")
        self.classes = classes

    def save(self, frame, boxes: list[Box]) -> Path:
        """Save one photo and its boxes. Returns the image path."""
        import cv2

        split = "val" if self.photos() % 5 == 4 else "train"
        name = str(time.time_ns())  # sorts in the order the photos were taken
        image = self.root / "images" / split / f"{name}.jpg"
        label = self.root / "labels" / split / f"{name}.txt"
        image.parent.mkdir(parents=True, exist_ok=True)
        label.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(image), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
        h, w = frame.shape[:2]
        lines = [f"{self.classes.index(b.label)} {(b.x1 + b.x2) / 2 / w:.6f} {(b.y1 + b.y2) / 2 / h:.6f} "
                 f"{(b.x2 - b.x1) / w:.6f} {(b.y2 - b.y1) / h:.6f}" for b in boxes]
        label.write_text("\n".join(lines) + "\n")
        return image

    def delete_last(self) -> str | None:
        """Delete the most recent photo and its labels. Returns its name, or None if there are none."""
        images = sorted(self.root.glob("images/*/*.jpg"), key=lambda p: p.stem)
        if not images:
            return None
        image = images[-1]
        image.unlink()
        (self.root / "labels" / image.parent.name / f"{image.stem}.txt").unlink(missing_ok=True)
        return image.stem

    def photos(self) -> int:
        return sum(1 for _ in self.root.glob("images/*/*.jpg"))

    def counts(self) -> dict[str, int]:
        """Photos per class (a photo with two cards of the same class counts once)."""
        counts: Counter[str] = Counter()
        for txt in self.root.glob("labels/*/*.txt"):
            ids = {int(line.split()[0]) for line in txt.read_text().splitlines() if line.strip()}
            counts.update(self.classes[i] for i in ids)
        return {c: counts.get(c, 0) for c in self.classes}

    def write_data_yaml(self) -> Path:
        path = self.root / "data.yaml"
        path.write_text(yaml.safe_dump({"path": str(self.root.resolve()), "train": "images/train",
                                        "val": "images/val", "names": dict(enumerate(self.classes))},
                                       sort_keys=False))
        return path
