"""Booth server: camera loop, table state, agent calls, and the screens.

Pages:

- ``/``        Table TV: hands, the score against the agent, its count and table talk, round review.
- ``/dealer``  Dealer screen: what to do next and any problem the camera found.
               It has no inputs; the dealer only follows it.
- ``/camera``  What the overhead camera sees, with detections.
- ``/setup``, ``/detect``  Calibration tools, in ``tools.py``.
- ``/train``    Teach the models your own cards and turn marker, in ``training.py``.

``vision.mode: simulated`` replaces the cameras, the dealer, and the visitors with
``sim.VirtualTable`` for rehearsals and demos.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response

from ..agent.memory import Memory
from ..agent.player import AgentPlayer
from ..agent.remote import RemoteAgent
from ..rules import Rules
from ..config import load_config
from ..sim import VirtualTable, Visitor
from ..table import Table
from ..vision.camera import OverheadCamera, VisionSettings
from . import tools, training

STATIC = Path(__file__).parent / "static"


class Booth:
    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        t, v = cfg["table"], cfg["vision"]
        self.simulated = v["mode"] == "simulated"
        sim_cfg = cfg.get("simulation", {})
        visitors = [Visitor(x["name"], x.get("mistake_rate", 0.15)) for x in sim_cfg.get("visitors", [])]
        players = [x.name for x in visitors] if self.simulated else t["players"]
        self.table = Table(players, t.get("agent_name", "Ace"), t.get("agent_seat"),
                           Rules.from_config(cfg.get("rules")))
        self.session = uuid.uuid4().hex[:8]
        a = cfg["agent"]
        url = os.getenv("AGENT_URL") or a.get("url")
        if url:  # the agent runs as a service on Agent Toolkit
            self.agent = RemoteAgent(url, self.session, token=os.getenv("AGENT_TOKEN"),
                                     timeout_s=a.get("timeout_seconds", 10) + 2, ca_bundle=a.get("ca_bundle"))
        else:    # the agent runs in this process
            self.agent = AgentPlayer(Memory(), self.session, model=a.get("model"),
                                     use_llm=a.get("use_llm", True), timeout_s=a.get("timeout_seconds", 10),
                                     ca_bundle=a.get("ca_bundle"))
        if self.simulated:
            self.source = VirtualTable(self.table, visitors, seed=sim_cfg.get("seed", 7))
            self.period = sim_cfg.get("step_seconds", 0.8)
        else:
            self.source = OverheadCamera(VisionSettings.from_config(v))
            status = self.source.load_detectors()
            if status["cards"] != "ok":
                raise RuntimeError(f"camera mode needs the card model: {status['cards']}")
            if v.get("marker_model") and status["marker"] != "ok":
                raise RuntimeError(f"marker model: {status['marker']}")
            self.source.start()
            self.period = 0.2
        self.lock = asyncio.Lock()
        self.clients: set[WebSocket] = set()
        self.thinking = False
        self.talk: list[dict[str, Any]] = []
        self.decisions: dict[int, list[dict[str, Any]]] = {}
        self.review: dict[str, Any] | None = None
        self.recorded_round = 0
        self.last_sig = ""
        self.preview: OverheadCamera | None = None  # camera for the tools in simulated mode
        self.empty_table = None  # photo of the empty table, for teaching the marker on /train

    def camera(self) -> OverheadCamera:
        """The overhead camera. In simulated mode it is opened only when a tool page asks."""
        if not self.simulated:
            return self.source
        if self.preview is None:
            self.preview = OverheadCamera(VisionSettings.from_config(self.cfg["vision"]))
            self.preview.start()
        return self.preview

    # ---- loop --------------------------------------------------------------

    async def run(self) -> None:
        while True:
            t0 = time.monotonic()
            try:
                async with self.lock:
                    if self.simulated:
                        self.source.step()
                    self.table.observe(self.source.observe())
                    need = self.table.need_agent
                    finished = self.table.phase == "results" and self.recorded_round != self.table.round_no
                if finished:
                    await self.finish_round()
                if need and not self.thinking:
                    asyncio.create_task(self.run_agent())
                await self.broadcast()
            except Exception as exc:  # keep the booth alive; show the problem on the dealer screen
                self.table.alerts.append(f"Server error: {type(exc).__name__}: {exc}")
            await asyncio.sleep(max(0.0, self.period - (time.monotonic() - t0)))

    async def run_agent(self) -> None:
        t = self.table
        self.thinking = True
        started, rnd, cards = time.monotonic(), t.round_no, len(t.agent.hand.cards)
        try:
            d = await asyncio.to_thread(self.agent.play, t.public_state())
            await asyncio.sleep(max(0.0, self.cfg["agent"].get("min_think_seconds", 1.5) - (time.monotonic() - started)))
            async with self.lock:
                if t.round_no != rnd or not t.need_agent or len(t.agent.hand.cards) != cards:
                    return  # the table moved on
                t.set_agent_action(d.action)
                self.decisions.setdefault(rnd, []).append(d.to_dict())
                if d.table_talk:
                    self.talk.append({"round": rnd, "text": d.table_talk})
        finally:
            self.thinking = False
        await self.broadcast()

    async def finish_round(self) -> None:
        t = self.table
        self.recorded_round = t.round_no
        state = t.public_state()
        self.review = {**(t.last_round or {}), "decisions": self.decisions.get(t.round_no, [])}
        for old in [r for r in self.decisions if r < t.round_no - 3]:
            del self.decisions[old]
        await asyncio.to_thread(self.agent.record_round, state)

    # ---- views -------------------------------------------------------------

    def view(self) -> dict[str, Any]:
        t = self.table
        c = t.count
        return {"state": t.public_state(), "agent_name": t.agent.name, "thinking": self.thinking,
                "talk": self.talk[-4:], "review": self.review,
                "count": {"running": c.running, "true": round(c.true_count, 1), "remaining": c.remaining},
                "simulated": self.simulated,
                "last_action": getattr(self.source, "last_action", "")}

    async def broadcast(self) -> None:
        msg = self.view()
        sig = json.dumps(msg, sort_keys=True, default=str)
        if sig == self.last_sig:
            return
        self.last_sig = sig
        for ws in list(self.clients):
            try:
                await ws.send_json(msg)
            except Exception:
                self.clients.discard(ws)


booth: Booth | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global booth
    booth = app.state.booth = Booth(load_config())
    task = asyncio.create_task(booth.run())
    yield
    task.cancel()


app = FastAPI(title="Agent Blackjack Booth", lifespan=lifespan)
app.include_router(tools.router)
app.include_router(training.router)


@app.get("/api/state")
async def state():
    return booth.view()


@app.get("/camera/frame")
async def camera_frame():
    if booth.simulated:
        return Response(booth.source.render_svg(), media_type="image/svg+xml")
    jpeg = booth.source.jpeg()
    if not jpeg:
        raise HTTPException(404, "no camera frame yet")
    return Response(jpeg, media_type="image/jpeg")


@app.websocket("/ws")
async def ws(socket: WebSocket):
    await socket.accept()
    booth.clients.add(socket)
    await socket.send_json(booth.view())
    try:
        while True:
            await socket.receive_text()
    except WebSocketDisconnect:
        booth.clients.discard(socket)


@app.get("/")
async def table_page():
    return FileResponse(STATIC / "table.html")


@app.get("/dealer")
async def dealer_page():
    return FileResponse(STATIC / "dealer.html")


@app.get("/camera")
async def camera_page():
    return FileResponse(STATIC / "camera.html")


@app.get("/common.js")
async def common_js():
    return FileResponse(STATIC / "common.js", media_type="text/javascript")
