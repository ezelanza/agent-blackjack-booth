"""The agent: counting, the LLM layer through Agent Toolkit, memory, and the service."""

import json
import random

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.runnables import Runnable

from booth.agent import service
from booth.agent.memory import EMPTY, Memory
from booth.agent.player import HARD_SPOT, AgentPlayer, count_from
from booth.agent.remote import RemoteAgent
from booth.cards import parse_many
from booth.rules import Rules
from booth.table import Observation, Table


class Gateway(Runnable):
    """Stands in for ChatOpenAI behind LiteLLM: records each request and answers like the gateway."""

    def __init__(self, reply, model="small-model", finish_reason="stop"):
        self.calls, self.reply, self.model, self.finish_reason = [], reply, model, finish_reason

    def invoke(self, input, config=None, **kwargs):
        messages = input.to_messages()
        self.calls.append({"messages": [{"role": m.type, "content": m.content} for m in messages], **kwargs})
        return AIMessage(self.reply, response_metadata={
            "finish_reason": self.finish_reason, "model_name": "hybrid-router",
            "headers": {"x-litellm-model-name": f"openai/{self.model}",
                        "x-litellm-applied-guardrails": "content_safety",
                        "x-litellm-response-duration-ms": "1234.5"}})


def agent_turn_state(ace=("Ts", "6d"), up="Th", seen_extra=(), leave=False):
    t = Table(["Ana"], "Ace", agent_seat=1, rules=Rules(leave=leave))
    t.observe(Observation({0: parse_many(["9s", "9d"]), 1: parse_many(list(ace))}, parse_many([up]), marker=0))
    t.count.seen += parse_many(list(seen_extra))
    t.count.running += sum(c.hilo for c in parse_many(list(seen_extra)))
    t.observe(Observation({0: parse_many(["9s", "9d"]), 1: parse_many(list(ace))}, parse_many([up]), marker=1))
    assert t.need_agent
    return t


def player(gw=None, memory=None):
    a = AgentPlayer(memory or Memory("day"), "s1", use_llm=False, rng=random.Random(1))
    a.llm = gw
    return a


def test_count_comes_from_cards_seen():
    t = agent_turn_state(seen_extra=["2c", "3c", "4c", "5c"])
    running, tc, remaining = count_from(t.public_state())
    assert running == 3  # 9s 9d: 0; Ts -1, 6d +1; dealer Th -1; 2c 3c 4c 5c +4
    assert remaining == 52 - len(t.count.seen)


def test_index_play_is_a_hard_spot_routed_to_the_reasoning_tier():
    # 12 against a 3 with a positive count: the count says stay, basic strategy says one more.
    t = agent_turn_state(ace=("Ts", "2d"), up="3h", seen_extra=["2c", "3c", "4c", "5c", "6c", "2h"])
    gw = Gateway(json.dumps({"table_talk": "The deck is rich in tens."}),
                 model="large-model")
    d = player(gw).play(t.public_state())
    assert d.deviation and d.hard_spot and d.action == "stand" and d.model == "large-model"
    assert d.guardrails == ["content_safety"] and d.llm_ms == 1234
    assert HARD_SPOT in gw.calls[0]["messages"][-1]["content"]
    meta = gw.calls[0]["extra_body"]["metadata"]
    # how it shows in Langfuse: a session per booth start, one trace per round, Ace's moves inside it
    assert meta["session_id"].startswith("booth ") and meta["session_id"].endswith(" s1")
    assert meta["trace_name"] == "Round 1" and meta["trace_id"].endswith("-s1-round-1")
    assert meta["generation_name"] == "Ace's move (hard spot)" and "hard spot" in meta["tags"]


def test_routine_play_is_not_a_hard_spot():
    t = agent_turn_state(ace=("Ts", "8d"), up="6h")
    gw = Gateway(json.dumps({"table_talk": "Good."}))
    d = player(gw).play(t.public_state())
    assert not d.hard_spot and HARD_SPOT not in gw.calls[0]["messages"][-1]["content"]


def test_stiff_hand_against_a_strong_dealer_card_is_a_hard_spot():
    t = agent_turn_state(ace=("Ts", "3d"), up="8h")
    gw = Gateway(json.dumps({"table_talk": "Thirteen against an eight. One more."}))
    d = player(gw).play(t.public_state())
    assert not d.deviation and d.action == "hit" and d.hard_spot
    assert HARD_SPOT in gw.calls[0]["messages"][-1]["content"]


def test_stiff_hand_against_a_weak_dealer_card_is_routine():
    t = agent_turn_state(ace=("Ts", "3d"), up="5h")
    d = player().play(t.public_state())
    assert not d.hard_spot


def test_without_leave_16_against_a_10_takes_one_more():
    t = agent_turn_state()
    assert t.public_state()["legal"] == ["hit", "stand"]
    assert player().play(t.public_state()).action == "hit"


def test_the_math_says_leave_on_16_against_a_10():
    t = agent_turn_state(leave=True)
    d = player().play(t.public_state())
    assert d.action == "leave" and d.hard_spot and d.table_talk


def test_the_model_makes_the_move_with_the_math_as_advice():
    t = agent_turn_state(leave=True)
    gw = Gateway(json.dumps({"call": "one more", "table_talk": "Sixteen against a ten? Give me one."}))
    d = player(gw).play(t.public_state())
    assert d.action == "hit" and d.decided_by == "model"          # the model's move is played
    assert d.math_action == "leave" and d.overrode_math and d.deviation is None
    assert d.source == "llm" and d.table_talk == "Sixteen against a ten? Give me one."
    system, user = (m["content"] for m in gw.calls[0]["messages"])
    assert '"call"' in system and "a leave -0.5" in system
    assert "Your hand: 10 of spades, 6 of diamonds (16)" in user
    assert "The math's advice: leave." in user and "Your options: one more, stay, leave." in user
    assert " Ts " not in user and "6d" not in user  # cards by their names, never codes
    assert "against you so far: 0 beat" in user
    assert "(18), stayed on 18" in user        # what each visitor did, so Ace can tease them


def test_the_model_following_the_math_is_not_an_override():
    t = agent_turn_state(leave=True)
    d = player(Gateway(json.dumps({"call": "leave", "table_talk": "Not this one."}))).play(t.public_state())
    assert d.action == "leave" and d.decided_by == "model" and not d.overrode_math


def test_no_valid_move_guardrail_block_and_no_answer_play_the_math():
    t = agent_turn_state(leave=True)
    blocked = player(Gateway("blocked", finish_reason="content_filter")).play(t.public_state())
    assert blocked.source == "math" and blocked.decided_by == "math" and blocked.note == "request blocked by the toolkit guardrail"
    bad = player(Gateway(json.dumps({"call": "double", "table_talk": "Double down!"}))).play(t.public_state())
    assert bad.action == "leave" and bad.decided_by == "math" and "no valid move" in bad.note
    assert bad.source == "math" and bad.table_talk != "Double down!"   # a line about another move is dropped
    cut = player(Gateway('{"call": "stay", "table_talk": "Sixteen, I stay because the cou')).play(t.public_state())
    assert cut.action == "stand" and cut.decided_by == "model"     # the call survives a cut-off reply


def play_round_with_a_miss():
    t = Table(["Ana"], "Ace", agent_seat=1)
    a = player()
    obs = Observation({0: parse_many(["Ts", "2d"]), 1: parse_many(["Ks", "9d"])}, parse_many(["2h"]), marker=0)
    t.observe(obs)
    obs.marker = 1                     # Ana stayed on 12 against a 2: basic strategy says one more
    t.observe(obs)
    a.play(t.public_state())
    t.set_agent_action("stand")
    obs.marker = "dealer"
    obs.dealer = parse_many(["2h", "Tc", "9c"])
    t.observe(obs)
    assert t.phase == "results"
    return t, a


def test_memory_records_basic_strategy_misses_and_the_agents_rounds():
    t, a = play_round_with_a_miss()
    a.record_round(t.public_state())
    summary = a.memory.summary("Ana", "s1")
    assert "stayed on hard 12 against 2 (basic strategy: one more)" in summary
    assert "tied 1" in summary  # the dealer made 21: Ana's 12 and Ace's 19 both lose
    assert a.memory.history("s1")[0].startswith("round 1: true count")


def test_record_against_the_math_is_kept_and_given_to_the_model():
    t, a = play_round_with_a_miss()          # Ace followed the math and lost
    a.record_round(t.public_state())
    assert a.memory.record("s1")["followed"] == {"won": 0, "tied": 0, "lost": 1}
    a.rounds[1][0]["overrode_math"] = True   # the same round, as if the model had gone against the math
    a.record_round(t.public_state())
    assert a.memory.record("s1")["against"]["lost"] == 1
    line = a.memory.record_line("s1")
    assert "went against the math today: 1 round, won 0 (0%), tied 0, lost 1 (100%)" in line
    assert "followed it: 1 round" in line
    gw = Gateway(json.dumps({"call": "stay", "table_talk": "Staying."}))
    a.llm = gw
    a.play(agent_turn_state().public_state())
    prompt = gw.calls[-1]["messages"][-1]["content"]
    assert "Your record: When you went against the math today: 1 round" in prompt


def test_default_seat_names_are_remembered_for_one_session_only():
    m = Memory("day")
    m._save(m._key("visitor", "Seat 1", "s1"), dict(EMPTY, rounds=3))
    assert m.profile("Seat 1", "s1")["rounds"] == 3
    assert m.profile("Seat 1", "s2")["rounds"] == 0
    m._save(m._key("visitor", "Ana", "s1"), dict(EMPTY, rounds=2))
    assert m.profile("ana", "s2")["rounds"] == 2


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AGENT_USE_LLM", "false")
    monkeypatch.setenv("AGENT_TOKEN", "t0ken")
    monkeypatch.delenv("REDIS_URL", raising=False)
    service._agents.clear()
    return TestClient(service.app)


def test_service_plays(client):
    auth = {"Authorization": "Bearer t0ken"}
    s = agent_turn_state().public_state()
    r = client.post("/sessions/s1/play", headers=auth, json={"state": s, "scope": "2026-11-03"})
    assert r.json()["action"] in s["legal"]
    assert client.post("/sessions/s1/play", json={"state": s}).status_code == 401


def test_booth_plays_the_math_when_the_service_is_down():
    d = RemoteAgent("http://127.0.0.1:9", "s1", timeout_s=0.5).play(agent_turn_state().public_state())
    assert d.source == "math" and "agent service unavailable" in d.note


def test_booth_marks_who_made_the_call():
    down = RemoteAgent("http://127.0.0.1:9", "s1", timeout_s=0.5)
    d = down.play(agent_turn_state().public_state())
    assert d.served_by == "booth (local math)" and d.latency_ms is not None
    h = down.health()
    assert h["ok"] is False and h["host"] == "127.0.0.1:9" and h["error"]


def test_table_talk_from_full_and_cut_off_replies():
    from booth.agent.player import table_talk_from
    assert table_talk_from('{"table_talk": "Stay. The count says so."}') == "Stay. The count says so."
    assert table_talk_from('{"table_talk": "Sixteen against a ten, I stay because the cou') == \
        "Sixteen against a ten, I stay because the…"
    assert table_talk_from("no json at all") == ""


def test_call_from_replies():
    from booth.agent.player import call_from
    assert call_from('{"call": "One more", "table_talk": "x"}') == "hit"
    assert call_from('{"call": "stay"}') == "stand" and call_from('{"call": "leave"') == "leave"
    assert call_from('{"table_talk": "no call"}') is None and call_from('{"call": "double"}') is None


def test_talking_points_are_trends_only():
    t = Table(["Ana"], "Ace", agent_seat=1)
    obs = Observation({0: parse_many(["Ts", "2d"]), 1: parse_many(["Ts", "8d"])}, parse_many(["7h"]), marker=0)
    t.observe(obs)
    obs.marker = 1                                     # Ana stayed on 12: one round says nothing
    t.observe(obs)
    a = player()
    assert a._talking_points(t.public_state()) == []
    key = a.memory._key("visitor", "Ana", "s1")
    import time
    a.memory._save(key, dict(EMPTY, rounds=1, examples=[], last_seen=time.time()))
    assert a._talking_points(t.public_state()) == []   # played the last round: still here, not back
    a.memory._save(key, dict(EMPTY, rounds=1, examples=[], last_seen=time.time() - 3600))
    assert a._talking_points(t.public_state()) == ["Ana came back after a break (welcome them back)"]
    a.memory._save(key, dict(EMPTY, rounds=3, beat=2, examples=["stayed on hard 12 against 7 (basic strategy: one more)",
                                                                 "stayed on hard 13 against 9 (basic strategy: one more)"]))
    assert a._talking_points(t.public_state()) == [
        "Ana keeps beating you today (tip your hat, and say you're coming for them)",
        "Ana keeps staying early (mention the habit, kindly)"]


@pytest.mark.parametrize("seat,line", [
    (0, "You play first: the players after you haven't played yet, so their hands aren't final."),
    (1, "You play in the middle: Ana played before you; Bo plays after you, so that hand isn't final."),
    (2, "You play last: every player before you is done."),
])
def test_the_model_is_told_where_ace_plays(seat, line):
    t = Table(["Ana", "Bo"], "Ace", agent_seat=seat)
    hands = [["9s", "7d"], ["Tc", "5h"]]
    hands.insert(seat, ["Ts", "6d"])
    obs = Observation({i: parse_many(h) for i, h in enumerate(hands)}, parse_many(["Th"]), marker=None)
    t.observe(obs)
    obs.marker = seat
    t.observe(obs)
    gw = Gateway(json.dumps({"call": "stay", "table_talk": "Staying."}))
    player(gw).play(t.public_state())
    assert line in gw.calls[-1]["messages"][-1]["content"]



def test_ace_welcomes_back_only_after_a_break_and_once(monkeypatch):
    from booth.agent import memory as M
    from booth.agent import player as P
    t = agent_turn_state()
    a = player(Gateway(json.dumps({"call": "stay", "table_talk": "Staying."})))
    key = a.memory._key("visitor", "Ana", "s1")
    a.memory._save(key, dict(EMPTY, rounds=3, examples=[], last_seen=1000.0))
    monkeypatch.setattr(a, "rng", random.Random(0))
    monkeypatch.setattr(P.time, "time", lambda: 1000.0 + 60)          # played a minute ago: still at the table
    assert not any("came back" in x for x in a._talking_points(t.public_state()))
    monkeypatch.setattr(P.time, "time", lambda: 1000.0 + M.COME_BACK_S + 1)   # after a break
    asked = []
    for _ in range(20):                                                # said once for this return, not on every call
        a.llm.calls.clear()
        a.play(t.public_state())
        asked.append("came back after a break" in a.llm.calls[-1]["messages"][-1]["content"])
    assert asked.count(True) == 1
