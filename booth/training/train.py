"""Train a detector on the photos from the /train page, then install it.

Usage (the /train page runs this for you)::

    .venv/bin/python -m booth.training.train cards [--epochs 40]
    .venv/bin/python -m booth.training.train marker [--epochs 10]
    .venv/bin/python -m booth.training.train cards --fix 7H [--epochs 15]   # retrain one card, quickly
    .venv/bin/python -m booth.training.train cards --fix 7H,QS,10C          # or a few cards at once

Steps:

1. Start from a model: for cards, the current card model (``models/cards.pt``),
   so training only has to learn your deck. For the marker, Ultralytics' small
   pretrained YOLO11 model (``yolo11n.pt``, downloaded once).
2. Train on ``datasets/<kind>/``.
3. Export the result to OpenVINO and install it in ``models/``. The previous
   model is kept as ``models/<kind>.previous.pt``.
4. For the marker, point ``vision.marker_model`` in config.yaml at the new model.

``--fix <cards>`` retrains one card, or a few, quickly: about 300 generated hands (100 more for each
extra card) that each include at least one of them, plus about 300 of the existing card photos so the
rest of the deck isn't forgotten, trained for a few epochs from the current card model. Rescan those
cards first (Some cards tab).

Restart the booth, or click Load detectors on the Test detection tab of /train, to use the new model.
"""

from __future__ import annotations

import argparse
import os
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

    dataset = Dataset(datasets / kind, CARD_CLASSES if kind.startswith("cards") else MARKER_CLASSES)
    photos = dataset.photos()
    if photos < MIN_PHOTOS:
        sys.exit(f"only {photos} photos in {dataset.root}; take at least {MIN_PHOTOS} on the /train page")
    data = dataset.write_data_yaml()

    start = models / f"{kind}.pt"
    base = base or (str(start) if start.exists() else "yolo11n.pt")
    device = best_device()
    gentle = os.getenv("TRAIN_WHILE_PLAYING") == "1"   # /train's "Train while playing" (also runs at nice 19)
    extra = {}
    if gentle:
        import torch
        torch.set_num_threads(max(1, (os.cpu_count() or 2) // 2))
        extra["workers"] = 1
    print(f"Training {kind}: {photos} photos, starting from {base}, {epochs} epochs on {device}"
          + (", while playing: low priority, half the cores" if gentle else ", at full speed"), flush=True)

    model = YOLO(base)
    model.train(data=str(data), epochs=epochs, imgsz=imgsz, batch=16, device=device, **extra,
                project=str(dataset.root / "runs"), name="train", exist_ok=True,
                patience=15, plots=False, verbose=False)
    best = Path(model.trainer.best)
    print(f"Best weights: {best}", flush=True)

    metrics = YOLO(str(best)).val(data=str(data), device=device, plots=False, verbose=False)
    print(f"Check on the val photos: mAP50 {metrics.box.map50:.3f}, precision {metrics.box.mp:.3f}, "
          f"recall {metrics.box.mr:.3f}", flush=True)
    return best


def fix_cards(cards: list[str], epochs: int, datasets: Path = DATASETS, models: Path = MODELS,
              focus_photos: int | None = None, others: int = 300) -> Path:
    """Retrain a few cards: a small dataset (datasets/cards_fix) with hands that each include at least one of
    ``cards`` and a sample of the existing card photos, trained from the current card model. Returns the best
    weights."""
    import random

    from .synth import generate

    cards = sorted({c.strip().upper() for c in cards if c.strip()})
    wrong = [c for c in cards if c not in CARD_CLASSES]
    if not cards or wrong:
        sys.exit(f"{', '.join(wrong) or 'nothing'} is not a card name (use 7H, 10C, KS…)")
    focus_photos = focus_photos or 300 + 100 * (len(cards) - 1)
    start = models / "cards.pt"
    if not start.exists():
        sys.exit("No card model to start from (models/cards.pt). Train the whole deck once first.")
    fix = datasets / "cards_fix"
    shutil.rmtree(fix, ignore_errors=True)
    (fix / "images").mkdir(parents=True)
    src = datasets / "cards"
    if (src / "classes.txt").exists():  # same class order as the card photos
        shutil.copy2(src / "classes.txt", fix / "classes.txt")
    print(f"Retraining {', '.join(cards)}: {focus_photos} hands that include "
          f"{'it' if len(cards) == 1 else 'one or more of them'}, plus up to {others} existing card photos", flush=True)
    generate(focus_photos, datasets=datasets, focus=cards, out=fix, prefix="fix_")
    labels = [p for p in src.glob("labels/*/*.txt") if (src / "images" / p.parent.name / f"{p.stem}.jpg").exists()]
    for lab in random.Random(7).sample(labels, min(others, len(labels))):
        split = lab.parent.name
        for sub, name in (("labels", lab.name), ("images", f"{lab.stem}.jpg")):
            (fix / sub / split).mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / sub / split / name, fix / sub / split / name)
    return train("cards_fix", epochs, datasets=datasets, models=models, base=str(start))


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
    parser.add_argument("--epochs", type=int, default=None, help="default: 40 for cards, 10 for the marker, 15 with --fix")
    parser.add_argument("--fix", metavar="CARDS", help="cards only: retrain just these cards, quickly (e.g. 7H or 7H,QS)")
    args = parser.parse_args()
    if args.fix:
        if args.kind != "cards":
            sys.exit("--fix is for cards")
        exported = install("cards", fix_cards(args.fix.split(","), args.epochs or 15))
        print("Done.", flush=True)
        return
    epochs = args.epochs or (40 if args.kind == "cards" else 10)  # one class: 10 is enough for the marker
    exported = install(args.kind, train(args.kind, epochs))
    if args.kind == "marker":
        point_config_at_marker(exported)
    print("Done.", flush=True)


if __name__ == "__main__":
    main()
