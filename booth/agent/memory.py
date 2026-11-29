"""What the agent remembers, in Agent Toolkit's Redis when ``REDIS_URL`` is set.

- **Visitor profiles**: rounds played, rounds that beat, tied, or lost to the
  agent, blackjacks, and plays that differ from basic strategy ("stayed on
  hard 12 against 2"), which the agent uses for table talk.
- **The agent's own recent rounds**: count, plays, and result.
- **The agent's record against the math**: how its rounds ended when the model went against the
  math's advice, and when it didn't. The model reads it before each move, so its own results
  can teach it when its hunches pay. Kept in the backend only; no screen shows it.

Memory covers one booth day (the booth's local date, or ``AGENT_MEMORY_SCOPE``),
so a visitor who comes back later the same day is recognized by name. Visitors
left with a default seat name ("Seat 2") are remembered for the session only,
since different people sit there. Everything stored was public at the table.
"""

from __future__ import annotations

import datetime
import json
import os
import time
from typing import Any

from ..cards import parse
from ..rules import SAY, hand_value
from ..strategy import advise

TTL_S = 36 * 3600
RESULT = {"blackjack": "won", "win": "won", "push": "tied", "lose": "lost", "bust": "lost", "left": "lost"}
EMPTY_RECORD = {"against": {"won": 0, "tied": 0, "lost": 0}, "followed": {"won": 0, "tied": 0, "lost": 0}}
COME_BACK_S = 600  # a visitor whose last round was this long ago came back (a break), not just played on
EMPTY = {"rounds": 0, "beat": 0, "tie": 0, "lost": 0, "blackjacks": 0, "mistakes": 0, "examples": []}


def default_scope() -> str:
    return datetime.date.today().isoformat()


def is_default_name(name: str) -> bool:
    return name.lower().startswith("seat ")


class Memory:
    def __init__(self, scope: str | None = None, redis_url: str | None = None):
        self.scope = os.getenv("AGENT_MEMORY_SCOPE") or scope or default_scope()
        self._local: dict[str, Any] = {}
        self._redis = None
        url = redis_url or os.getenv("REDIS_URL")
        if url:
            import redis  # optional dependency
            self._redis = redis.Redis.from_url(url, decode_responses=True)

    def _key(self, kind: str, name: str, session: str) -> str:
        who = name.strip().lower()
        if is_default_name(name):
            who = f"{session}:{who}"
        return f"blackjack-booth:{self.scope}:{kind}:{who}"

    def _load(self, key: str, default: Any) -> Any:
        if self._redis is not None:
            raw = self._redis.get(key)
            return json.loads(raw) if raw else default
        return self._local.get(key, default)

    def _save(self, key: str, value: Any) -> None:
        if self._redis is not None:
            self._redis.set(key, json.dumps(value), ex=TTL_S)
        else:
            self._local[key] = value

    # ---- reads -------------------------------------------------------------

    def profile(self, name: str, session: str) -> dict[str, Any]:
        return self._load(self._key("visitor", name, session), dict(EMPTY, examples=[]))

    def summary(self, name: str, session: str) -> str:
        p = self.profile(name, session)
        if not p["rounds"]:
            return f"{name}: first round today"
        text = (f"{name}: {p['rounds']} round{'s' if p['rounds'] != 1 else ''}, beat you {p['beat']}, "
                f"tied {p['tie']}, lost {p['lost']}, blackjacks {p['blackjacks']}, "
                f"basic-strategy misses {p['mistakes']}")
        if p["examples"]:
            text += " (" + "; ".join(p["examples"]) + ")"
        return text

    def history(self, session: str) -> list[str]:
        return self._load(self._key("agent", "history", session), [])

    def record(self, session: str) -> dict[str, dict[str, int]]:
        """Ace's rounds today, split by whether the model went against the math in that round."""
        return self._load(self._key("agent", "record", session), json.loads(json.dumps(EMPTY_RECORD)))

    def record_line(self, session: str) -> str:
        """The record as the model reads it: "Against the math today: 6 rounds, won 1, tied 1, lost 4. ..."""
        rec = self.record(session)
        def part(label: str, r: dict[str, int]) -> str:
            n = sum(r.values())
            if not n:
                return f"{label}: no rounds yet."
            return (f"{label}: {n} round{'s' if n != 1 else ''}, won {r['won']} ({r['won'] / n:.0%}), "
                    f"tied {r['tied']}, lost {r['lost']} ({r['lost'] / n:.0%}).")
        return " ".join([part("When you went against the math today", rec["against"]),
                         part("When you followed it", rec["followed"])])

    # ---- writes ------------------------------------------------------------

    def record_round(self, state: dict[str, Any], session: str, decisions: list[dict[str, Any]]) -> None:
        last = state.get("last_round")
        if not last or not last["dealer"]:
            return
        up = parse(last["dealer"][0])
        for r in last["results"]:
            if r["is_agent"]:
                continue
            key = self._key("visitor", r["name"], session)
            p = self._load(key, dict(EMPTY, examples=[]))
            p["rounds"] += 1
            p["last_seen"] = time.time()   # when this visitor last played: "came back" means after a break
            if "versus_agent" in r:
                p[r["versus_agent"]] += 1
            p["blackjacks"] += r["hand"]["outcome"] == "blackjack"
            for miss in _misses(r["hand"], up):
                p["mistakes"] += 1
                p["examples"] = (p["examples"] + [miss])[-3:]
            self._save(key, p)

        me = next((r for r in last["results"] if r["is_agent"]), None)
        if me and decisions:
            plays = [SAY[d["action"]].lower() + (" (index play)" if d["deviation"] else "") for d in decisions]
            line = (f"round {last['round']}: true count {decisions[0]['true_count']:+.1f}; "
                    f"said {', '.join(plays)}; result {me['hand']['outcome']}")
            key = self._key("agent", "history", session)
            self._save(key, (self._load(key, []) + [line])[-3:])

            result = RESULT.get(me["hand"]["outcome"])
            if result:
                rec = self.record(session)
                rec["against" if any(d.get("overrode_math") for d in decisions) else "followed"][result] += 1
                self._save(self._key("agent", "record", session), rec)


def _misses(hand: dict[str, Any], up) -> list[str]:
    """Plays that differ from basic strategy (count ignored; visitors are not expected to count)."""
    out = []
    cards = [parse(c) for c in hand["cards"]]
    n = 2
    for action in hand["actions"]:
        at = cards[:n]
        basic = advise(at, up, 0.0, can_leave=(n == 2)).basic
        if basic != action:
            total, soft = hand_value(at)
            verb = {"stand": "stayed on", "hit": "took one more on", "leave": "left"}[action]
            out.append(f"{verb} {'soft' if soft else 'hard'} {total} against {up.rank} "
                       f"(basic strategy: {SAY[basic].lower()})")
        n += action == "hit"
    return out
