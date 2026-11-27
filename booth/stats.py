"""Booth metrics for /report: every finished round, kept on disk, and the numbers worked out from them.

The booth appends one JSON line per finished round to ``BOOTH_HOME/stats/rounds.jsonl`` (who played,
how each hand ended, what Ace did, and each agent call). Visitors who stopped by without playing are
counted with a button on /report (``visitors.jsonl``). The files are in ``BOOTH_HOME``, so they survive
restarts and ``./booth.sh update``.

**Start over** on /report moves both files to ``stats/archive/<date-time>/`` (nothing is deleted) and
counts from zero again: use it after testing, before the booth opens.

People are not identified, so "people who played" is an estimate: a new person sits down when a seat's
name changes, or when a seat plays again after sitting out a round or after a break (``NEW_PERSON_GAP_S``).
Renaming the seat on /play when someone new sits down makes the count exact.
"""

from __future__ import annotations

import json
import shutil
import statistics
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

from .config import HOME

STATS = HOME / "stats"
NEW_PERSON_GAP_S = 300  # a seat that plays again after 5 minutes counts as a new person
_lock = threading.Lock()


def _append(name: str, row: dict[str, Any], root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    with _lock, (root / name).open("a") as f:
        f.write(json.dumps(row, default=str) + "\n")


def _read(name: str, root: Path) -> list[dict[str, Any]]:
    p = root / name
    if not p.exists():
        return []
    rows = []
    for line in p.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # a line cut short by a power cut: skip it
    return rows


def record_round(mode: str, last_round: dict[str, Any], decisions: list[dict[str, Any]], root: Path = STATS) -> None:
    """Keep one finished round: called by the booth when a round is settled."""
    players, agent = [], None
    for r in last_round.get("results", []):
        h = r["hand"]
        row = {"seat": r["seat"], "name": r["name"], "outcome": h.get("outcome"), "points": h.get("points"),
               "count_plays": len(h.get("count_plays") or [])}
        if r["is_agent"]:
            agent = row
        else:
            players.append({**row, "versus_agent": r.get("versus_agent")})
    calls = [{"action": d.get("action"), "source": d.get("source"), "hard_spot": d.get("hard_spot"),
              "model": d.get("model"), "route": d.get("route"), "served_by": d.get("served_by"),
              "latency_ms": d.get("latency_ms"), "llm_ms": d.get("llm_ms"), "note": d.get("note"),
              "deviation": d.get("deviation"), "guardrails": d.get("guardrails"),
              "decided_by": d.get("decided_by", "math"), "overrode_math": d.get("overrode_math"),
              "math_action": d.get("math_action")} for d in decisions]
    _append("rounds.jsonl", {"t": time.time(), "mode": mode, "round": last_round.get("round"),
                             "dealer_total": last_round.get("dealer_total"), "players": players,
                             "agent": agent, "calls": calls}, root)


def day_totals(mode: str, root: Path = STATS, day: str | None = None) -> dict[str, Any]:
    """The dealer's day on one table (``camera`` or ``simulated``), from every hand played today:
    hands it won (the player lost, busted or left), tied, and lost, and its score (minus the players' points)."""
    day = day or time.strftime("%Y-%m-%d")
    t = {"day": day, "wins": 0, "ties": 0, "losses": 0, "score": 0.0, "hands": 0}
    for r in _read("rounds.jsonl", root):
        if r.get("mode") != mode or time.strftime("%Y-%m-%d", time.localtime(r["t"])) != day:
            continue
        for h in r["players"] + ([r["agent"]] if r.get("agent") else []):
            o = h.get("outcome")
            t["hands"] += 1
            t["score"] -= h.get("points") or 0
            if o in ("lose", "bust", "left"):
                t["wins"] += 1
            elif o == "push":
                t["ties"] += 1
            elif o in ("win", "blackjack"):
                t["losses"] += 1
    t["score"] = round(t["score"], 1)
    return t


def add_visitor(root: Path = STATS) -> int:
    """Someone stopped by without playing. Returns the total so far."""
    _append("visitors.jsonl", {"t": time.time()}, root)
    return len(_read("visitors.jsonl", root))


def start_over(root: Path = STATS) -> str | None:
    """Archive the current numbers and count from zero. Returns the archive folder, or None if empty."""
    files = [root / n for n in ("rounds.jsonl", "visitors.jsonl") if (root / n).exists()]
    if not files:
        return None
    dest = root / "archive" / time.strftime("%Y-%m-%d_%H-%M-%S")
    dest.mkdir(parents=True, exist_ok=True)
    with _lock:
        for f in files:
            shutil.move(str(f), dest / f.name)
    return str(dest)


def _pct(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def _p(values: list[float], q: float) -> int | None:
    if not values:
        return None
    values = sorted(values)
    return round(values[min(len(values) - 1, int(q * len(values)))])


def count_people(rounds: list[dict[str, Any]]) -> int:
    """Estimate how many different people played (see the module docstring). Each table on its own."""
    people = 0
    for mode in {r["mode"] for r in rounds}:
        last: dict[int, tuple[int, float, str]] = {}  # seat -> (round number in this list, time, name)
        for i, r in enumerate(x for x in rounds if x["mode"] == mode):
            for p in r["players"]:
                prev = last.get(p["seat"])
                if prev is None or prev[2] != p["name"] or prev[0] != i - 1 or r["t"] - prev[1] > NEW_PERSON_GAP_S:
                    people += 1
                last[p["seat"]] = (i, r["t"], p["name"])
    return people


def _norm(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def routing(calls: list[dict[str, Any]], small_model: str) -> dict[str, Any]:
    """What the gateway's router did: of the turns a model answered, how many routine turns went to the
    small model, and how many hard spots to a bigger one. A model counts as small when its name contains
    ``small_model`` (letters and digits only, any case: "qwen3-4b" matches "Qwen/Qwen3-4B-Instruct-2507")."""
    small = _norm(small_model)
    answered = [c for c in calls if c.get("source") == "llm" and c.get("model")]
    routine = [c for c in answered if not c.get("hard_spot")]
    hard = [c for c in answered if c.get("hard_spot")]
    on_small = lambda c: small in _norm(c["model"])
    r_small = sum(1 for c in routine if on_small(c))
    h_big = sum(1 for c in hard if not on_small(c))
    return {"small_model": small_model, "answered": len(answered),
            "on_small": sum(1 for c in answered if on_small(c)),
            "routine": len(routine), "routine_on_small": r_small, "routine_on_small_pct": _pct(r_small, len(routine)),
            "hard": len(hard), "hard_on_big": h_big, "hard_on_big_pct": _pct(h_big, len(hard))}


def report(include_simulated: bool = False, root: Path = STATS, small_model: str = "qwen3-4b") -> dict[str, Any]:
    """The numbers for /report. By default only the real table (camera mode) counts."""
    every = _read("rounds.jsonl", root)
    rounds = [r for r in every if include_simulated or r.get("mode") == "camera"]
    visitors = _read("visitors.jsonl", root)
    hands = [p for r in rounds for p in r["players"]]
    versus = Counter(p.get("versus_agent") for p in hands)
    ace = Counter((r.get("agent") or {}).get("outcome") for r in rounds if r.get("agent"))
    calls = [c for r in rounds for c in r["calls"]]
    remote = [c for c in calls if str(c.get("served_by") or "").startswith("agent service")]
    latencies = [c["latency_ms"] for c in calls if c.get("latency_ms") is not None]
    llm = [c["llm_ms"] for c in calls if c.get("llm_ms") is not None]
    hard = [c for c in calls if c.get("hard_spot")]
    by_hour = Counter(time.strftime("%a %b %d, %H:00", time.localtime(r["t"])) for r in rounds)
    people = count_people(rounds)
    seat_names = sorted({p["name"] for p in hands})
    top = Counter()
    for p in hands:
        if p.get("versus_agent") == "beat":
            top[p["name"]] += 1
    return {
        "since": rounds[0]["t"] if rounds else None, "last": rounds[-1]["t"] if rounds else None,
        "include_simulated": include_simulated,
        "simulated_rounds": sum(1 for r in every if r.get("mode") == "simulated"),
        "people": {"played": people, "stopped_by": len(visitors), "total": people + len(visitors),
                   "names": len(seat_names)},
        "rounds": len(rounds), "hands": len(hands),
        "hands_per_person": round(len(hands) / people, 1) if people else None,
        "versus_agent": {"beat": versus["beat"], "tie": versus["tie"], "lost": versus["lost"],
                         "beat_pct": _pct(versus["beat"], len(hands))},
        "ace": {"win": ace["win"] + ace["blackjack"], "blackjack": ace["blackjack"], "push": ace["push"],
                "lose": ace["lose"] + ace["bust"], "bust": ace["bust"], "left": ace["left"],
                "win_pct": _pct(ace["win"] + ace["blackjack"], sum(ace.values()))},
        "routing": routing(calls, small_model),
        "calls": {"total": len(calls), "agent_service": len(remote),
                  "hard_spots": len(hard), "hard_spot_pct": _pct(len(hard), len(calls)),
                  "model_wrote_line": sum(1 for c in calls if c.get("source") == "llm"),
                  "math_only": sum(1 for c in calls if c.get("source") != "llm"),
                  "count_plays": sum(1 for c in calls if c.get("deviation")),
                  "model_moves": sum(1 for c in calls if c.get("decided_by") == "model"),
                  "model_moves_pct": _pct(sum(1 for c in calls if c.get("decided_by") == "model"), len(calls)),
                  "against_math": sum(1 for c in calls if c.get("overrode_math")),
                  "followed_math_pct": _pct(sum(1 for c in calls if c.get("decided_by") == "model" and not c.get("overrode_math")),
                                            sum(1 for c in calls if c.get("decided_by") == "model")),
                  "latency_ms": {"median": round(statistics.median(latencies)) if latencies else None,
                                 "p95": _p(latencies, 0.95)},
                  "llm_ms": {"median": round(statistics.median(llm)) if llm else None, "p95": _p(llm, 0.95)},
                  "models": Counter(c.get("model") or "none (math only)" for c in calls).most_common(),
                  "actions": Counter(c.get("action") for c in calls).most_common(),
                  "notes": Counter(c["note"] for c in calls if c.get("note")).most_common(5)},
        "by_hour": [[h, n] for h, n in by_hour.items()],  # rounds are in time order
        "top_winners": top.most_common(5),
    }
