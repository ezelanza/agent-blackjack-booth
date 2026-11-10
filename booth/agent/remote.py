"""Booth-side client for the agent service on Intel Agent Toolkit.

Same interface as ``AgentPlayer`` (``play``, ``record_round``). If the
service is unreachable or slow, the booth plays the math locally for that
decision, so a round never stalls on the network.
"""

from __future__ import annotations

import datetime
import json
import ssl
import urllib.request
from typing import Any

from .memory import Memory
from .player import AgentPlayer, Decision


class RemoteAgent:
    def __init__(self, url: str, session: str, token: str | None = None,
                 timeout_s: float = 12.0, ca_bundle: str | None = None):
        self.base = f"{url.rstrip('/')}/sessions/{session}"
        self.token = token
        self.timeout_s = timeout_s
        self.ssl = ssl.create_default_context(cafile=ca_bundle) if ca_bundle else None
        self.scope = datetime.date.today().isoformat()  # booth's local date = one booth day
        self.fallback = AgentPlayer(Memory(self.scope), session, use_llm=False)

    def _post(self, path: str, state: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            self.base + path, data=json.dumps({"state": state, "scope": self.scope}).encode(), method="POST",
            headers={"Content-Type": "application/json",
                     **({"Authorization": f"Bearer {self.token}"} if self.token else {})})
        with urllib.request.urlopen(req, timeout=self.timeout_s, context=self.ssl) as resp:
            return json.loads(resp.read())

    def _decide(self, path: str, state: dict[str, Any], local) -> Decision:
        try:
            return Decision(**self._post(path, state))
        except Exception as exc:  # booth must keep playing: fall back to the math
            d = local(state)
            d.note = f"agent service unavailable: {type(exc).__name__}"
            return d

    def play(self, state: dict[str, Any]) -> Decision:
        return self._decide("/play", state, self.fallback.play)

    def record_round(self, state: dict[str, Any]) -> None:
        self.fallback.record_round(state)
        try:
            self._post("/rounds", state)
        except Exception:
            pass
