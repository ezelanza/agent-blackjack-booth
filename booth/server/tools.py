"""The APIs behind the Zones and Test detection tabs of /train (the "Set up the table" page):

- Zones: draw the camera's zones (felt, dealer, one per seat) on the live picture.
- Test detection: every card and the marker found, and what each seat reads.

``/setup`` and ``/detect`` redirect to those tabs. Both work in simulated mode too: the booth then
opens the camera just for them.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from pydantic import BaseModel

from ..table import Observation
from ..vision.reading import kind_of, zone_of
from ..vision.zones import Zone, detect_felt, save_zones, suggest_zones, zone_names

STATIC = Path(__file__).parent / "static"
router = APIRouter()


def _booth(request: Request):
    return request.app.state.booth


# ---- pages and pictures ------------------------------------------------------

@router.get("/setup")
async def setup_page():
    """Drawing the zones is the Zones tab of /train now."""
    return RedirectResponse("/train?tab=zones")


@router.get("/detect")
async def detect_page():
    """The detection test is the Test detection tab of /train now."""
    return RedirectResponse("/train?tab=test")


@router.get("/camera/raw.jpg")
async def camera_raw(request: Request):
    return _jpeg(_booth(request).camera().jpeg(annotated=False))


@router.get("/camera/annotated.jpg")
async def camera_annotated(request: Request):
    return _jpeg(_booth(request).camera().jpeg(annotated=True))


def _jpeg(data: bytes | None) -> Response:
    if not data:
        raise HTTPException(404, "no camera picture yet")
    return Response(data, media_type="image/jpeg")


# ---- /setup ------------------------------------------------------------------

class ZonesIn(BaseModel):
    zones: dict[str, list[list[float]]]


@router.get("/api/setup")
async def setup_state(request: Request):
    booth = _booth(request)
    cam = booth.camera()
    names = zone_names(len(booth.table.seats))
    with cam.lock:
        zones = ([cam.felt] if cam.felt else []) + cam.zones
        frame = cam.frame
    return {
        "seats": _seats(booth),
        "names": names,
        "zones": {z.name: z.points for z in zones if z.name in names},
        "source": str(cam.settings.source),
        "camera": _camera_status(cam),
        "frame_size": [frame.shape[1], frame.shape[0]] if frame is not None else None,
        "zones_file": cam.settings.zones_file,
    }


@router.put("/api/setup/zones")
async def setup_save(body: ZonesIn, request: Request):
    booth = _booth(request)
    unknown = set(body.zones) - set(zone_names(len(booth.table.seats)))
    if unknown:
        raise HTTPException(400, f"unknown zone(s): {', '.join(sorted(unknown))}")
    try:
        zones = {name: Zone.from_any(name, points) for name, points in body.zones.items()}
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc
    cam = booth.camera()
    save_zones(cam.settings.zones_file, zones)
    cam.set_zones(list(zones.values()))
    return await setup_state(request)


@router.post("/api/setup/detect-felt")
async def setup_detect_felt(request: Request):
    booth = _booth(request)
    frame = booth.camera().frame
    if frame is None:
        raise HTTPException(409, "no camera picture yet")
    points = await asyncio.to_thread(detect_felt, frame)
    if not points:
        raise HTTPException(404, "no green felt found: check the camera view and the lighting")
    return {"points": points, "suggested": suggest_zones(points, len(booth.table.seats))}


# ---- /detect -----------------------------------------------------------------

class ConfidenceIn(BaseModel):
    value: float
    kind: str = "cards"  # "cards" or "marker"


@router.put("/api/detect/confidence")
async def detect_confidence(body: ConfidenceIn, request: Request):
    """Change a threshold live, until the booth restarts: the cards' (config ``vision.confidence``)
    or the marker's (``vision.marker_confidence``)."""
    if body.kind not in ("cards", "marker"):
        raise HTTPException(400, "kind must be cards or marker")
    low = 0.15 if body.kind == "cards" else 0.05
    if not low <= body.value <= 0.95:
        raise HTTPException(400, f"confidence must be between {low} and 0.95")
    settings = _booth(request).camera().settings
    if body.kind == "marker":
        settings.marker_confidence = round(body.value, 2)
    else:
        settings.confidence = round(body.value, 2)
    return {body.kind: round(body.value, 2)}


@router.post("/api/detect/start")
async def detect_start(request: Request):
    return await asyncio.to_thread(_booth(request).camera().load_detectors)


@router.get("/api/detect")
async def detect_state(request: Request):
    booth = _booth(request)
    cam = booth.camera()
    with cam.lock:
        detections, zones, now, frame = list(cam.detections), list(cam.zones), cam.reading, cam.frame
    return {
        "models": cam.models,
        "camera": _camera_status(cam),
        "picture": f"{frame.shape[1]}×{frame.shape[0]}" if frame is not None else None,
        "seats": _seats(booth),
        "confidence": cam.settings.confidence,
        "marker_confidence": cam.settings.marker_confidence,
        "now": _reading(now),
        "stable": _reading(cam.observe()),
        "detections": [{"label": d.label, "conf": round(d.conf, 2), "kind": kind_of(d.label),
                        "zone": zone_of(d.x, d.y, zones), "used": d.conf >= cam.threshold(d.label),
                        "threshold": cam.threshold(d.label)}
                       for d in sorted(detections, key=lambda d: -d.conf)],
    }


# ---- helpers -----------------------------------------------------------------

def _seats(booth) -> list[dict[str, Any]]:
    return [{"name": s.name, "agent": s.is_agent} for s in booth.table.seats]


def _camera_status(cam) -> str:
    return cam.error or ("ok" if cam.frame is not None else "starting")


def _reading(obs: Observation) -> dict[str, Any]:
    return {"dealer": [str(c) for c in obs.dealer], "marker": obs.marker,
            "seats": {i: [str(c) for c in cards] for i, cards in obs.seats.items()}}
