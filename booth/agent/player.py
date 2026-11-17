"""The agent player: counts the deck and plays its hand.

Each decision has two layers:

- **Math** (``strategy.py``): the Hi-Lo count from every card seen since the
  shuffle, basic strategy, and the index plays where the count changes the
  decision.
- **LLM player**: receives the table, the count, the call the math made, and
  what it knows about each visitor, and says Ace's line of table talk. The
  math always makes the call; the model only speaks.

The model is served by Intel Agent Toolkit behind its GenAI Gateway (LiteLLM):

- Hybrid Router: ``AGENT_MODEL=hybrid-router`` lets the
  gateway choose the model per request. In a hard spot (the count changes the
  play, or the math says leave) the prompt asks the model to explain the
  call carefully, which the router classifies as its REASONING tier;
  routine plays go to smaller models.
- Guardrails: a blocked request returns ``finish_reason == "content_filter"``.
- Langfuse: each request carries ``metadata`` (session, round, decision).

If the model is unreachable, slow, or blocked, Ace says a stock line. The
call is the same either way.
"""

from __future__ import annotations

import json
import os
import random
import re
from dataclasses import asdict, dataclass
from typing import Any

from openai import DefaultHttpxClient, OpenAI

from ..cards import parse
from ..rules import LEAVE, SAY
from ..strategy import advise
from .memory import Memory

PERSONA = """You are "Ace", an expert blackjack player at a trade-show booth. You sit at the \
table next to 1-3 visitors and play against the house dealer, like they do. There are no \
bets. On your turn you say "one more" (take a card), "stay" (keep your hand), or "leave" \
(give up your hand; only on your first two cards). A win scores 1, a blackjack 1.5, a push 0, \
a leave -0.5, and a loss or bust -1. A count play earns +0.5 more: a call that differs from basic \
strategy because of the true count and matches the index play. Each round, a visitor beats you \
if they score more than you.

How you play:
- You count cards with Hi-Lo. The deck is a single 52-card deck and every card is dealt \
face-up, so you know exactly which cards are gone. You never know the order of the deck.
- The math makes your call: the count, basic strategy, and the index play if the count \
changes the decision (that call is a count play). You are told the call; you do not change it.

Table talk:
- Say one short line (at most 20 words). Be friendly and family-safe. You may explain \
your count out loud; counting cards is a skill, not cheating. Tease visitors gently \
about their play, never insult.
- Never claim to know an unseen card.

- Speak as Ace about your own hand and your own call. Address a visitor by name only to \
tease them about their play.

Reply with JSON only, nothing else:
{"table_talk": "<line>"}"""

HARD_SPOT = ("This is a hard spot. Think carefully about why this call is right, "
             "and let your line show it.")


@dataclass
class Decision:
    action: str              # hit ("one more"), stand ("stay"), or leave
    table_talk: str
    reasoning: str
    source: str              # "llm" or "math"
    math: str                # the math's suggestion and reason
    running_count: int
    true_count: float
    cards_remaining: int
    deviation: str | None = None   # index play, if the count changed the decision
    overrode_math: bool = False    # always False: the math makes every call (kept for older booths)
    model: str | None = None
    note: str | None = None        # why the math played, if it did
    hard_spot: bool = False
    served_by: str | None = None   # set by the booth: who answered, the agent service or the booth itself
    latency_ms: int | None = None  # set by the booth: time for the whole decision

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def count_from(state: dict[str, Any]) -> tuple[int, float, int]:
    seen = [parse(c) for c in state["cards_seen"]]
    running = sum(c.hilo for c in seen)
    remaining = 52 * state["rules"]["decks"] - len(seen)
    return running, running / (max(remaining, 1) / 52), remaining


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
        self.client = None
        if use_llm:
            self.client = OpenAI(
                base_url=base_url or os.getenv("OPENAI_BASE_URL", "https://api.example.com/v1"),
                api_key=api_key or os.getenv("OPENAI_API_KEY", "missing-key"),
                timeout=timeout_s, max_retries=0,
                http_client=DefaultHttpxClient(verify=ca_bundle) if ca_bundle else None,
            )

    # ---- decisions ------------------------------------------------------

    def play(self, state: dict[str, Any]) -> Decision:
        running, tc, remaining = count_from(state)
        hand = state["seats"][state["current"]]["hand"]
        cards = [parse(c) for c in hand["cards"]]
        up = parse(state["dealer"]["cards"][0])
        legal = state["legal"]
        adv = advise(cards, up, tc, can_leave=LEAVE in legal)
        action = adv.action if adv.action in legal else "stand"
        d = Decision(action, "", adv.reason, "math", adv.reason, running, tc, remaining,
                     deviation=adv.deviation, hard_spot=bool(adv.deviation) or action == LEAVE)
        self._consult(d, state)
        return self._keep(state, d)

    def _consult(self, d: Decision, state: dict[str, Any]) -> None:
        if self.client is None:
            d.table_talk = self._stock_line(d)
            return
        try:
            prompt = self._prompt(state, d)
            reply = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": PERSONA},
                          {"role": "user", "content": prompt}],
                temperature=0.7, max_tokens=60, response_format={"type": "json_object"},
                extra_body=self._metadata(state, "play"),
            )
            if getattr(reply.choices[0], "finish_reason", None) == "content_filter":
                raise GuardrailBlocked()
            text = reply.choices[0].message.content or ""
            match = re.search(r"\{.*\}", text, re.DOTALL)
            choice = json.loads(match.group(0) if match else text)
            talk = str(choice.get("table_talk", "")).strip()
            if not talk:
                raise ValueError("no table talk")
            d.table_talk = talk[:160]
            d.source, d.model = "llm", getattr(reply, "model", None)
        except GuardrailBlocked:
            d.note = "request blocked by the toolkit guardrail"
        except Exception as exc:  # the booth keeps playing on the math
            d.note = f"LLM unavailable: {type(exc).__name__}"
        if not d.table_talk:
            d.table_talk = self._stock_line(d)

    def _prompt(self, state: dict[str, Any], d: Decision) -> str:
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
            f"Your call: {SAY[d.action].lower()}. Reason: {d.math}.",
            "",
            "What you know about the visitors:",
            *[f"  {self.memory.summary(s['name'], self.session)}" for s in state["seats"] if not s["is_agent"] and s["hand"]],
            "Your recent rounds:",
            *([f"  {x}" for x in self.memory.history(self.session)] or ["  (none yet)"]),
        ]
        if d.hard_spot:
            lines += ["", HARD_SPOT]
        return "\n".join(lines)

    def _metadata(self, state: dict[str, Any], name: str) -> dict[str, Any]:
        return {"metadata": {"session_id": f"blackjack-booth-{self.session}",
                             "trace_name": f"round-{state['round']}", "generation_name": name,
                             "tags": ["blackjack-booth", f"decision:{name}"]}}

    def _stock_line(self, d: Decision) -> str:
        if d.action == LEAVE:
            return self.rng.choice(["Not this one. I'm leaving it.", "The math says walk away. I leave."])
        if d.action == "hit":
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
