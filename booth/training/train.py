"""Train a detector on the photos from the /train page, then install it.

Usage (the /train page runs this for you)::

    .venv/bin/python -m booth.training.train cards [--epochs 40]
    .venv/bin/python -m booth.training.train marker [--epochs 80]

Steps:

1. Start from a model: for cards, the current card model (``models/cards.pt``),
   so training only has to learn your deck. For the marker, Ultralytics' small
   pretrained YOLO11 model (``yolo11n.pt``, downloaded once).
2. Train on ``datasets/<kind>/``.
3. Export the result to OpenVINO and install it in ``models/``. The previous
   model is kept as ``models/<kind>.previous.pt``.
4. For the marker, point ``vision.marker_model`` in config.yaml at the new model.

Restart the booth, or click Load detectors on /detect, to use the new model.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

from ..config import HOME, find_config
from .dataset import CARD_CLASSES, MARKER_CLASSES, Dataset

DATASETS = HOME / "datasets"
MODELS = HOME / "models"
MIN_PHOTOS = 20


def best_device() -> str:
    import torch

    if torch.cuda.is_available():
        return "0"
    if torch.backends.mps.is_available():
        return "mps"  # Apple silicon
    return "cpu"


def train(kind: str, epochs: int, datasets: Path = DATASETS, models: Path = MODELS,
          base: str | None = None, imgsz: int = 640) -> Path:
    """Train on ``datasets/<kind>``; returns the best weights. ``base`` overrides the starting model."""
    from ultralytics import YOLO

    dataset = Dataset(datasets / kind, CARD_CLASSES if kind == "cards" else MARKER_CLASSES)
    photos = dataset.photos()
    if photos < MIN_PHOTOS:
        sys.exit(f"only {photos} photos in {dataset.root}; take at least {MIN_PHOTOS} on the /train page")
    data = dataset.write_data_yaml()

    start = models / f"{kind}.pt"
    base = base or (str(start) if start.exists() else "yolo11n.pt")
    device = best_device()
    print(f"Training {kind}: {photos} photos, starting from {base}, {epochs} epochs on {device}", flush=True)

    model = YOLO(base)
    model.train(data=str(data), epochs=epochs, imgsz=imgsz, batch=16, device=device,
                project=str(dataset.root / "runs"), name="train", exist_ok=True,
                patience=15, plots=False, verbose=False)
    best = Path(model.trainer.best)
    print(f"Best weights: {best}", flush=True)

    metrics = YOLO(str(best)).val(data=str(data), device=device, plots=False, verbose=False)
    print(f"Check on the val photos: mAP50 {metrics.box.map50:.3f}, precision {metrics.box.mp:.3f}, "
          f"recall {metrics.box.mr:.3f}", flush=True)
    return best


def install(kind: str, best: Path, models: Path = MODELS, imgsz: int = 640) -> Path:
    """Copy the weights to ``models/<kind>.pt`` and export ``models/<kind>_openvino_model``."""
    from ultralytics import YOLO

    models.mkdir(exist_ok=True)
    current = models / f"{kind}.pt"
    if current.exists():
        shutil.copy2(current, models / f"{kind}.previous.pt")
    shutil.copy2(best, current)
    exported = Path(YOLO(str(current)).export(format="openvino", imgsz=imgsz))
    print(f"Installed {current} and {exported}", flush=True)
    return exported


def point_config_at_marker(exported: Path) -> None:
    """Set ``vision.marker_model`` in config.yaml, keeping the file's comments."""
    config = find_config()
    if config.name != "config.yaml":
        print(f"Set vision.marker_model: {exported.relative_to(HOME)} in config.yaml", flush=True)
        return
    text = config.read_text()
    new = re.sub(r"(?m)^(\s*)marker_model:.*$", rf"\1marker_model: {exported.relative_to(HOME)}  # trained on /train", text)
    config.write_text(new)
    print(f"config.yaml now uses {exported.relative_to(HOME)}. Restart the booth to use the turn marker.", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("kind", choices=["cards", "marker"])
    parser.add_argument("--epochs", type=int, default=None, help="default: 40 for cards, 80 for the marker")
    args = parser.parse_args()
    epochs = args.epochs or (40 if args.kind == "cards" else 80)
    exported = install(args.kind, train(args.kind, epochs))
    if args.kind == "marker":
        point_config_at_marker(exported)
    print("Done.", flush=True)


if __name__ == "__main__":
    main()
