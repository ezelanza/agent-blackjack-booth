"""The /train page: take labelled photos of your own cards and turn marker, then train on them.

Cards: pick a card, hold it alone in front of the camera, record. The boxes come
from the current card model, renamed to the card you picked (``autolabel.py``).

Marker: photograph the empty table, put the marker on it, save. The box is
whatever is new and round.

Train: runs ``booth.training.train`` in the background and shows its log.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from ..config import HOME, REPO
from ..training.autolabel import card_boxes, marker_boxes
from ..training.dataset import CARD_CLASSES, MARKER_CLASSES, Dataset

STATIC = Path(__file__).parent / "static"
DATASETS = HOME / "datasets"
router = APIRouter()
job: dict = {}  # the training run: kind, process, log file
MAX_BOXES_PER_CARD = 4  # a card shows at most 4 corner indexes; more means several cards are in view


def _camera(request: Request):
    return request.app.state.booth.camera()


def _dataset(kind: str) -> Dataset:
    if kind not in ("cards", "marker"):
        raise HTTPException(400, "kind must be cards or marker")
    return Dataset(DATASETS / kind, CARD_CLASSES if kind == "cards" else MARKER_CLASSES)


def _proposed(request: Request, kind: str, label: str):
    """The latest frame and the boxes a photo of it would be saved with."""
    cam = _camera(request)
    if kind == "cards":
        if label not in CARD_CLASSES:
            raise HTTPException(400, f"unknown card {label!r}")
        if not cam.cards:
            cam.load_detectors()
            if not cam.cards:
                raise HTTPException(409, f"the card model is needed to find the cards: {cam.models['cards']}")
    elif label not in MARKER_CLASSES:
        raise HTTPException(400, f"unknown marker class {label!r}")
    with cam.lock:
        frame, detections = cam.frame, list(cam.detections)
    if frame is None:
        raise HTTPException(409, "no camera picture yet")
    if kind == "cards":
        return frame, card_boxes(detections, label)
    empty = request.app.state.booth.empty_table
    if empty is None:
        raise HTTPException(409, "photograph the empty table first")
    return frame, marker_boxes(frame, empty, label)


# ---- page and preview --------------------------------------------------------

@router.get("/train")
async def train_page():
    return FileResponse(STATIC / "train.html")


@router.get("/api/train/preview.jpg")
async def preview(request: Request, kind: str, label: str):
    """The camera picture with the boxes that would be saved, in green."""
    import cv2

    try:
        frame, boxes = _proposed(request, kind, label)
    except HTTPException:
        jpeg = _camera(request).jpeg(annotated=False)
        if not jpeg:
            raise
        return Response(jpeg, media_type="image/jpeg")
    frame = frame.copy()
    line = max(2, frame.shape[1] // 480)
    for b in boxes:
        cv2.rectangle(frame, (int(b.x1), int(b.y1)), (int(b.x2), int(b.y2)), (80, 220, 80), line)
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return Response(buf.tobytes(), media_type="image/jpeg")


# ---- taking photos -----------------------------------------------------------

class PhotoIn(BaseModel):
    kind: str
    label: str


@router.post("/api/train/photo")
async def take_photo(body: PhotoIn, request: Request):
    """Save the current frame with its boxes. Saves nothing if no box was found."""
    frame, boxes = _proposed(request, body.kind, body.label)
    dataset = _dataset(body.kind)
    problem = None
    if not boxes:
        problem = "no card found" if body.kind == "cards" else "no marker found"
    elif body.kind == "cards" and len(boxes) > MAX_BOXES_PER_CARD:
        problem = "more than one card in view"  # their boxes would all get this card's name
    if not problem:
        dataset.save(frame, boxes)
    return {"saved": not problem, "problem": problem, "boxes": len(boxes), "count": dataset.counts()[body.label]}


@router.post("/api/train/empty-table")
async def empty_table(request: Request):
    cam = _camera(request)
    with cam.lock:
        frame = cam.frame
    if frame is None:
        raise HTTPException(409, "no camera picture yet")
    request.app.state.booth.empty_table = frame.copy()
    return {"ok": True}


@router.post("/api/train/undo")
async def undo(body: PhotoIn):
    """Delete the most recent photo of this kind."""
    removed = _dataset(body.kind).delete_last()
    return {"removed": removed}


# ---- training ----------------------------------------------------------------

class TrainIn(BaseModel):
    kind: str


@router.post("/api/train/run")
async def run(body: TrainIn):
    _dataset(body.kind)
    if job.get("process") and job["process"].poll() is None:
        raise HTTPException(409, f"already training {job['kind']}")
    log = DATASETS / body.kind / "train.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    out = log.open("w")
    process = subprocess.Popen([sys.executable, "-m", "booth.training.train", body.kind],
                               cwd=REPO, stdout=out, stderr=subprocess.STDOUT)
    job.update(kind=body.kind, process=process, log=log)
    return {"started": body.kind}


@router.post("/api/train/use-new-model")
async def use_new_model(request: Request):
    """Load the freshly trained models into the running camera."""
    return _camera(request).load_detectors(reload=True)


@router.get("/api/train/status")
async def status(request: Request):
    cards, marker = _dataset("cards"), _dataset("marker")
    state = None
    if job.get("process"):
        code = job["process"].poll()
        lines = job["log"].read_text(errors="replace").splitlines() if job["log"].exists() else []
        state = {"kind": job["kind"], "running": code is None, "exit_code": code,
                 "log": [ln for ln in lines if ln.strip()][-12:]}
    return {
        "cards": cards.counts(), "marker": marker.counts(),
        "photos": {"cards": cards.photos(), "marker": marker.photos()},
        "empty_table": request.app.state.booth.empty_table is not None,
        "models": _camera(request).models,
        "job": state,
    }
