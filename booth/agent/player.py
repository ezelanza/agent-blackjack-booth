"""Ace, the agent player, built with LangChain.

On each of Ace's turns the agent runs three tools and one model call:

1. ``count_cards``    tool   Hi-Lo running and true count from every card seen since the shuffle
2. ``decide``         tool   basic strategy, or the index play when the count changes the decision
3. ``visitor_notes``  tool   what Ace remembers about each visitor (Redis on Agent Toolkit)
4. ``talk``           chain  prompt | model: Ace's line of table talk, as JSON

Who makes the call is set for each request (``decider``):

- ``agent`` (default): the ``decide`` tool makes the call, and the model only talks.
- ``llm``: the model gets the same table and count, but not the ``decide`` tool's answer,
  and makes the call itself. The agent still runs ``decide``, to record whether the model
  went against the math. An answer that is not a legal call falls back to the math.

The model is served by Intel Agent Toolkit behind its gateway (LiteLLM):

- Hybrid Router: ``AGENT_MODEL=hybrid-router`` lets the gateway choose the model for each
  request. In a hard spot (the count changes the play, or the math says leave) the prompt
  asks the model to explain the call carefully; the router sends harder requests to larger
  models. LiteLLM reports the model it chose in the ``x-litellm-model-name`` header.
- Guardrails: every request is checked before the model sees it. LiteLLM lists the checks
  in ``x-litellm-applied-guardrails``; a blocked request returns ``finish_reason == "content_filter"``.
- Langfuse: each request carries ``metadata`` (session, round, decision).

If the model is unreachable, slow, or blocked, Ace says a stock line. In ``agent`` mode
the call is the same either way.
"""

from __future__ import annotations

import json
import os
import random
import re
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx
from langchain_core.messages import AIMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import Runnable
from langchain_core.tools import StructuredTool, tool
from langchain_openai import ChatOpenAI

from ..cards import parse
from ..rules import HIT, LEAVE, SAY, STAND
from ..strategy import advise
from .memory import Memory

# ---- the prompt -------------------------------------------------------------

RULES = """You are "Ace", an expert blackjack player at a trade-show booth. You sit at the \
table next to 1-3 visitors and play against the house dealer, like they do. There are no \
bets. On your turn you say "one more" (take a card), "stay" (keep your hand), or "leave" \
(give up your hand; only on your first two cards). A win scores 1, a blackjack 1.5, a push 0, \
a leave -0.5, and a loss or bust -1. A count play earns +0.5 more: a call that differs from basic \
strategy because of the true count and matches the index play. Each round, a visitor beats you \
if they score more than you.

How you play:
- You count cards with Hi-Lo. The deck is a single 52-card deck and every card is dealt \
face-up, so you know exactly which cards are gone. You never know the order of the deck.
"""

TALK_RULES = """
Table talk:
- Say one short line (at most 20 words). Be friendly and family-safe. You may explain \
your count out loud; counting cards is a skill, not cheating. Tease visitors gently \
about their play, never insult.
- Never claim to know an unseen card.

- Speak as Ace about your own hand and your own call. Address a visitor by name only to \
tease them about their play.
"""

PERSONA = (RULES + """- The math makes your call: the count, basic strategy, and the index play if the count \
changes the decision (that call is a count play). You are told the call; you do not change it.
""" + TALK_RULES + """
Reply with JSON only, nothing else:
{"table_talk": "<line>"}""")

PERSONA_LLM_DECIDES = (RULES + """- You make your own call from the table and the count.
""" + TALK_RULES + """
Reply with JSON only, nothing else:
{"call": "one more" | "stay" | "leave", "table_talk": "<line>"}""")

HARD_SPOT = ("This is a hard spot. Think carefully about why this call is right, "
             "and let your line show it.")

TALK_PROMPT = ChatPromptTemplate.from_messages([("system", "{persona}"), ("human", "{table}")])

CALLS = {"one more": HIT, "hit": HIT, "stay": STAND, "stand": STAND, "leave": LEAVE}


# ---- tools --------------------------------------------------------------------

@tool
def count_cards(cards_seen: list[str], decks: int = 1) -> dict:
    """Hi-Lo running count, true count, and cards left, from every card seen since the shuffle."""
    seen = [parse(c) for c in cards_seen]
    running = sum(c.hilo for c in seen)
    remaining = 52 * decks - len(seen)
    return {"running": running, "true": running / (max(remaining, 1) / 52), "remaining": remaining}


@tool
def decide(hand: list[str], dealer_up: str, true_count: float, can_leave: bool) -> dict:
    """Basic strategy for the hand, or the index play when the true count changes the decision."""
    adv = advise([parse(c) for c in hand], parse(dealer_up), true_count, can_leave=can_leave)
    return {"action": adv.action, "reason": adv.reason, "deviation": adv.deviation}


def count_from(state: dict[str, Any]) -> tuple[int, float, int]:
    c = count_cards.invoke({"cards_seen": state["cards_seen"], "decks": state["rules"]["decks"]})
    return c["running"], c["true"], c["remaining"]


# ---- the decision ---------------------------------------------------------------

@dataclass
class Decision:
    action: str              # hit ("one more"), stand ("stay"), or leave
    table_talk: str
    reasoning: str
    source: str              # "llm" or "math": who wrote the table talk
    math: str                # the math's call and reason
    running_count: int
    true_count: float
    cards_remaining: int
    deviation: str | None = None   # index play, if the count changed the decision
    overrode_math: bool = False    # "llm" mode: the model's call differs from the math's
    model: str | None = None       # the model that wrote the line, as the gateway reports it
    note: str | None = None        # why the math played, or the model was not used
    hard_spot: bool = False
    decider: str = "agent"         # "agent": the decide tool made the call; "llm": the model did
    route: str | None = None       # the model name the agent asked for, e.g. hybrid-router
    guardrails: list[str] = field(default_factory=list)  # gateway checks applied to the request
    llm_ms: int | None = None      # the model's time, as the gateway reports it
    agent_pod: str | None = None   # where the agent runs
    agent_node: str | None = None
    agent_platform: str | None = None
    served_by: str | None = None   # set by the booth: who answered, the agent service or the booth itself
    latency_ms: int | None = None  # set by the booth: time for the whole decision

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class GuardrailBlocked(Exception):
    pass


class AgentPlayer:
    def __init__(self, memory: Memory, session: str, model: str | None = None,
                 base_url: str | None = None, api_key: str | None = None, timeout_s: float = 20.0,
                 use_llm: bool = True, ca_bundle: str | None = None, rng: random.Random | None = None):
        self.memory = memory
        self.session = session
        self.model = model or os.getenv("AGENT_MODEL", "Qwen/Qwen3-4B-Instruct-2507")
        self.rng = rng or random.Random()
        self.rounds: dict[int, list[dict[str, Any]]] = {}
        self.visitor_notes = StructuredTool.from_function(
            self._visitor_notes, name="visitor_notes",
            description="What Ace remembers about each visitor at the table, and Ace's recent rounds.")
        self.llm: Runnable | None = None
        if use_llm:
            self.llm = ChatOpenAI(
                model=self.model,
                base_url=base_url or os.getenv("OPENAI_BASE_URL", "https://api.example.com/v1"),
                api_key=api_key or os.getenv("OPENAI_API_KEY", "missing-key"),
                timeout=timeout_s, max_retries=0, temperature=0.7, max_tokens=60,
                include_response_headers=True,   # the gateway reports the model and guardrails in headers
                http_socket_options=(),          # keep httpx's own proxy settings
                http_client=httpx.Client(verify=ca_bundle, timeout=timeout_s) if ca_bundle else None,
            )

    # ---- one turn ---------------------------------------------------------

    def play(self, state: dict[str, Any], decider: str = "agent") -> Decision:
        hand = state["seats"][state["current"]]["hand"]
        legal = state["legal"]
        count = count_cards.invoke({"cards_seen": state["cards_seen"], "decks": state["rules"]["decks"]})
        math = decide.invoke({"hand": hand["cards"], "dealer_up": state["dealer"]["cards"][0],
                              "true_count": count["true"], "can_leave": LEAVE in legal})
        action = math["action"] if math["action"] in legal else STAND
        d = Decision(action, "", math["reason"], "math", math["reason"],
                     count["running"], count["true"], count["remaining"],
                     deviation=math["deviation"], hard_spot=bool(math["deviation"]) or action == LEAVE,
                     decider="llm" if decider == "llm" else "agent", route=self.model,
                     agent_pod=os.getenv("POD_NAME") or os.getenv("HOSTNAME"),
                     agent_node=os.getenv("NODE_NAME"), agent_platform=os.getenv("AGENT_PLATFORM"))
        notes = self.visitor_notes.invoke({"names": [s["name"] for s in state["seats"]
                                                     if not s["is_agent"] and s["hand"]]})
        self._talk(d, state, notes, legal)
        return self._keep(state, d)

    def _talk(self, d: Decision, state: dict[str, Any], notes: str, legal: list[str]) -> None:
        if self.llm is None:
            d.table_talk = self._stock_line(d)
            return
        llm_decides = d.decider == "llm"
        chain = TALK_PROMPT | self.llm.bind(extra_body=self._metadata(state, d.decider))
        try:
            reply: AIMessage = chain.invoke({"persona": PERSONA_LLM_DECIDES if llm_decides else PERSONA,
                                             "table": self._table(state, d, notes, legal)})
            meta = reply.response_metadata or {}
            headers = meta.get("headers") or {}
            d.model = (headers.get("x-litellm-model-name") or meta.get("model_name") or "").split("/")[-1] or None
            d.guardrails = [g.strip() for g in headers.get("x-litellm-applied-guardrails", "").split(",") if g.strip()]
            if headers.get("x-litellm-response-duration-ms"):
                d.llm_ms = round(float(headers["x-litellm-response-duration-ms"]))
            if meta.get("finish_reason") == "content_filter":
                raise GuardrailBlocked()
            text = str(reply.content or "")
            match = re.search(r"\{.*\}", text, re.DOTALL)
            answer = json.loads(match.group(0) if match else text)
            talk = str(answer.get("table_talk", "")).strip()
            if not talk:
                raise ValueError("no table talk")
            d.table_talk, d.source = talk[:160], "llm"
            if llm_decides:
                self._take_the_models_call(d, answer, legal)
        except GuardrailBlocked:
            d.note = "request blocked by the toolkit guardrail"
        except Exception as exc:  # the booth keeps playing on the math
            d.note = f"LLM unavailable: {type(exc).__name__}"
        if llm_decides and d.source != "llm":
            d.note = (d.note or "") + "; the math made the call"
        if not d.table_talk:
            d.table_talk = self._stock_line(d)

    def _take_the_models_call(self, d: Decision, answer: dict[str, Any], legal: list[str]) -> None:
        call = CALLS.get(str(answer.get("call", "")).strip().lower())
        if call not in legal:
            d.note = f"the model's call {answer.get('call')!r} is not legal here; the math made the call"
            return
        d.overrode_math = call != d.action
        d.reasoning = "the model's call" + (f"; the math said {SAY[d.action].lower()}: {d.math}" if d.overrode_math else "")
        d.action = call

    # ---- the table, as the model reads it --------------------------------

    def _table(self, state: dict[str, Any], d: Decision, notes: str, legal: list[str]) -> str:
        me = state["seats"][state["current"]]["hand"]
        lines = [f"Round {state['round']}. Dealer shows {' '.join(state['dealer']['cards']) or '(no card yet)'}."]
        for s in state["seats"]:
            h = s["hand"]
            hand = (f"{' '.join(h['cards'])} ({h['total']}{' soft' if h['soft'] else ''})"
                    + (", left" if h["left"] else "")) if h else "not in this round"
            rec = s["record"]
            score = "" if s["is_agent"] else f"; against you so far: {rec['beat']} beat, {rec['tie']} tied, {rec['lost']} lost"
            lines.append(f"  {s['name']}{' (you)' if s['is_agent'] else ''}: {hand}{score}")
        lines += [
            f"Count: running {d.running_count:+d}, true {d.true_count:+.1f}, {d.cards_remaining} cards left in the deck.",
            f"Your hand: {' '.join(me['cards'])} ({me['total']}{' soft' if me['soft'] else ''}).",
        ]
        if d.decider == "llm":
            lines.append("Your options: " + ", ".join(SAY[a].lower() for a in legal) + ".")
        else:
            lines.append(f"Your call: {SAY[d.action].lower()}. Reason: {d.math}.")
        lines += ["", notes]
        if d.hard_spot and d.decider != "llm":
            lines += ["", HARD_SPOT]
        return "\n".join(lines)

    def _visitor_notes(self, names: list[str]) -> str:
        """What Ace remembers about each visitor at the table, and Ace's recent rounds."""
        return "\n".join([
            "What you know about the visitors:",
            *[f"  {self.memory.summary(n, self.session)}" for n in names],
            "Your recent rounds:",
            *([f"  {x}" for x in self.memory.history(self.session)] or ["  (none yet)"]),
        ])

    def _metadata(self, state: dict[str, Any], name: str) -> dict[str, Any]:
        # JSON mode goes in the request body as is. Given to LangChain as response_format,
        # it switches to structured parsing, which raises on a reply cut off at max_tokens.
        return {"response_format": {"type": "json_object"},
                "metadata": {"session_id": f"blackjack-booth-{self.session}",
                             "trace_name": f"round-{state['round']}", "generation_name": name,
                             "tags": ["blackjack-booth", f"decision:{name}"]}}

    def _stock_line(self, d: Decision) -> str:
        if d.action == LEAVE:
            return self.rng.choice(["Not this one. I'm leaving it.", "The math says walk away. I leave."])
        if d.action == HIT:
            return self.rng.choice(["One more.", "One more, please."])
        return self.rng.choice(["I'll stay.", "Stay."])

    def _keep(self, state: dict[str, Any], d: Decision) -> Decision:
        rounds = self.rounds.setdefault(state["round"], [])
        rounds.append(d.to_dict())
        for old in [r for r in self.rounds if r < state["round"] - 2]:
            del self.rounds[old]
        return d

    # ---- after the round --------------------------------------------------

    def record_round(self, state: dict[str, Any]) -> None:
        self.memory.record_round(state, self.session, self.rounds.get(state["round"], []))
