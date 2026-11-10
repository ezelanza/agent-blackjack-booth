"""Download the card detector from Hugging Face and export it to OpenVINO.

Usage: python scripts/download_card_model.py [models_folder]   (default: models)

The model is YOLO11n trained on 52 playing cards, by shrimantasatpati on
Hugging Face (MIT license). The download is pinned to one revision and checked
against its SHA-256: a ``.pt`` file is a pickle, which runs code when loaded,
so only the exact file that was reviewed is accepted.

Writes ``<models_folder>/cards.pt`` (the starting point for /train) and
``<models_folder>/cards_openvino_model/`` (what the booth runs). The container
image runs this once at build time.
"""

import hashlib
import shutil
import sys
import urllib.request
from pathlib import Path

REPO = "shrimantasatpati/yolov11_playing_cards_detection"
REVISION = "7b8e6a71f0392544624dfc0b67730e679ece19ee"
FILE = "detect/yolo11n_playing_cards/weights/best.pt"
SHA256 = "2617719f994cbb91e974c9f3c3a7f63e83a5cd0d9004342636099c79260260b6"
URL = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{FILE}"

models = Path(sys.argv[1] if len(sys.argv) > 1 else "models")
models.mkdir(parents=True, exist_ok=True)
weights = models / "cards.pt"

print(f"Downloading {URL}", flush=True)
data = urllib.request.urlopen(URL, timeout=120).read()
digest = hashlib.sha256(data).hexdigest()
if digest != SHA256:
    sys.exit(f"checksum mismatch: got {digest}, expected {SHA256}. Not loading this file.")
weights.write_bytes(data)

from ultralytics import YOLO  # noqa: E402  (only after the file is verified)

exported = Path(YOLO(str(weights)).export(format="openvino", imgsz=640))
target = models / "cards_openvino_model"
if exported.resolve() != target.resolve():
    shutil.rmtree(target, ignore_errors=True)
    shutil.move(str(exported), target)
print(f"Card model ready: {weights} and {target}", flush=True)
