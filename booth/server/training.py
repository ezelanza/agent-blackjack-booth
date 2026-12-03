"""The /train page: take labelled photos of your own cards and turn marker, then train on them.

Cards: pick a card, hold it alone in front of the camera, record. The boxes come
from the current card model, renamed to the card you picked (``autolabel.py``).

Marker: photograph the empty table, put the marker on it, save. The box is
whatever is new and round.

Hand: lay a hand card by card, overlapped as in a game, saying which card you add;
each photo names the new boxes after it and keeps the earlier cards' names.

Deck: scan each card once (flat, apart, on the empty table), then generate overlapped hands
from those scans on the booth's own table (``booth.training.synth``), so training needs
minutes of photos, not hours.

Train: runs ``booth.training.train`` in the background and shows its log.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from ..config import HOME, REPO
from ..training.autolabel import MAX_NEW_BOXES, card_boxes, hand_boxes, marker_boxes
from ..training.dataset import CARD_CLASSES, MARKER_CLASSES, Dataset
from ..training.deck import Deck, find_cards_explained, guess, straighten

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


def _hand(request: Request) -> dict:
    """The hand being built on the Real hands tab: its boxes so far, with names, and its cards in order."""
    st = request.app.state
    if not hasattr(st, "hand"):
        st.hand = {"known": [], "cards": []}
    return st.hand


def _proposed(request: Request, kind: str, label: str):
    """The latest frame and the boxes a photo of it would be saved with."""
    cam = _camera(request)
    if kind == "hand":
        frame, _ = _proposed(request, "cards", label)  # same checks: card name, card model, a picture
        with cam.lock:
            detections = list(cam.detections)
        boxes, _new = hand_boxes(detections, _hand(request)["known"], label, frame.shape[1])
        return frame, boxes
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


def _find_preview(request: Request):
    """The camera picture with what the card scan sees now: a green outline for each card it would cut
    out, a red box with the reason for each shape it leaves out, and a line saying how many cards."""
    import cv2
    import numpy as np

    cam = _camera(request)
    with cam.lock:
        frame = cam.frame.copy() if cam.frame is not None else None
    if frame is None:
        return None
    empty = request.app.state.booth.empty_table
    if empty is None:
        empty = cv2.imread(str(_deck().root / "table.jpg"))
    rejected: list = []
    quads, why = find_cards_explained(frame, empty, rejected)
    line = max(2, frame.shape[1] // 480)
    scale = max(0.6, frame.shape[1] / 1600)
    for x, y, w, h, reason in rejected:
        cv2.rectangle(frame, (x, y), (x + w, y + h), (80, 80, 240), line)
        cv2.putText(frame, reason, (x, max(20, y - 6)), cv2.FONT_HERSHEY_SIMPLEX, scale * 0.8, (80, 80, 240), line)
    for q in quads:
        cv2.polylines(frame, [q.astype(np.int32)], True, (80, 220, 80), line + 1)
    status = (f"{len(quads)} card{'s' if len(quads) != 1 else ''} found" if quads
              else "No card found" + (f": {', '.join(why)}" if why else ": lay it flat, face up, inside the picture"))
    cv2.rectangle(frame, (0, 0), (frame.shape[1], int(48 * scale)), (0, 0, 0), -1)
    cv2.putText(frame, status, (12, int(34 * scale)), cv2.FONT_HERSHEY_SIMPLEX, scale * 1.1,
                (80, 220, 80) if quads else (80, 80, 240), line)
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return buf.tobytes() if ok else None


@router.get("/api/train/preview.jpg")
async def preview(request: Request, kind: str, label: str):
    """The camera picture with the boxes that would be saved, in green. ``kind=find``: what the card
    scan sees now (Some cards and Whole deck tabs)."""
    import asyncio

    import cv2

    if kind == "find":
        jpeg = await asyncio.to_thread(_find_preview, request)
        if not jpeg:
            raise HTTPException(404, "no camera picture yet")
        return Response(jpeg, media_type="image/jpeg")

    try:
        frame, boxes = _proposed(request, kind, label)
    except HTTPException:
        jpeg = _camera(request).jpeg(annotated=False)
        if not jpeg:
            raise
        return Response(jpeg, media_type="image/jpeg")
    frame = frame.copy()
    line = max(2, frame.shape[1] // 480)
    in_hand = set(_hand(request)["cards"]) if kind == "hand" else set()
    for b in boxes:
        color = (230, 160, 60) if b.label in in_hand else (80, 220, 80)  # blue: already in the hand
        cv2.rectangle(frame, (int(b.x1), int(b.y1)), (int(b.x2), int(b.y2)), color, line)
        if kind == "hand":
            cv2.putText(frame, b.label, (int(b.x1), max(20, int(b.y1) - 6)), cv2.FONT_HERSHEY_SIMPLEX,
                        max(0.6, frame.shape[1] / 1600), color, line)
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


@router.post("/api/train/hand/start")
async def hand_start(request: Request):
    """Start a new hand on the Real hands tab."""
    request.app.state.hand = {"known": [], "cards": []}
    return {"cards": []}


@router.post("/api/train/hand/add")
async def hand_add(body: PhotoIn, request: Request):
    """Photograph the hand with the card just laid, named ``body.label``. Saves into the cards set."""
    hand = _hand(request)
    if body.label in hand["cards"]:
        return {"saved": False, "problem": f"{body.label} is already in this hand", "cards": hand["cards"]}
    frame, boxes = _proposed(request, "hand", body.label)
    new = sum(b.label == body.label for b in boxes)
    problem = ("no new card found: lay it so its corner shows" if not new else
               "more than one new card: lay one card at a time" if new > MAX_NEW_BOXES else None)
    if not problem:
        _dataset("cards").save(frame, boxes)
        hand["known"], hand["cards"] = boxes, hand["cards"] + [body.label]
    return {"saved": not problem, "problem": problem, "cards": hand["cards"], "new_boxes": new,
            "count": _dataset("cards").counts()[body.label]}


@router.get("/api/train/photos-of")
async def photos_of(kind: str, label: str):
    """How many photos show this card or marker: alone, and in hands."""
    dataset = _dataset("cards" if kind == "hand" else kind)
    if label not in dataset.classes:
        raise HTTPException(400, f"unknown class {label!r}")
    return dataset.photos_of(label)


@router.post("/api/train/delete-label")
async def delete_label(body: PhotoIn):
    """Delete every photo that shows this card (or the marker), so it can be photographed again."""
    dataset = _dataset("cards" if body.kind == "hand" else body.kind)
    if body.label not in dataset.classes:
        raise HTTPException(400, f"unknown class {body.label!r}")
    return {"deleted": dataset.delete_class(body.label), "count": dataset.counts()[body.label]}


@router.get("/api/train/hand/peek")
async def hand_peek(request: Request, label: str):
    """Live, for the guide: does the camera see a new card (the one about to be added)?"""
    try:
        _frame, boxes = _proposed(request, "hand", label)
    except HTTPException as e:
        return {"new_boxes": 0, "problem": e.detail}
    return {"new_boxes": sum(b.label == label for b in boxes), "problem": None}


@router.post("/api/train/hand/finish")
async def hand_finish(request: Request):
    """The hand is done: count it, and clear it for the next one."""
    hand = _hand(request)
    built = len(hand["cards"]) >= 2
    if built:
        request.app.state.hands_built = getattr(request.app.state, "hands_built", 0) + 1
    request.app.state.hand = {"known": [], "cards": []}
    return {"finished": built, "cards": hand["cards"], "built": getattr(request.app.state, "hands_built", 0)}


# ---- the Whole deck tab: scan each card once, then generate training photos ---------------

def _deck() -> Deck:
    return Deck(DATASETS / "deck")


@router.post("/api/train/deck/table")
async def deck_table(request: Request):
    """Photograph the empty table: the background for the scan and for the generated photos."""
    cam = _camera(request)
    with cam.lock:
        frame = cam.frame
    if frame is None:
        raise HTTPException(409, "no camera picture yet")
    request.app.state.booth.empty_table = frame.copy()
    _deck().save_table(frame)
    return {"ok": True}


@router.post("/api/train/deck/find")
async def deck_find(request: Request):
    """Find the cards lying on the table, cut each one out upright, and guess its name.
    In a worker thread: it runs the card model once per card, which must not block the server."""
    import asyncio

    cam = _camera(request)
    cam.models_paused.set()  # the camera stops reading cards for these seconds, so the scan isn't starved
    try:
        return await asyncio.to_thread(_deck_find, request)
    finally:
        cam.models_paused.clear()


def _deck_find(request: Request) -> dict:
    import base64

    import cv2

    cam = _camera(request)
    empty = request.app.state.booth.empty_table
    if empty is None:  # after a restart, the empty-table photo is still on disk; without one, the
        empty = cv2.imread(str(_deck().root / "table.jpg"))  # scan finds the card's white face
        if empty is not None:
            request.app.state.booth.empty_table = empty
    if not cam.cards:
        cam.load_detectors()
    with cam.lock:
        frame = cam.frame.copy() if cam.frame is not None else None
    if frame is None:
        raise HTTPException(409, "no camera picture yet")
    h, w = frame.shape[:2]
    found = []
    quads, why = find_cards_explained(frame, empty)
    for quad in quads:
        xs, ys = quad[:, 0], quad[:, 1]
        region = (max(0.0, xs.min() / w - 0.01), max(0.0, ys.min() / h - 0.01),
                  min(1.0, xs.max() / w + 0.01), min(1.0, ys.max() / h + 0.01))
        detections = cam.cards.detect(frame, region) if cam.cards else []
        name, rel = guess(quad, detections)
        image = straighten(frame, quad)
        ok, jpg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
        found.append({"quad": quad, "image": image, "rel": rel, "guess": name,
                      "thumb": "data:image/jpeg;base64," + base64.b64encode(jpg.tobytes()).decode()})
    request.app.state.deck_found = found
    _deck().measure(quads)  # every scan on this table measures the cards' size here
    have = set(_deck().cards())
    return {"cards": [{"i": i, "guess": f["guess"], "thumb": f["thumb"], "scanned": f["guess"] in have}
                      for i, f in enumerate(found)], "left_out": why}


class DeckNames(BaseModel):
    names: list[str]   # one per card found, in order; "" to skip one


@router.post("/api/train/deck/save")
async def deck_save(body: DeckNames, request: Request):
    """Keep the cards found, under the names he confirmed."""
    found = getattr(request.app.state, "deck_found", [])
    names = [n.strip().upper() for n in body.names]
    bad = [n for n in names if n and n not in CARD_CLASSES]
    if bad:
        raise HTTPException(400, f"not a card name: {', '.join(bad)} (use 5H, 10C, KS…)")
    if len([n for n in names if n]) != len({n for n in names if n}):
        raise HTTPException(400, "the same card is named twice")
    deck = _deck()
    for f, name in zip(found, names):
        if name:
            deck.save_card(name, f["image"], f["quad"], f["rel"])
    request.app.state.deck_found = []
    return {"scanned": deck.cards()}


class GenerateIn(BaseModel):
    n: int = 1200


@router.post("/api/train/generate")
async def generate(body: GenerateIn):
    """Generate training photos from the scanned deck, in the background (booth.training.synth)."""
    if job.get("process") and job["process"].poll() is None:
        raise HTTPException(409, f"busy: {job['kind']} is running")
    log = DATASETS / "deck" / "generate.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen([sys.executable, "-m", "booth.training.synth", "--n", str(max(100, min(body.n, 5000)))],
                               cwd=REPO, stdout=log.open("w"), stderr=subprocess.STDOUT, start_new_session=True)
    job.update(kind="generate", process=process, log=log, stopped=False)
    return {"started": "generate"}


@router.post("/api/train/empty-table")
async def empty_table(request: Request):
    cam = _camera(request)
    with cam.lock:
        frame = cam.frame
    if frame is None:
        raise HTTPException(409, "no camera picture yet")
    request.app.state.booth.empty_table = frame.copy()
    return {"ok": True}


class DeckStartOverIn(BaseModel):
    photos_too: bool = False  # also delete the photos taken on the Some cards and Real hands tabs


@router.post("/api/train/deck/start-over")
async def deck_start_over(body: DeckStartOverIn):
    """For a new deck: delete the scanned cards and the photos generated from them, forget the card size
    and corner spots measured from the old scans (the empty-table photo stays), and put the card model
    that came with the booth back as models/cards.pt (the trained one is kept as cards.replaced-<time>.pt),
    so training starts from it, not from the old deck. The loaded model keeps working until "Use the new model"."""
    import datetime as dt
    import shutil
    deck = _deck()
    scans = deck.cards()
    for name in scans:
        (deck.root / f"{name}.png").unlink(missing_ok=True)
    meta = deck.meta()
    meta.update(card_px=[], corners=[])
    deck.meta_file.write_text(json.dumps(meta))
    cards = DATASETS / "cards"
    generated = list(cards.glob("images/*/synth_*.jpg"))
    for p in generated + list(cards.glob("labels/*/synth_*.txt")):
        p.unlink(missing_ok=True)
    photos = 0
    if body.photos_too:
        for p in list(cards.glob("images/*/*.jpg")):
            p.unlink(missing_ok=True)
            photos += 1
        for p in cards.glob("labels/*/*.txt"):
            p.unlink(missing_ok=True)
    weights, original = HOME / "models" / "cards.pt", REPO / "models" / "cards.pt"
    moved = None
    if weights.exists() and original.exists() and weights.resolve() != original.resolve():
        moved = weights.with_name(f"cards.replaced-{dt.datetime.now():%Y%m%d-%H%M%S}.pt")
        weights.rename(moved)
        shutil.copy2(original, weights)
    return {"scans": len(scans), "generated": len(generated), "photos": photos,
            "weights_moved_to": moved.name if moved else None}


@router.post("/api/train/marker/scan")
async def marker_scan(request: Request):
    """Cut the marker out of the camera picture against the empty table: one photo is enough."""
    import base64

    import cv2

    from ..training.marker_synth import scan

    cam = _camera(request)
    empty = request.app.state.booth.empty_table
    if empty is None:
        empty = cv2.imread(str(_deck().root / "table.jpg"))
    with cam.lock:
        frame = cam.frame.copy() if cam.frame is not None else None
    try:
        body = await request.json()
    except Exception:
        body = {}
    at = (float(body["x"]), float(body["y"])) if isinstance(body, dict) and "x" in body and "y" in body else None
    try:
        r = scan(frame, empty, at=at)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return {"size": r["size"], "at": r["at"], "thumb": "data:image/jpeg;base64," + base64.b64encode(r["thumb"]).decode()}


@router.post("/api/train/marker/generate")
async def marker_generate(body: GenerateIn):
    """Generate marker training photos from the one scan, in the background (booth.training.marker_synth)."""
    if job.get("process") and job["process"].poll() is None:
        raise HTTPException(409, f"busy: {job['kind']} is running")
    log = DATASETS / "marker_scan" / "generate.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen([sys.executable, "-m", "booth.training.marker_synth", "--n", str(max(50, min(body.n, 2000)))],
                               cwd=REPO, stdout=log.open("w"), stderr=subprocess.STDOUT, start_new_session=True)
    job.update(kind="generate-marker", process=process, log=log, stopped=False)
    return {"started": "generate-marker"}


@router.post("/api/train/marker/start-over")
async def marker_start_over():
    """For a new marker object: delete every marker photo, and move the trained marker weights aside
    (models/marker.pt -> marker.replaced-<time>.pt), so the next training starts fresh from yolo11n
    instead of from the old marker. The model the booth is using stays loaded until "Use the new model"."""
    import datetime as dt
    import shutil
    deleted = _dataset("marker").delete_class("marker")
    for p in list((DATASETS / "marker").glob("images/*/synth_*.jpg")) + list((DATASETS / "marker").glob("labels/*/synth_*.txt")):
        p.unlink(missing_ok=True)  # generated photos without a marker have no marker box, so delete_class misses them
    shutil.rmtree(DATASETS / "marker_scan", ignore_errors=True)
    weights = HOME / "models" / "marker.pt"
    moved = None
    if weights.exists():
        moved = weights.with_name(f"marker.replaced-{dt.datetime.now():%Y%m%d-%H%M%S}.pt")
        weights.rename(moved)
    return {"deleted": deleted, "weights_moved_to": moved.name if moved else None}


@router.post("/api/train/undo")
async def undo(body: PhotoIn):
    """Delete the most recent photo of this kind."""
    removed = _dataset(body.kind).delete_last()
    return {"removed": removed}


# ---- training ----------------------------------------------------------------

class TrainIn(BaseModel):
    kind: str
    fix: str | list[str] | None = None  # cards only: retrain just these cards (booth.training.train --fix)
    while_playing: bool = False  # lowest CPU priority and half the cores, so the camera and /play keep their speed


@router.post("/api/train/run")
async def run(body: TrainIn):
    _dataset(body.kind)
    if job.get("process") and job["process"].poll() is None:
        raise HTTPException(409, f"already training {job['kind']}")
    args = [sys.executable, "-m", "booth.training.train", body.kind]
    kind = body.kind
    if body.fix:
        cards = sorted({c.strip().upper() for c in ([body.fix] if isinstance(body.fix, str) else body.fix) if c.strip()})
        if body.kind != "cards" or not cards or any(c not in CARD_CLASSES for c in cards):
            raise HTTPException(400, "fix needs kind cards and card names such as 7H")
        unscanned = [c for c in cards if c not in _deck().cards()]
        if unscanned:
            raise HTTPException(409, f"scan {', '.join(unscanned)} first (Some cards tab)")
        args += ["--fix", ",".join(cards)]
        kind = "cards-fix"
    log = DATASETS / body.kind / "train.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    out = log.open("w")
    env = dict(os.environ)
    if body.while_playing:   # lowest CPU priority, and train.py uses half the cores and one data loader
        env["TRAIN_WHILE_PLAYING"] = "1"
        if shutil.which("nice"):
            args = ["nice", "-n", "19", *args]
    process = subprocess.Popen(args, cwd=REPO, stdout=out, stderr=subprocess.STDOUT, env=env, start_new_session=True)
    job.update(kind=kind, process=process, log=log, while_playing=body.while_playing, stopped=False)
    return {"started": kind, "while_playing": body.while_playing}


STARTED = time.time()  # the booth loads its models at start: that counts as "used" for models older than this


def _mtime(p: Path) -> float:
    return p.stat().st_mtime if p.exists() else 0.0


def _newest(paths) -> float:
    return max((p.stat().st_mtime for p in paths), default=0.0)


@router.post("/api/train/use-new-model")
async def use_new_model(request: Request):
    """Load the freshly trained models into the running camera."""
    result = _camera(request).load_detectors(reload=True)
    request.app.state.models_used_at = time.time()
    return result


@router.post("/api/train/stop")
async def stop():
    """Stop the training (or photo generation) that is running, with its data loaders. Nothing is installed:
    the booth keeps the model it uses, and a stopped training can simply be started again."""
    process = job.get("process")
    if not process or process.poll() is not None:
        raise HTTPException(409, "nothing is running")
    import signal
    job["stopped"] = True
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    for _ in range(50):            # up to 5 s, then make sure
        if process.poll() is not None:
            break
        await asyncio.sleep(0.1)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    note = "Nothing was installed; the booth keeps its current model."
    if job["kind"].startswith("generate"):   # half a set would look finished: a new run makes the whole set again
        folder = DATASETS / ("marker" if job["kind"] == "generate-marker" else "cards")
        for old in list(folder.glob("images/*/synth_*.jpg")) + list(folder.glob("labels/*/synth_*.txt")):
            old.unlink(missing_ok=True)
        note = "The photos made so far were deleted; generate again to make the whole set."
    with job["log"].open("a") as f:
        f.write(f"\nStopped from /train. {note}\n")
    return {"stopped": job["kind"]}


@router.get("/api/train/status")
async def status(request: Request):
    cards, marker = _dataset("cards"), _dataset("marker")
    state = None
    if job.get("process"):
        code = job["process"].poll()
        lines = job["log"].read_text(errors="replace").splitlines() if job["log"].exists() else []
        state = {"kind": job["kind"], "running": code is None, "exit_code": code,
                 "while_playing": job.get("while_playing", False), "stopped": job.get("stopped", False),
                 "log": [ln for ln in lines if ln.strip()][-12:]}
    return {
        "cards": cards.counts(), "marker": marker.counts(), "hands": cards.hand_counts(),
        "marker_scan": {"scanned": (DATASETS / "marker_scan" / "marker.png").exists(),
                        "generated": sum(1 for _ in (DATASETS / "marker").glob("images/*/synth_*.jpg"))},
        # When each step last happened, so /train can tell which step is next (a newer scan makes
        # Generate the next step again, and so on).
        "times": {"marker_scan": _mtime(DATASETS / "marker_scan" / "marker.png"),
                  "marker_generated": _newest((DATASETS / "marker").glob("images/*/synth_*.jpg")),
                  "marker_trained": _mtime(HOME / "models" / "marker.pt"),
                  "cards_scan": _newest(_deck().root.glob("*.png")),
                  "cards_generated": _newest((DATASETS / "cards").glob("images/*/synth_*.jpg")),
                  "cards_trained": _mtime(HOME / "models" / "cards.pt"),
                  "models_used": getattr(request.app.state, "models_used_at", STARTED)},
        "deck": {"scanned": _deck().cards(), "table": (_deck().root / "table.jpg").exists(),
                 # when each card was last photographed: /train asks for a new photo before fixing one card
                 "scan_times": {c: _mtime(_deck().root / f"{c}.png") for c in _deck().cards()},
                 "size_known": bool(_deck().card_height_px()),
                 "generated": sum(1 for _ in (DATASETS / "cards").glob("images/*/synth_*.jpg"))},
        "hand": {"cards": _hand(request)["cards"], "built": getattr(request.app.state, "hands_built", 0)},
        "photos": {"cards": cards.photos(), "marker": marker.photos()},
        "empty_table": request.app.state.booth.empty_table is not None,
        "models": _camera(request).models,
        "job": state,
    }
