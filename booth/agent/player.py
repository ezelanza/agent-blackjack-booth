"""Ace, the agent player, built with LangChain.

On each of Ace's turns the agent runs three tools and one model call:

1. ``count_cards``    tool   Hi-Lo running and true count from every card seen since the shuffle
2. ``decide``         tool   basic strategy, or the index play when the count changes the decision
3. ``visitor_notes``  tool   what Ace remembers about each visitor (Redis on Agent Toolkit)
4. ``play``           chain  prompt | model: Ace's move and its line, as JSON

The model makes the move. It reads the whole table, the count, the math's advice (``decide``), and
what Ace remembers, and answers ``{"call": ..., "table_talk": ...}``. When it gives no valid move
(unreachable, slow, blocked, or a move the table doesn't allow), the math's advice is played.
``Decision.decided_by`` says which one made the move; ``overrode_math`` is true when the model's move
differs from the math's advice. (Up to release v0.2.2 the math made every move and the model only talked.)

The model is served by Intel Agent Toolkit behind its gateway (LiteLLM):

- Hybrid Router: ``AGENT_MODEL=hybrid-router`` lets the gateway choose the model for each
  request. In a hard spot (the count changes the play, or the math says leave) the prompt
  asks the model to explain the call carefully; the router sends harder requests to larger
  models. LiteLLM reports the model it chose in the ``x-litellm-model-name`` header.
- Guardrails: every request is checked before the model sees it. LiteLLM lists the checks
  in ``x-litellm-applied-guardrails``; a blocked request returns ``finish_reason == "content_filter"``.
- Langfuse: each request carries ``metadata`` (session, round, decision).

If the model is unreachable, slow, or blocked, Ace plays the math's advice and says a stock line.
"""

from __future__ import annotations

import json
import os
import random
import re
import time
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
from .memory import COME_BACK_S, Memory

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
Table talk: you are a friendly, confident player at the table, and always polite: the visitors \
are guests at the booth.
- Say one short sentence (at most 12 words), mostly about your own move. Warm and good-humored, \
family-safe. Never tease or judge a visitor, and never call anyone names.
- When the table says "Mention this", your line is about that visitor's habit: say it lightly \
and kindly, in your own words, and say only what it says. Otherwise talk about your own move.
- Your line matches your call: if you take one more, don't say you stay, and the other way round.
- Never say "welcome back" or "good to see you again" unless the table says that visitor came back: \
visitors play round after round without leaving.
- No numbers in your line: never say your total, a score or the count.
- Vary your lines: different words each time, and don't always start with "I'm".
- Plain words a first-time player understands. Say "one more" and "stay", never "hit" or "stand". \
No jargon: no "hard 16", "soft", "basic strategy", "index play", "true count".
- You may hint that you count cards, in fun words ("I've been watching those tens..."). \
Counting is a skill, not cheating.
- Never claim to know an unseen card.
- Call cards by their names ("the seven of spades", "a king", "your ace"), never by codes like 7s or Td.
- Speak as Ace about your own move.
"""

PERSONA = (RULES + """- You make your own call. You are given the math's advice: basic strategy, and the index \
play when the true count changes the decision (that call is a count play). The math is right on \
average; follow it unless something you see at the table gives you a real reason not to.
- Your record shows how your own rounds went today when you went against the math and when you \
followed it. Learn from it.
- Choose only from the options you are given.
""" + TALK_RULES + """
Reply with JSON only, nothing else, the call first:
{"call": "one more" | "stay" | "leave", "table_talk": "<line about your call>"}""")

HARD_SPOT = ("This is a hard spot. Think carefully before you choose your call, "
             "and let your line show why.")

CALLS = {"one more": HIT, "hit": HIT, "stay": STAND, "stand": STAND, "leave": LEAVE, "surrender": LEAVE}

TALK_PROMPT = ChatPromptTemplate.from_messages([("system", "{persona}"), ("human", "{table}")])



def table_talk_from(text: str) -> str:
    """The line from the model's JSON reply. A reply cut off at max_tokens has no closing
    quote or brace; keep what it said so far rather than lose the line."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        return str(json.loads(match.group(0) if match else text).get("table_talk", "")).strip()
    except (json.JSONDecodeError, AttributeError):
        cut = re.search(r'"table_talk"\s*:\s*"((?:[^"\\]|\\.)*)', text)
        if not cut:
            return ""
        words = cut.group(1).replace('\\"', '"').split()[:-1]  # the last word may be cut in half
        return (" ".join(words).rstrip(",;:") + "…") if words else ""

def call_from(text: str) -> str | None:
    """The move in the model's reply (HIT, STAND, LEAVE), or None. The call comes first in the
    JSON, so it survives a reply cut off at max_tokens."""
    m = re.search(r'"call"\s*:\s*"([^"]+)"', text)
    return CALLS.get(m.group(1).strip().lower()) if m else None

# ---- tools --------------------------------------------------------------------

@tool
def count_cards(cards_seen: list[str], decks: int = 1) -> dict:
    """Hi-Lo running count, true count, and cards left, from every card seen since the shuffle."""
    seen = [parse(c) for c in cards_seen]
    running = sum(c.hilo for c in seen)
    remaining = 52 * decks - len(seen)
    return {"running": running, "true": running / (max(remaining, 1) / 52), "remaining": remaining}


def hard_spot_why(hand: dict, dealer_up: str, math: dict) -> str | None:
    """Why the agent's turn is a hard spot, or None for a routine one. On a hard spot the agent
    asks for a careful line, so the gateway's router sends it to the larger model. About 1 turn
    in 4 is a hard spot: the count changes the play, the math says leave, or a stiff hand
    (hard 12 to 16) faces a strong dealer card (7 to ace)."""
    if math["deviation"]:
        return "the count changes the play"
    if math["action"] == LEAVE:
        return "the math says leave"
    if not hand["soft"] and 12 <= hand["total"] <= 16 and dealer_up[0] in "789TJQKA":
        rank = {"T": "10", "A": "ace"}.get(dealer_up[0], dealer_up[0])
        return f"a stiff {hand['total']} against the dealer's {rank}"
    return None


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
    overrode_math: bool = False    # the model's move differs from the math's advice
    decided_by: str = "math"       # "model": the model chose the move; "math": its advice was played
    math_action: str | None = None # the math's advice (HIT, STAND, LEAVE), whoever made the move
    model: str | None = None       # the model that wrote the line, as the gateway reports it
    note: str | None = None        # why the math played, or the model was not used
    hard_spot: bool = False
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
        self.welcomed: dict[str, float] = {}  # visitor -> the break Ace already welcomed them back from
        self.welcome_pending: dict[str, tuple[str, float]] = {}
        self.visitor_notes = StructuredTool.from_function(
            self._visitor_notes, name="visitor_notes",
            description="What Ace remembers about each visitor at the table, and Ace's recent rounds.")
        self.llm: Runnable | None = None
        if use_llm:
            self.llm = ChatOpenAI(
                model=self.model,
                base_url=base_url or os.getenv("OPENAI_BASE_URL", "https://api.example.com/v1"),
                api_key=api_key or os.getenv("OPENAI_API_KEY", "missing-key"),
                timeout=timeout_s, max_retries=0, temperature=0.7, max_tokens=60,  # ~16 for the line, ~16 for the call and the JSON
                include_response_headers=True,   # the gateway reports the model and guardrails in headers
                http_socket_options=(),          # keep httpx's own proxy settings
                http_client=httpx.Client(verify=ca_bundle, timeout=timeout_s) if ca_bundle else None,
            )

    # ---- one turn ---------------------------------------------------------

    def play(self, state: dict[str, Any]) -> Decision:
        hand = state["seats"][state["current"]]["hand"]
        legal = state["legal"]
        count = count_cards.invoke({"cards_seen": state["cards_seen"], "decks": state["rules"]["decks"]})
        math = decide.invoke({"hand": hand["cards"], "dealer_up": state["dealer"]["cards"][0],
                              "true_count": count["true"], "can_leave": LEAVE in legal})
        action = math["action"] if math["action"] in legal else STAND
        d = Decision(action, "", math["reason"], "math", math["reason"],
                     count["running"], count["true"], count["remaining"],
                     deviation=math["deviation"], math_action=action,
                     hard_spot=hard_spot_why(hand, state["dealer"]["cards"][0], math) is not None,
                     route=self.model,
                     agent_pod=os.getenv("POD_NAME") or os.getenv("HOSTNAME"),
                     agent_node=os.getenv("NODE_NAME"), agent_platform=os.getenv("AGENT_PLATFORM"))
        notes = self.visitor_notes.invoke({"names": [s["name"] for s in state["seats"]
                                                     if not s["is_agent"] and s["hand"]]})
        self._talk(d, state, notes)
        return self._keep(state, d)

    def _talk(self, d: Decision, state: dict[str, Any], notes: str) -> None:
        if self.llm is None:
            d.table_talk = self._stock_line(d)
            return
        chain = TALK_PROMPT | self.llm.bind(extra_body=self._metadata(state, d))
        math_action = d.action
        try:
            reply: AIMessage = chain.invoke({"persona": PERSONA, "table": self._table(state, d, notes)})
            meta = reply.response_metadata or {}
            headers = meta.get("headers") or {}
            d.model = (headers.get("x-litellm-model-name") or meta.get("model_name") or "").split("/")[-1] or None
            d.guardrails = [g.strip() for g in headers.get("x-litellm-applied-guardrails", "").split(",") if g.strip()]
            if headers.get("x-litellm-response-duration-ms"):
                d.llm_ms = round(float(headers["x-litellm-response-duration-ms"]))
            if meta.get("finish_reason") == "content_filter":
                raise GuardrailBlocked()
            text = str(reply.content or "")
            call = call_from(text)
            if call in state["legal"]:  # the model's move, if the table allows it
                d.action, d.decided_by, d.overrode_math = call, "model", call != math_action
                if d.overrode_math:
                    d.deviation = None  # the math's count play is not what was played
            else:
                d.note = "the model gave no valid move: the math's advice was played"
            talk = table_talk_from(text)
            if talk and d.decided_by == "model":  # a line about another move than the one played is dropped
                d.table_talk, d.source = talk[:160], "llm"
            elif not talk and d.decided_by == "model":
                d.note = "the model chose the move but gave no line"
        except GuardrailBlocked:
            d.note = "request blocked by the toolkit guardrail"
        except Exception as exc:  # the booth keeps playing on the math
            d.note = f"LLM unavailable: {type(exc).__name__}"
        if not d.table_talk:
            d.table_talk = self._stock_line(d)

    # ---- the table, as the model reads it --------------------------------

    def _table(self, state: dict[str, Any], d: Decision, notes: str) -> str:
        me = state["seats"][state["current"]]["hand"]
        say = lambda cards: ", ".join(parse(c).words for c in cards)  # "7 of spades", never "7s"
        lines = [f"Round {state['round']}. Dealer shows {say(state['dealer']['cards']) or '(no card yet)'}."]
        for s in state["seats"]:
            h = s["hand"]
            hand = (f"{say(h['cards'])} ({h['total']}{' soft' if h['soft'] else ''})"
                    + ("" if s["is_agent"] else self._did(h))) if h else "not in this round"
            rec = s["record"]
            score = "" if s["is_agent"] else f"; against you so far: {rec['beat']} beat, {rec['tie']} tied, {rec['lost']} lost"
            lines.append(f"  {s['name']}{' (you)' if s['is_agent'] else ''}: {hand}{score}")
        lines += [
            f"Count: running {d.running_count:+d}, true {d.true_count:+.1f}, {d.cards_remaining} cards left in the deck.",
            f"Your hand: {say(me['cards'])} ({me['total']}{' soft' if me['soft'] else ''}).",
        ]
        lines.append(self._position(state))
        options = [SAY[a].lower() for a in state["legal"] if a in SAY]
        lines.append(f"The math's advice: {SAY[d.action].lower()}. Reason: {d.math}.")
        lines.append(f"Your record: {self.memory.record_line(self.session)}")
        lines.append(f"Your options: {', '.join(options)}.")
        points = self._talking_points(state)  # only now and then, so Ace mostly talks about its own move
        if points and self.rng.random() < 0.5:
            point = self.rng.choice(points)
            if point in self.welcome_pending:   # welcomed back once per return, not on every call
                who, since = self.welcome_pending[point]
                self.welcomed[who] = since
            lines += ["", notes, "", "Mention this, in a few kind words: " + point]
        else:
            lines += ["", notes, "", "Talk about your own move."]
        if d.hard_spot:
            lines += ["", HARD_SPOT]
        return "\n".join(lines)

    @staticmethod
    def _position(state: dict[str, Any]) -> str:
        """Where Ace plays this round, so the model doesn't take a hand still being played as final."""
        me = state["agent_seat"]
        names = lambda xs: " and ".join(xs) if len(xs) <= 2 else ", ".join(xs[:-1]) + " and " + xs[-1]
        before = [s["name"] for s in state["seats"][:me] if s["hand"]]
        after = [s["name"] for s in state["seats"][me + 1:] if s["hand"]]
        if not after:
            return "You play last: every player before you is done."
        if not before:
            return "You play first: the players after you haven't played yet, so their hands aren't final."
        return (f"You play in the middle: {names(before)} played before you; {names(after)} play{'s' if len(after) == 1 else ''} after you, "
                f"so {'their hands aren' if len(after) > 1 else 'that hand isn'}'t final.")

    def _talking_points(self, state: dict[str, Any]) -> list[str]:
        """Trends Ace may mention, worked out here from what Ace remembers across rounds today, so a
        small model doesn't have to: a visitor who came back after a break, keeps beating Ace, keeps getting
        blackjacks, or keeps making the same kind of call. Nothing about a single round. A visitor playing
        round after round did not come back: that's only after ``COME_BACK_S`` away, and said once."""
        points, self.welcome_pending = [], {}
        for s in state["seats"]:
            if s["is_agent"] or not s["hand"]:
                continue
            n, p = s["name"], self.memory.profile(s["name"], self.session)
            if p["beat"] >= 2:
                points.append(f"{n} keeps beating you today (tip your hat, and say you're coming for them)")
            if p["blackjacks"] >= 2:
                points.append(f"{n} keeps getting blackjacks today (say they must be lucky)")
            same = [e.split(" ")[0] for e in p["examples"]]
            if len(same) >= 2 and same[-1] == same[-2]:
                kind = "staying early" if same[-1] == "stayed" else "taking one more" if same[-1] == "took" else "walking away"
                points.append(f"{n} keeps {kind} (mention the habit, kindly)")
            back = p.get("last_seen") and time.time() - p["last_seen"] > COME_BACK_S
            if p["rounds"] and back and self.welcomed.get(n.lower()) != p["last_seen"] and not points:
                text = f"{n} came back after a break (welcome them back)"
                points.append(text)
                self.welcome_pending[text] = (n.lower(), p["last_seen"])
        return points

    @staticmethod
    def _did(h: dict[str, Any]) -> str:
        """What a visitor did with their hand this round, in words: "took one more, then stayed on 15"."""
        if h["left"]:
            return ", left the hand"
        more = sum(1 for a in h.get("actions", []) if a == HIT)
        took = f"took {more} more" if more else ""
        if h["total"] > 21:
            return f", {took + ' and ' if took else ''}busted"
        if STAND in h.get("actions", []) or h.get("done"):
            return f", {took + ', then ' if took else ''}stayed on {h['total']}"
        return f", {took}, still playing" if took else ", still playing"

    def _visitor_notes(self, names: list[str]) -> str:
        """What Ace remembers about each visitor at the table, and Ace's recent rounds."""
        return "\n".join([
            "What you know about the visitors:",
            *[f"  {self.memory.summary(n, self.session)}" for n in names],
            "Your recent rounds:",
            *([f"  {x}" for x in self.memory.history(self.session)] or ["  (none yet)"]),
        ])

    def _metadata(self, state: dict[str, Any], d: Decision) -> dict[str, Any]:
        """How the call shows in Langfuse: one session per booth start (named with the day), one trace
        per round ("Round 12"), and each of Ace's moves in that round inside it."""
        # No JSON mode (response_format): on Intel® Inference Microservices 0.1.0 on CPU, a JSON-mode
        # request crashes the model's engine (vLLM structured outputs need pinned memory). The prompt
        # asks for JSON, and call_from / table_talk_from read it from the plain reply, cut off or not.
        day = time.strftime("%Y-%m-%d")
        warm_up = self.session.startswith("warm-up")
        return {"metadata": {"session_id": f"booth {day} {self.session}",
                             "trace_id": f"booth-{day}-{self.session}-round-{state['round']}",
                             "trace_name": f"Round {state['round']}",
                             "generation_name": "Ace's move (hard spot)" if d.hard_spot else "Ace's move",
                             "tags": ["blackjack-booth", "warm-up" if warm_up else "booth",
                                      "hard spot" if d.hard_spot else "routine"]}}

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
