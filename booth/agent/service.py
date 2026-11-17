"""The agent as a service on the Intel Agent Toolkit cluster.

The booth server sends the table state when it is the agent's turn, and
the finished round afterwards. Every card at this table is face-up, so the
state contains only what anyone at the table can see.

Run it with::

    uvicorn booth.agent.service:app --host 0.0.0.0 --port 8080

Environment:

``OPENAI_BASE_URL``, ``OPENAI_API_KEY``  Agent Toolkit GenAI Gateway and the agent's key.
``AGENT_MODEL``                          Model on the gateway, ``hybrid-router`` on the toolkit.
``AGENT_USE_LLM``                        ``false`` plays the math only.
``AGENT_LLM_TIMEOUT``                    Seconds before the math plays (default 20).
``REDIS_URL``                            Toolkit Redis for memory.
``AGENT_MEMORY_SCOPE``                   Memory scope for every session, for example an event name.
                                         Otherwise each request's ``scope`` (the booth's local date).
``AGENT_TOKEN``                          If set, requests must send ``Authorization: Bearer <token>``.
``POD_NAME``, ``NODE_NAME``              Where the agent runs (Kubernetes downward API), reported in each decision.
``AGENT_PLATFORM``                       The hardware, reported in each decision, for example ``AWS m8i · Intel Xeon 6``.
"""

from __future__ import annotations

import os
import secrets
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from .memory import Memory
from .player import AgentPlayer

app = FastAPI(title="Agent Blackjack Booth: agent service")
_agents: dict[str, AgentPlayer] = {}


def _check_token(authorization: str | None = Header(default=None)) -> None:
    token = os.getenv("AGENT_TOKEN")
    if token and not secrets.compare_digest(authorization or "", f"Bearer {token}"):
        raise HTTPException(401, "missing or wrong agent token")


def _agent(session: str, scope: str | None) -> AgentPlayer:
    if session not in _agents:
        _agents[session] = AgentPlayer(
            Memory(scope), session,
            use_llm=os.getenv("AGENT_USE_LLM", "true").lower() != "false",
            timeout_s=float(os.getenv("AGENT_LLM_TIMEOUT", "20")),
            ca_bundle=os.getenv("AGENT_CA_BUNDLE") or None,
        )
    return _agents[session]


class StateIn(BaseModel):
    state: dict[str, Any]
    scope: str | None = None  # the booth's local date
    decider: str = "agent"    # "agent": the decide tool makes the call; "llm": the model does


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/sessions/{session}/play", dependencies=[Depends(_check_token)])
def play(session: str, body: StateIn) -> dict[str, Any]:
    if not body.state.get("legal"):
        raise HTTPException(422, "it is not the agent's turn")
    return _agent(session, body.scope).play(body.state, body.decider).to_dict()


@app.post("/sessions/{session}/rounds", dependencies=[Depends(_check_token)])
def record_round(session: str, body: StateIn) -> dict[str, str]:
    _agent(session, body.scope).record_round(body.state)
    return {"status": "recorded"}
