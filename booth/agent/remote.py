"""Booth-side client for the agent service on Intel Agent Toolkit.

Same interface as ``AgentPlayer`` (``play``, ``record_round``). If the
service is unreachable or slow, the booth plays the math locally for that
decision, so a round never stalls on the network.
"""

from __future__ import annotations

import dataclasses
import datetime
import json
import ssl
import time
import urllib.parse
import urllib.request
from typing import Any

from .memory import Memory
from .player import AgentPlayer, Decision


class RemoteAgent:
    def __init__(self, url: str, session: str, token: str | None = None,
                 timeout_s: float = 12.0, ca_bundle: str | None = None):
        self.url = url.rstrip("/")
        self.host = urllib.parse.urlparse(self.url).netloc or self.url
        self.base = f"{self.url}/sessions/{session}"
        self.token = token
        self.timeout_s = timeout_s
        self.ssl = ssl.create_default_context(cafile=ca_bundle) if ca_bundle else None
        self.scope = datetime.date.today().isoformat()  # booth's local date = one booth day
        self.fallback = AgentPlayer(Memory(self.scope), session, use_llm=False)

    def _post(self, path: str, state: dict[str, Any], **extra: Any) -> dict[str, Any]:
        req = urllib.request.Request(
            self.base + path, data=json.dumps({"state": state, "scope": self.scope, **extra}).encode(), method="POST",
            headers={"Content-Type": "application/json",
                     **({"Authorization": f"Bearer {self.token}"} if self.token else {})})
        with urllib.request.urlopen(req, timeout=self.timeout_s, context=self.ssl) as resp:
            return json.loads(resp.read())

    def _decide(self, path: str, state: dict[str, Any], local, decider: str) -> Decision:
        started = time.monotonic()
        try:
            answer = self._post(path, state, decider=decider)
            known = {f.name for f in dataclasses.fields(Decision)}  # older or newer services may differ
            d = Decision(**{k: v for k, v in answer.items() if k in known})
            d.served_by = f"agent service at {self.host}"
        except Exception as exc:  # booth must keep playing: fall back to the math
            d = local(state)
            d.note = f"agent service unavailable: {type(exc).__name__}"
            d.served_by = "booth (local math)"
        d.latency_ms = round((time.monotonic() - started) * 1000)
        return d

    def health(self) -> dict[str, Any]:
        """Ask the agent service's /healthz, for the check button on the dealer screen."""
        started = time.monotonic()
        try:
            with urllib.request.urlopen(self.url + "/healthz", timeout=self.timeout_s, context=self.ssl) as resp:
                ok = json.loads(resp.read()).get("status") == "ok"
            error = None if ok else "unexpected answer"
        except Exception as exc:
            ok, error = False, f"{type(exc).__name__}: {exc}"
        return {"ok": ok, "host": self.host, "latency_ms": round((time.monotonic() - started) * 1000), "error": error}

    def play(self, state: dict[str, Any], decider: str = "agent") -> Decision:
        return self._decide("/play", state, self.fallback.play, decider)

    def record_round(self, state: dict[str, Any]) -> None:
        self.fallback.record_round(state)
        try:
            self._post("/rounds", state)
        except Exception:
            pass
