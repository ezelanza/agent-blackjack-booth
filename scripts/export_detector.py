"""Export the booth's YOLO detectors to OpenVINO.

Usage:
    python scripts/export_detector.py cards.pt --kind cards [--imgsz 640] [--int8 --data data.yaml]
    python scripts/export_detector.py marker.pt --kind marker

``--kind cards`` checks that every class is a card label such as ``AS``, ``10H``,
or ``Td``. ``--kind marker`` checks for the ``marker`` class.
Writes ``<name>_openvino_model/`` next to the weights; point
``vision.cards_model`` or ``vision.marker_model`` in config.yaml at it.
"""

import argparse
import sys

from ultralytics import YOLO

from booth.cards import parse

parser = argparse.ArgumentParser()
parser.add_argument("weights")
parser.add_argument("--kind", choices=["cards", "marker"], required=True)
parser.add_argument("--imgsz", type=int, default=640)
parser.add_argument("--int8", action="store_true", help="INT8 quantization; needs --data for calibration")
parser.add_argument("--data", default=None, help="dataset yaml used to calibrate INT8")
args = parser.parse_args()

model = YOLO(args.weights)
names = set(model.names.values())
if args.kind == "cards":
    bad = []
    for name in names:
        try:
            parse(name)
        except ValueError:
            bad.append(name)
    if bad:
        sys.exit(f"class names that are not card labels: {sorted(bad)}")
    if len(names) != 52:
        print(f"warning: model has {len(names)} classes, expected 52", file=sys.stderr)
else:
    if "marker" not in names:
        sys.exit(f"model has no marker class: {sorted(names)}")

out = model.export(format="openvino", imgsz=args.imgsz, int8=args.int8, data=args.data)
print(f"exported to {out}")
