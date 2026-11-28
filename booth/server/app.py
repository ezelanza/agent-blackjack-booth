"""Booth server: camera loop, table state, agent calls, and the screens.

Pages:

- ``/``        Home: links to every page.
- ``/play``    The game for the TV: the table, Ace's call, the scoreboard, and the agent platform.
               Its Simulation button switches between the real table and the simulated one.
- ``/camera``  What the overhead camera sees, with detections.
- ``/train``    Set up the table: draw the zones, test detection (``tools.py``), and teach the models your
               own cards and turn marker (``training.py``). ``/setup`` and ``/detect`` redirect to its tabs.
- ``/report``   How many people played, how they did against the agent, and the agent's calls (``stats.py``).

The booth has two tables: the real one, read by the overhead camera, and a simulated one
(``sim.VirtualTable``: a virtual dealer and visitors) for rehearsals and demos. Each keeps its
own scoreboard, names, and agent session. ``vision.mode`` picks the one it starts with, and
``POST /api/mode/{camera|simulated}`` switches while it runs.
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
from fastapi.responses import FileResponse, RedirectResponse, Response

from ..agent.memory import Memory
from ..agent.player import AgentPlayer
from ..agent.remote import RemoteAgent
from ..agent.player import count_from, decide, hard_spot_why
from ..rules import Rules
from ..config import load_config, save_setting
from ..sim import VirtualTable, Visitor
from .. import stats
from ..table import Table
from ..vision.camera import OverheadCamera, VisionSettings
from . import tools, training

STATIC = Path(__file__).parent / "static"


class Game:
    """One table and what reads it: the overhead camera, or the simulated dealer and visitors."""

    def __init__(self, mode: str, table: Table, source: Any, period: float, agent: Any):
        self.mode, self.table, self.source, self.period, self.agent = mode, table, source, period, agent
        self.recorded_round = 0


class Booth:
    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        a = cfg["agent"]
        self.url = os.getenv("AGENT_URL") or a.get("url")
        self.games: dict[str, Game] = {}
        self.cam: OverheadCamera | None = None  # opened on first use: camera mode or a tool page
        self.lock = asyncio.Lock()
        self.clients: set[WebSocket] = set()
        self.thinking = False
        self.paused = False       # simulated mode: the virtual dealer waits for the Next button
        self.hold_for_agent = False  # simulated mode: wait on the agent's turn for Next (off: the simulation runs on its own)
        self.step_from: int | None = None  # simulated mode: action number when Next was pressed
        self.camera_error: str | None = None  # why camera mode is not available
        self.link: dict[str, Any] = {}
        self.last_sig = ""
        self.empty_table = None  # photo of the empty table, for teaching the marker on /train
        self.dealer_day: dict[str, dict[str, Any]] = {}  # per table: the dealer's wins today, from stats
        self.mode = ""
        wanted = cfg["vision"]["mode"]
        if self.set_mode(wanted, wait_s=10) and wanted != "simulated":
            print(f"Camera mode is not available: {self.camera_error}. Starting on the simulated table.", flush=True)
            self.set_mode("simulated")

    def _agent(self) -> Any:
        """The agent, with its own session for each table."""
        a, session = self.cfg["agent"], uuid.uuid4().hex[:8]
        if self.url:  # the agent runs as a service on Agent Toolkit
            return RemoteAgent(self.url, session, token=os.getenv("AGENT_TOKEN"),
                               timeout_s=a.get("timeout_seconds", 10) + 2, ca_bundle=a.get("ca_bundle"))
        return AgentPlayer(Memory(), session, model=a.get("model"),  # the agent runs in this process
                           use_llm=a.get("use_llm", True), timeout_s=a.get("timeout_seconds", 10),
                           ca_bundle=a.get("ca_bundle"))

    def _new_game(self, mode: str) -> Game:
        t, rules = self.cfg["table"], Rules.from_config(self.cfg.get("rules"))
        if mode == "simulated":
            sim_cfg = self.cfg.get("simulation", {})
            visitors = [Visitor(x["name"], x.get("mistake_rate", 0.15)) for x in sim_cfg.get("visitors", [])]
            table = Table([x.name for x in visitors], t.get("agent_name", "Ace"), t.get("agent_seat"), rules)
            return Game(mode, table, VirtualTable(table, visitors, seed=sim_cfg.get("seed", 7)),
                        sim_cfg.get("step_seconds", 0.8), self._agent())
        table = Table(t["players"], t.get("agent_name", "Ace"), t.get("agent_seat"), rules)
        return Game(mode, table, self.camera(), 0.2, self._agent())

    def set_mode(self, mode: str, wait_s: float = 3) -> str | None:
        """Play on the real table (``camera``) or the simulated one. Returns why not, or None."""
        if mode not in ("camera", "simulated"):
            return f"unknown mode: {mode}"
        if mode == "camera":
            cam = self.camera()
            status = cam.load_detectors()
            for _ in range(int(wait_s * 10)):  # a camera that was just opened takes a moment for its first picture
                if cam.frame is not None:
                    break
                time.sleep(0.1)
            self.camera_error = ("no picture from the camera: plug in the USB camera and run ./booth.sh restart"
                                 if cam.frame is None else
                                 f"the card model is not ready: {status['cards']}" if status["cards"] != "ok"
                                 else f"the marker model is not ready: {status['marker']}"
                                 if self.cfg["vision"].get("marker_model") and status["marker"] != "ok" else None)
            if self.camera_error:
                return self.camera_error
        if mode == self.mode:
            return None
        if mode not in self.games:
            self.games[mode] = self._new_game(mode)
        self.mode = mode
        self._fresh_turn()
        return None

    def _fresh_turn(self) -> None:
        """Each table starts its own turn, call, and talk; the scoreboard stays with the table."""
        agent = self.game.agent
        mode = self.mode
        self.talk: list[dict[str, Any]] = []
        self.decisions: dict[int, list[dict[str, Any]]] = {}
        self.review: dict[str, Any] | None = None
        self.turn: dict[str, Any] | None = None  # the agent's current turn: hard spot or routine
        self.awaiting: dict[str, Any] | None = None  # with hold_for_agent: the call the dealer has not carried out yet
        self.step_from = None
        if mode == "simulated":  # the simulation runs on its own: no one has to press anything
            self.paused, self.hold_for_agent = False, False
        self.link = {"remote": isinstance(agent, RemoteAgent),  # where the agent runs, and its last answer
                     "host": agent.host if isinstance(agent, RemoteAgent) else None,
                     "last": None, "health": self.link.get("health")}

    def set_agent_seat(self, seat: int) -> None:
        """Seat the agent first (0), in the middle, or last. The real table moves it between rounds only
        (ValueError otherwise); the simulated table starts again with the agent there. The camera's marker
        reach and config.yaml follow, so a restart keeps the seat."""
        if not 0 <= seat <= len(self.cfg["table"].get("players") or []):
            raise ValueError("no such seat")
        cam_game = self.games.get("camera")
        if cam_game:
            try:
                cam_game.table.move_agent(seat)
            except ValueError:
                if not self.simulated:
                    raise
                del self.games["camera"]     # mid-hand while away: it starts again when the real table is chosen
        self.cfg["table"]["agent_seat"] = seat
        if "simulated" in self.games:        # the simulated dealer never waits for an empty table: deal again
            self.games["simulated"] = self._new_game("simulated")
        if self.simulated:
            self._fresh_turn()
        if self.cam is not None:
            self.cam.settings.agent_seat = seat
        save_setting("table", "agent_seat", seat)

    @property
    def game(self) -> Game:
        return self.games[self.mode]

    @property
    def simulated(self) -> bool:
        return self.mode == "simulated"

    @property
    def table(self) -> Table:
        return self.game.table

    @property
    def source(self) -> Any:
        return self.game.source

    @property
    def agent(self) -> Any:
        return self.game.agent

    def camera(self) -> OverheadCamera:
        """The overhead camera, for camera mode and the tool pages. Opened on first use."""
        if self.cam is None:
            settings = VisionSettings.from_config(self.cfg["vision"])
            # The marker reaches farther for the agent's zone. From the config, as Table places the agent:
            # the camera opens before any table exists.
            t = self.cfg["table"]
            players = len(t.get("players") or [])
            settings.agent_seat = players if t.get("agent_seat") is None else min(t["agent_seat"], players)
            self.cam = OverheadCamera(settings)
            self.cam.start()
        return self.cam

    # ---- loop --------------------------------------------------------------

    async def run(self) -> None:
        while True:
            t0 = time.monotonic()
            try:
                async with self.lock:
                    if self.simulated and not self.paused and not self.holding():
                        self.source.step()
                    elif self.simulated and self.step_from is not None:
                        self.source.step()  # Next: keep stepping until the dealer does something
                        if self.source.action_no != self.step_from:
                            self.step_from = None
                    self.table.observe(self.source.observe())
                    need = self.table.need_agent
                    finished = self.table.phase == "results" and self.game.recorded_round != self.table.round_no
                if finished:
                    await self.finish_round()
                if need and not self.thinking:
                    asyncio.create_task(self.run_agent())
                await self.broadcast()
            except Exception as exc:  # keep the booth alive; show the problem on /play
                self.table.alerts.append(f"Server error: {type(exc).__name__}: {exc}")
            await asyncio.sleep(max(0.0, self.game.period - (time.monotonic() - t0)))

    def holding(self) -> bool:
        """With hold_for_agent, the virtual dealer stops while the agent decides, and then
        until the dealer carries out its call (the Next button)."""
        return self.hold_for_agent and (self.table.need_agent or self.awaiting is not None)

    @staticmethod
    def spot(state: dict[str, Any]) -> dict[str, Any]:
        """Is the agent's turn a hard spot? The same test the agent makes before it asks its model."""
        hand = state["seats"][state["current"]]["hand"]
        _, tc, _ = count_from(state)
        m = decide.invoke({"hand": hand["cards"], "dealer_up": state["dealer"]["cards"][0],
                           "true_count": tc, "can_leave": "leave" in state["legal"]})
        why = hard_spot_why(hand, state["dealer"]["cards"][0], m)
        return {"round": state["round"], "hard_spot": bool(why), "why": why}

    async def run_agent(self) -> None:
        t, agent = self.table, self.agent
        self.thinking = True
        started, rnd, cards = time.monotonic(), t.round_no, len(t.agent.hand.cards)
        self.turn = self.spot(t.public_state())
        await self.broadcast()
        try:
            d = await asyncio.to_thread(agent.play, t.public_state())
            if d.served_by is None:
                d.served_by = "agent in this booth"
                d.latency_ms = round((time.monotonic() - started) * 1000)
            self.link["last"] = {"round": rnd, "action": d.action, "served_by": d.served_by,
                                 "remote_ok": self.link["remote"] and d.served_by.startswith("agent service"),
                                 "latency_ms": d.latency_ms, "source": d.source, "model": d.model,
                                 "decided_by": d.decided_by, "overrode_math": d.overrode_math,
                                 "math_action": d.math_action,
                                 "note": d.note, "at": time.strftime("%H:%M:%S"),
                                 "route": d.route, "hard_spot": d.hard_spot, "guardrails": d.guardrails, "llm_ms": d.llm_ms,
                                 "agent_pod": d.agent_pod, "agent_node": d.agent_node,
                                 "agent_platform": d.agent_platform}
            await asyncio.sleep(max(0.0, self.cfg["agent"].get("min_think_seconds", 1.5) - (time.monotonic() - started)))
            async with self.lock:
                # A decision once started is finished even if the marker flickers; not if the table moved on.
                if (self.table is not t or t.round_no != rnd or t.phase != "playing" or t.current is not t.agent
                        or t.agent_action is not None or len(t.agent.hand.cards) != cards):
                    return  # the table moved on, or the booth switched tables
                t.set_agent_action(d.action)
                if self.hold_for_agent and self.simulated:  # the simulated dealer waits for Next; a real one doesn't
                    self.awaiting = {"round": rnd, "action": d.action}
                self.decisions.setdefault(rnd, []).append(d.to_dict())
                if d.table_talk:
                    self.talk.append({"round": rnd, "text": d.table_talk})
        finally:
            self.thinking = False
        await self.broadcast()

    async def finish_round(self) -> None:
        t, game = self.table, self.game
        game.recorded_round = t.round_no
        state = t.public_state()
        self.review = {**(t.last_round or {}), "decisions": self.decisions.get(t.round_no, [])}
        if t.last_round:  # for /report
            try:
                await asyncio.to_thread(stats.record_round, self.mode, t.last_round, self.review["decisions"])
                self.dealer_day[self.mode] = await asyncio.to_thread(stats.day_totals, self.mode)
            except OSError as exc:
                t.alerts.append(f"Could not save the round for /report: {exc}")
        for old in [r for r in self.decisions if r < t.round_no - 3]:
            del self.decisions[old]
        await asyncio.to_thread(game.agent.record_round, state)

    # ---- views -------------------------------------------------------------

    def dealer_today(self) -> dict[str, Any]:
        """The dealer's wins today on this table: kept across restarts and Reset scores (Start over on /report clears it)."""
        day = self.dealer_day.get(self.mode)
        if day is None or day["day"] != time.strftime("%Y-%m-%d"):
            day = self.dealer_day[self.mode] = stats.day_totals(self.mode)
        return day

    def view(self) -> dict[str, Any]:
        t = self.table
        c = t.count
        return {"state": t.public_state(), "agent_name": t.agent.name, "thinking": self.thinking,
                "talk": self.talk[-4:], "review": self.review,
                "count": {"running": c.running, "true": round(c.true_count, 1), "remaining": c.remaining},
                "mode": self.mode, "simulated": self.simulated, "camera_error": self.camera_error, "paused": self.paused or self.holding(),
                "hold_for_agent": self.hold_for_agent, "sim_paused": self.paused,
                "awaiting": self.awaiting, "link": self.link, "turn": self.turn, "dealer_today": self.dealer_today(),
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


@app.middleware("http")
async def no_stale_pages(request, call_next):
    """Browsers check for a newer page, script or picture on every load, so an update shows at once."""
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-cache")
    return response

app.include_router(tools.router)
app.include_router(training.router)


@app.get("/api/state")
async def state():
    return booth.view()


DEFAULT_LINKS = [
    {"label": "Intel® Agent Toolkit", "note": "Build agents like Ace", "url": "https://github.com/intel/agent-toolkit"},
    {"label": "Intel® Software Catalog", "note": "For developers: toolkits, models, blueprints",
     "url": "https://swcatalog.intel.com/developers"},
]


def _links() -> list[dict[str, str]]:
    """The QR codes on /play: config.yaml ``links``, or the defaults."""
    links = booth.cfg.get("links") or DEFAULT_LINKS
    return [{"label": str(x.get("label", "")), "note": str(x.get("note", "")), "url": str(x["url"])} for x in links if x.get("url")]


@app.get("/api/links")
async def links():
    return _links()


@app.get("/api/qr/{i}.svg")
async def qr(i: int):
    """The QR code of configured link ``i``: only configured links, never any URL passed in."""
    links = _links()
    if not 0 <= i < len(links):
        raise HTTPException(404, "no such link")
    try:
        import io

        import segno
    except ImportError:
        raise HTTPException(503, "QR codes need the segno package: run ./booth.sh update")
    buf = io.BytesIO()
    segno.make(links[i]["url"], error="m").save(buf, kind="svg", scale=10, border=2, dark="#000000", light="#ffffff")
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "max-age=3600"})


@app.post("/api/mode/{mode}")
async def set_mode(mode: str):
    """Switch to the real table (``camera``) or the simulated one (``simulated``)."""
    if mode not in ("camera", "simulated"):
        raise HTTPException(404, f"unknown mode: {mode}")
    async with booth.lock:
        error = await asyncio.to_thread(booth.set_mode, mode)
    await booth.broadcast()
    if error:
        raise HTTPException(409, f"Camera mode is not available: {error}")
    return {"mode": booth.mode}


@app.post("/api/sim/{command}")
async def sim_control(command: str):
    """Simulated mode only: ``pause``, ``auto``, ``hold`` (auto, but wait on the agent's turn),
    or ``next`` (one dealer action; on the agent's turn, carry out its call)."""
    if not booth.simulated:
        raise HTTPException(409, "the table is not simulated")
    async with booth.lock:
        if command in ("pause", "auto", "hold"):
            keep = booth.hold_for_agent or booth.paused  # a call still waiting for the dealer stays
            booth.paused = command == "pause"
            booth.hold_for_agent = command == "hold" or (command == "pause" and booth.hold_for_agent)
            booth.step_from = None
            if command == "auto" or not keep:
                booth.awaiting = None
        elif command == "next" and booth.hold_for_agent:
            if booth.awaiting is not None and booth.step_from is None:  # carry out the agent's call
                booth.awaiting = None
                booth.step_from = booth.source.action_no
        elif command == "next":
            booth.paused = True
            if booth.step_from is None:
                booth.step_from = booth.source.action_no
        else:
            raise HTTPException(404, f"unknown command: {command}")
    await booth.broadcast()
    return {"paused": booth.paused, "hold_for_agent": booth.hold_for_agent}


@app.post("/api/players/{seat}")
async def rename_player(seat: int, body: dict[str, str]):
    """Rename a visitor's seat. The tally stays with the seat."""
    async with booth.lock:
        try:
            old = booth.table.rename(seat, body.get("name", ""))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        if booth.simulated:
            booth.source.rename(old, booth.table.seats[seat].name)
    await booth.broadcast()
    return {"seat": seat, "name": booth.table.seats[seat].name}


@app.post("/api/agent-seat/{seat}")
async def set_agent_seat(seat: int):
    """Where the agent plays: 0 first, 1 in the middle, 2 last (from the dealer's left)."""
    async with booth.lock:
        try:
            await asyncio.to_thread(booth.set_agent_seat, seat)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
    await booth.broadcast()
    return {"agent_seat": booth.table.agent_seat}


@app.post("/api/scores/reset")
async def reset_scores():
    """Start the tally against the agent again from zero."""
    async with booth.lock:
        booth.table.reset_scores()
    await booth.broadcast()
    return {"reset": True}


@app.post("/api/round/restart")
async def restart_round():
    """Clear the current round off the screen and deal it again (the cards go back to the deck)."""
    async with booth.lock:
        booth.table.restart_round()
        booth.awaiting = None
        booth.turn = None
        booth.step_from = None
    await booth.broadcast()
    return {"round": booth.table.round_no, "phase": booth.table.phase}


@app.post("/api/agent/check")
async def agent_check():
    """Ask the agent service whether it is up, and how long that takes."""
    if not isinstance(booth.agent, RemoteAgent):
        result = {"ok": True, "host": None, "latency_ms": 0, "error": None}
    else:
        result = await asyncio.to_thread(booth.agent.health)
    booth.link["health"] = {**result, "at": time.strftime("%H:%M:%S")}
    await booth.broadcast()
    return result


@app.get("/api/report")
async def report(simulated: bool = False):
    """The numbers for /report: people, games, and the agent's calls. Real table only unless simulated=true."""
    small = (booth.cfg.get("report") or {}).get("small_model", "qwen3-4b")
    return await asyncio.to_thread(stats.report, simulated, stats.STATS, small)


@app.post("/api/report/visitor")
async def report_visitor():
    """Someone stopped by the booth without playing."""
    return {"stopped_by": await asyncio.to_thread(stats.add_visitor)}


@app.post("/api/report/start-over")
async def report_start_over():
    """Archive the numbers so far (stats/archive/) and count from zero."""
    archived = await asyncio.to_thread(stats.start_over)
    booth.dealer_day.clear()  # the dealer's day counts from zero too
    await booth.broadcast()
    return {"archived_to": archived}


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
async def home_page():
    return FileResponse(STATIC / "home.html")


@app.get("/dealer")
async def dealer_page():
    """The dealer screen is gone: its next step and warnings are on /play."""
    return RedirectResponse("/play")


@app.get("/play")
async def play_page():
    return FileResponse(STATIC / "play.html")


@app.get("/report")
async def report_page():
    return FileResponse(STATIC / "report.html")


@app.get("/camera")
async def camera_page():
    return FileResponse(STATIC / "camera.html")


@app.get("/intel-logo.svg")
async def intel_logo():
    return FileResponse(STATIC / "intel-logo.svg", media_type="image/svg+xml")


@app.get("/common.js")
async def common_js():
    return FileResponse(STATIC / "common.js", media_type="text/javascript")
