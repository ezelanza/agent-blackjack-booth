"""The table infers every play from camera observations."""

import pytest

from booth.cards import parse, parse_many
from booth.rules import Rules
from booth.sim import VirtualTable, Visitor
from booth.strategy import advise
from booth.table import DEALER, Observation, Table


def C(cards):
    return parse_many(cards)


def table(leave=False):
    # seats: 0 Ana, 1 Bo, 2 Ace (agent). The booth plays without leave; the leave tests turn it on.
    return Table(["Ana", "Bo"], "Ace", agent_seat=2, rules=Rules(leave=leave))


def deal(t, ana, bo, ace, up):
    obs = Observation({0: C(ana), 1: C(bo), 2: C(ace)}, C([up]), marker=0)
    t.observe(obs)
    return obs


def test_full_round_inferred_from_the_camera():
    t = table()
    assert t.phase == "dealing"
    obs = deal(t, ["Ts", "6d"], ["5c", "6h"], ["9s", "7d"], "Th")
    assert t.phase == "playing" and t.current.index == 0
    # Ana says one more: a third card appears in her seat.
    obs.seats[0] = C(["Ts", "6d", "4c"])
    t.observe(obs)
    assert t.seats[0].hand.actions == ["hit"]
    # Marker moves to Bo: Ana stayed on 20. Bo takes one more.
    obs.marker = 1
    obs.seats[1] = C(["5c", "6h", "9h"])
    t.observe(obs)
    assert t.seats[0].hand.actions == ["hit", "stand"]
    # Marker moves to the agent: Bo stayed on 20. The agent must decide before the dealer acts.
    obs.marker = 2
    t.observe(obs)
    assert t.current is t.agent and t.need_agent
    t.set_agent_action("stand")
    assert t.phase == "dealer" and "draw" in t.instruction
    obs.dealer = C(["Th", "8c"])
    t.observe(obs)
    assert t.phase == "results"
    res = {r["name"]: (r["hand"]["outcome"], r.get("versus_agent")) for r in t.last_round["results"]}
    assert res == {"Ana": ("win", "beat"), "Bo": ("win", "beat"), "Ace": ("lose", None)}
    assert t.seats[0].record == {"beat": 1, "tie": 0, "lost": 0}
    # the score adds up each hand's points (a count play adds 0.5: at least the win's 1, and below 0 for the loss)
    assert t.seats[0].score >= 1 and t.agent.score < 0   # a lost hand with a count play scores -0.5
    assert "Clear the cards and the marker" in t.instruction
    # Clearing the cards ends the round; the next card starts the next one.
    t.observe(Observation())
    assert t.phase == "dealing" and t.round_no == 2


def test_a_visitor_leaves_by_handing_back_the_cards():
    t = table(leave=True)
    obs = deal(t, ["Ts", "6d"], ["Tc", "9h"], ["9s", "8d"], "Ah")
    del obs.seats[0]  # Ana's cards are taken away on her turn
    t.observe(obs)
    assert t.seats[0].hand.left and t.current.index == 1
    assert not t.alerts


def test_the_agent_leaves_and_the_dealer_takes_its_cards():
    t = table(leave=True)
    obs = deal(t, ["Ts", "9d"], ["Tc", "8h"], ["Js", "6c"], "Th")
    obs.marker = 2
    t.observe(obs)
    assert t.need_agent and "leave" in t.legal(t.agent)
    t.set_agent_action("leave")
    assert t.agent.hand.left
    assert "Take Ace's cards off the table" in t.instruction
    del obs.seats[2]
    t.observe(obs)
    assert "Take Ace's cards" not in t.instruction
    obs.dealer = C(["Th", "7c"])
    t.observe(obs)
    res = {r["name"]: (r["hand"]["outcome"], r.get("versus_agent")) for r in t.last_round["results"]}
    # Ana 19 beats 17. Bo 18 beats 17. Both beat an agent that left (-0.5).
    assert res == {"Ana": ("win", "beat"), "Bo": ("win", "beat"), "Ace": ("left", None)}



def play_17_15_12(dealer):
    """Ana stays on 17, Bo on 15, Ace on 12 against a dealer 6, then the dealer draws to ``dealer``."""
    t = table()
    obs = deal(t, ["Ts", "7d"], ["Tc", "5h"], ["Td", "2d"], "6h")
    obs.marker = 1        # Ana stayed on 17
    t.observe(obs)
    obs.marker = 2        # Bo stayed on 15
    t.observe(obs)
    t.set_agent_action("stand")
    obs.dealer = C(dealer)
    t.observe(obs)
    assert t.phase == "results"
    return {r["name"]: (r["hand"]["outcome"], r.get("versus_agent")) for r in t.last_round["results"]}


def test_dealer_busts_the_higher_total_breaks_the_tie():
    res = play_17_15_12(["6h", "Jh", "9c"])   # dealer 25: everyone still standing wins
    assert res == {"Ana": ("win", "beat"), "Bo": ("win", "beat"), "Ace": ("win", None)}


def test_everyone_loses_no_tiebreak():
    res = play_17_15_12(["6h", "Jh", "2c"])   # dealer 18: 17, 15 and 12 all lose
    assert res == {"Ana": ("lose", "tie"), "Bo": ("lose", "tie"), "Ace": ("lose", None)}


def test_leaving_beats_losing():
    t = table(leave=True)
    obs = deal(t, ["Ts", "6d"], ["Tc", "5h"], ["Js", "6c"], "Th")
    obs.seats[0] = C(["Ts", "6d", "8c"])  # Ana busts
    t.observe(obs)
    obs.marker = 2  # Bo stayed on 15
    t.observe(obs)
    t.set_agent_action("leave")
    obs.dealer = C(["Th", "9c"])
    t.observe(obs)
    res = {r["name"]: r["versus_agent"] for r in t.last_round["results"] if not r["is_agent"]}
    assert res == {"Ana": "lost", "Bo": "lost"}  # bust and lose score -1; the agent's leave scores -0.5


def test_leaving_after_one_more_is_not_allowed():
    t = table(leave=True)
    obs = deal(t, ["2s", "3d"], ["Tc", "9h"], ["9s", "8d"], "Th")
    obs.seats[0] = C(["2s", "3d", "4c"])
    t.observe(obs)
    del obs.seats[0]
    t.observe(obs)
    assert not t.seats[0].hand.done
    assert any("first two cards" in a for a in t.alerts)
    assert "leave" not in t.legal(t.seats[0])


def test_a_seat_with_no_cards_sits_out():
    t = Table(["Ana", "Bo"], "Ace", agent_seat=2)
    obs = Observation({0: C(["Ts", "6d"]), 2: C(["9s", "7d"])}, C(["Th"]))
    t.observe(obs)
    assert t.phase == "playing" and t.seats[1].hand is None


def test_card_seen_twice_is_flagged_as_a_misread():
    t = table()
    obs = deal(t, ["Ts", "6d"], ["5c", "6h"], ["9s", "7d"], "Th")
    obs.seats[0] = C(["Ts", "6d", "5c"])  # 5c is already in Bo's hand
    t.observe(obs)
    assert any("two places" in a for a in t.alerts)
    # A card from an earlier round of the same deck is caught too.
    t2 = table()
    obs2 = deal(t2, ["Ts", "6d"], ["5c", "6h"], ["9s", "7d"], "Th")
    t2.count.seen.append(parse("Qh"))
    obs2.seats[0] = C(["Ts", "6d", "Qh"])
    t2.observe(obs2)
    assert any("already seen" in a for a in t2.alerts)


def agent_turn(t):
    if t.need_agent:
        h = t.agent.hand
        t.set_agent_action(advise(h.cards, t.dealer[0], t.count.true_count, "leave" in t.legal(t.agent)).action)


@pytest.mark.parametrize("leave", [False, True])
def test_simulated_rounds_match_the_physical_table(leave):
    """Hundreds of rounds: what the table inferred equals what the simulator put on the felt."""
    checked = left = 0
    for seed in range(8):
        t = Table(["Ana", "Bo", "Cy"], rules=Rules(leave=leave))
        sim = VirtualTable(t, [Visitor("Ana", 0.1), Visitor("Bo", 0.35), Visitor("Cy", 0.2)], seed=seed, pause_steps=1)
        seen_round = None
        for _ in range(1500):
            sim.step()
            t.observe(sim.observe())
            agent_turn(t)
            assert not t.alerts, t.alerts
            if t.phase == "results" and seen_round != t.round_no:
                seen_round = t.round_no
                checked += 1
                for s in t.seats:
                    if s.hand.left:  # the cards are taken away (the agent's right after its call)
                        left += 1
                        assert sim.hands[s.index] in ([], s.hand.cards)
                    else:
                        assert sim.hands[s.index] == s.hand.cards
                assert sim.dealer == t.dealer
    assert checked > 150 and (left > 10 if leave else left == 0)


def test_a_count_play_earns_the_bonus_even_when_the_hand_loses():
    t = table()
    obs = deal(t, ["Ts", "9d"], ["Tc", "8h"], ["Js", "2c"], "3h")
    t.count.running += 8  # a deck rich in tens: true count well above +2
    obs.marker = 2
    t.observe(obs)
    t.set_agent_action("stand")  # 12 against a 3: basic says one more, the count says stay
    assert t.agent.hand.count_plays and "true count +2" in t.agent.hand.count_plays[0]
    obs.dealer = C(["3h", "Kd", "5c"])
    t.observe(obs)
    ace = next(r for r in t.last_round["results"] if r["is_agent"])
    assert ace["hand"]["outcome"] == "lose" and ace["hand"]["points"] == -0.5
    # Ana stayed on 19 (no count play) and wins: 1 against -0.5.
    assert t.last_round["results"][0]["versus_agent"] == "beat"


def test_no_bonus_when_the_count_does_not_change_the_call():
    t = table()
    obs = deal(t, ["Ts", "9d"], ["Tc", "8h"], ["Js", "2c"], "3h")
    obs.marker = 2
    t.observe(obs)
    t.set_agent_action("hit")  # basic strategy at a neutral count
    assert not t.agent.hand.count_plays


def test_rename_a_visitor_and_reset_the_tally():
    t = Table(["Ana", "Bo"], "Ace")
    t.seats[0].record["beat"] = 3
    t.seats[0].score = 2.5
    assert t.rename(0, "  Maya  ") == "Ana" and t.seats[0].name == "Maya"
    for bad in [(0, ""), (1, "maya"), (t.agent_seat, "Robo"), (0, "x" * 21)]:
        with pytest.raises(ValueError):
            t.rename(*bad)
    t.reset_scores()
    assert all(s.record == {"beat": 0, "tie": 0, "lost": 0} for s in t.seats)
    assert all(s.score == 0 for s in t.seats)


def test_cards_taken_back_during_the_deal_leave_the_hand_and_the_count():
    t = table()
    t.observe(Observation({0: C(["Ts"])}, []))            # a card is put down...
    assert t.seats[0].hand.cards == C(["Ts"])
    running = t.count.running
    t.observe(Observation({}, []))                        # ...and picked up again before play
    assert t.seats[0].hand is None and t.phase == "dealing"
    assert t.count.running == running + 1                 # Ts (-1) no longer counted
    t.observe(Observation({0: C(["Ts"])}, []))            # dealing it again is not a second sighting
    assert t.seats[0].hand.cards == C(["Ts"]) and not t.alerts


def test_one_card_taken_back_keeps_the_rest_of_the_deal():
    t = table()
    t.observe(Observation({0: C(["Ts"]), 1: C(["5c"])}, C(["9h"])))
    t.observe(Observation({0: C(["Ts"])}, C(["9h"])))     # Bo's card and nothing else removed
    assert t.seats[1].hand is None and t.seats[0].hand.cards == C(["Ts"]) and t.dealer == C(["9h"])
    t.observe(Observation({0: C(["Ts"])}, []))            # the dealer's card too
    assert t.dealer == []


def test_after_the_deal_a_removed_hand_is_still_a_leave():
    t = table(leave=True)
    deal(t, ["Ts", "6d"], ["5c", "6h"], ["9s", "7d"], "Th")
    assert t.phase == "playing"
    t.observe(Observation({1: C(["5c", "6h"]), 2: C(["9s", "7d"])}, C(["Th"]), marker=0))
    assert t.seats[0].hand.left  # unchanged rule: Ana handed back her first two cards


def test_restart_round_clears_the_cards_and_the_count_and_keeps_the_number():
    t = table()
    deal(t, ["Ts", "6d"], ["5c", "6h"], ["9s", "7d"], "Th")
    n, seen = t.round_no, len(t.count.seen)
    assert t.phase == "playing" and seen == 7
    t.restart_round()
    assert t.round_no == n and t.phase == "dealing" and len(t.count.seen) == 0
    assert all(s.hand is None for s in t.seats) and t.dealer == []


def test_the_marker_only_calls_the_agent():
    """The booth flow: visitors play without the marker; the dealer puts it on Ace for Ace's call."""
    t = table()
    obs = deal(t, ["Ts", "6d"], ["5c", "6h"], ["9s", "7d"], "Th")
    obs.marker = None
    t.observe(obs)
    obs.seats[0] = C(["Ts", "6d", "8c"])           # Ana: one more, 24, bust
    t.observe(obs)
    assert t.seats[0].hand.outcome == "bust" and t.current.index == 1
    obs.marker = 1                                 # the marker anywhere but on Ace means nothing
    t.observe(obs)
    assert t.current.index == 1 and not t.need_agent
    obs.marker = None
    t.observe(obs)
    obs.seats[1] = C(["5c", "6h", "9h"])           # Bo: one more, 20, and stays (no change on the table)
    t.observe(obs)
    assert t.current.index == 1 and not t.need_agent
    obs.marker = 2                                 # the dealer puts the marker on Ace
    t.observe(obs)
    assert t.seats[1].hand.done and t.need_agent and t.legal(t.agent) == ["hit", "stand"]
    t.set_agent_action("hit")
    obs.seats[2] = C(["9s", "7d", "2c"])           # Ace gets its card and is asked again, marker still there
    t.observe(obs)
    assert t.need_agent
    t.set_agent_action("stand")
    obs.dealer = C(["Th", "7c"])                   # dealer 17: the round ends
    t.observe(obs)
    res = {r["name"]: r["hand"]["outcome"] for r in t.last_round["results"]}
    assert res == {"Ana": "bust", "Bo": "win", "Ace": "win"} and not t.alerts


def test_a_marker_left_on_the_agent_does_not_call_it_next_hand():
    t = table()
    obs = deal(t, ["Ts", "9d"], ["Tc", "8h"], ["Js", "7c"], "5h")
    obs.marker = 2
    t.observe(obs)
    t.set_agent_action("stand")
    obs.dealer = C(["5h", "Kd", "6s"])
    t.observe(obs)
    assert t.phase == "results"
    t.observe(Observation(marker=2))               # cards cleared, the marker still on Ace's spot
    assert t.phase == "dealing" and "Take the marker off Ace" in t.instruction
    obs = Observation({0: C(["2s", "3d"]), 1: C(["4c", "5h"]), 2: C(["6s", "8d"])}, C(["9h"]), marker=2)
    t.observe(obs)
    assert t.phase == "playing" and not t.need_agent and t.current.index == 0
    obs.marker = None
    t.observe(obs)
    obs.marker = 2                                 # put back: now it calls Ace
    t.observe(obs)
    assert t.need_agent


def test_dealer_cards_dealt_first_by_mistake_keep_the_round():
    """Two dealer cards before the players: no alarm, everyone plays, the dealer keeps both cards."""
    t = table()
    t.observe(Observation({}, C(["6h", "Td"])))
    assert t.phase == "dealing" and not t.alerts
    t.observe(Observation({0: C(["Ts", "9d"]), 1: C(["5c", "6c"]), 2: C(["Js", "8c"])}, C(["6h", "Td"]), marker=0))
    assert not t.alerts and t.phase == "playing" and t.current.index == 0
    assert all(s.hand for s in t.seats) and t.dealer == C(["6h", "Td"])


def test_a_second_dealer_card_after_the_first_pass_stays_in_the_deal():
    """Everyone has one card and the dealer gets two: still the deal, nobody is out."""
    t = table()
    t.observe(Observation({0: C(["Ts"]), 1: C(["5c"]), 2: C(["Js"])}, C(["6h", "Td"])))
    assert t.phase == "dealing" and not t.alerts
    t.observe(Observation({0: C(["Ts", "9d"]), 1: C(["5c", "6c"]), 2: C(["Js", "8c"])}, C(["6h", "Td"]), marker=0))
    assert t.phase == "playing" and not t.alerts


def test_a_second_dealer_card_ends_a_deal_the_camera_misread():
    """The camera missed Bo's second card. When the dealer draws, the players are done anyway."""
    t = table()
    t.observe(Observation({0: C(["Ts", "9d"]), 1: C(["5c"]), 2: C(["Js", "8c"])}, C(["6h"])))
    assert t.phase == "dealing"
    t.observe(Observation({0: C(["Ts", "9d"]), 1: C(["5c"]), 2: C(["Js", "8c"])}, C(["6h", "Td"])))
    assert t.phase == "dealer" and any("one card for Bo" in a for a in t.alerts)
    t.observe(Observation({0: C(["Ts", "9d"]), 1: C(["5c"]), 2: C(["Js", "8c"])}, C(["6h", "Td", "2s"])))
    res = {r["name"]: r["hand"]["outcome"] for r in t.last_round["results"]}
    assert t.phase == "results" and res == {"Ana": "win", "Bo": "lose", "Ace": "push"}  # dealer 18


def test_the_marker_counts_for_the_agent_when_its_zone_is_nearest():
    from booth.vision.reading import marker_zone
    from booth.vision.zones import Zone
    zones = [Zone("seat0", [(0.0, .5), (.3, .5), (.3, 1), (0.0, 1)]), Zone("seat1", [(.35, .5), (.6, .5), (.6, 1), (.35, 1)]),
             Zone("seat2", [(.7, .5), (1, .5), (1, 1), (.7, 1)]), Zone("dealer", [(.3, 0), (.7, 0), (.7, .3), (.3, .3)])]
    assert marker_zone(.8, .7, zones, agent_zone="seat2") == "seat2"          # in Ace's box
    assert marker_zone(.85, .4, zones, agent_zone="seat2") == "seat2"         # 0.1 above it, nearest zone: Ace
    assert marker_zone(.85, .4, zones) is None                                 # without the agent rule: too far
    assert marker_zone(.45, .4, zones, agent_zone="seat2") is None            # nearest is seat1/dealer, too far


def test_the_camera_gets_the_agent_seat_before_any_table_exists():
    """At startup the booth opens the camera before it makes the table (camera mode)."""
    from booth.server import app as booth_app

    class FakeCam:
        def __init__(self, settings): self.settings = settings
        def start(self): pass

    b = booth_app.Booth.__new__(booth_app.Booth)
    b.cam, b.cfg = None, {"vision": {}, "table": {"players": ["Ana", "Bo"], "agent_seat": 2}}
    real, booth_app.OverheadCamera = booth_app.OverheadCamera, FakeCam
    try:
        assert b.camera().settings.agent_seat == 2
    finally:
        booth_app.OverheadCamera = real


def test_the_agent_never_decides_without_the_marker_during_play():
    """Visitors on 18 and 19 are not assumed done: only the marker put by Ace during play calls Ace."""
    t = table()
    obs = Observation({0: C(["Ts", "8d"]), 1: C(["Tc", "9h"]), 2: C(["Js", "6c"])}, C(["7h"]), marker=2)  # marker by Ace in the deal
    t.observe(obs)
    assert t.phase == "playing" and not t.need_agent and t.current.index == 0
    t.observe(obs)                                  # still there: still nobody called
    assert not t.need_agent and not t.seats[0].hand.done and "lift it" in t.instruction
    obs.marker = None
    t.observe(obs)                                  # lifted
    obs.marker = 2
    t.observe(obs)                                  # put back during play: now Ace decides
    assert t.need_agent and t.seats[0].hand.done and t.seats[1].hand.done
    t.set_agent_action("hit")
    obs.marker = None
    obs.seats[2] = C(["Js", "6c", "2d"])            # Ace's card, marker taken away
    t.observe(obs)
    assert not t.need_agent and "Put the marker back" in t.instruction
    obs.marker = 2
    t.observe(obs)
    assert t.need_agent


@pytest.mark.parametrize("seat", [0, 1])
def test_ace_can_play_first_or_in_the_middle(seat):
    t = Table(["Ana", "Bo"], "Ace", agent_seat=seat)
    hands = [["9s", "7d"], ["Tc", "5h"]]
    hands.insert(seat, ["Ts", "6d"])
    obs = Observation({i: C(h) for i, h in enumerate(hands)}, C(["Th"]), marker=None)
    t.observe(obs)
    if seat == 1:   # Ana plays first, then the marker on Ace means she stayed
        assert t.current.name == "Ana" and t.instruction == "Play with Ana. Then put the marker on Ace's spot to ask Ace."
    else:
        assert t.current.is_agent and t.instruction == "Put the marker on Ace for its call."
    obs.marker = seat
    t.observe(obs)
    assert t.current.is_agent and t.need_agent
    t.set_agent_action("stand")
    t.observe(obs)                   # the marker stays on Ace's spot: just the next player, by name
    assert t.current.name == ("Ana" if seat == 0 else "Bo")
    assert t.instruction == ("Play with Ana." if seat == 0 else "Play with Bo.")
    obs.dealer = C(["Th", "8c"])     # the first dealer card: the visitors left stayed
    t.observe(obs)
    assert t.phase == "results"
    res = {r["name"]: r["hand"]["outcome"] for r in t.last_round["results"]}
    assert res == {"Ace": "lose", "Ana": "lose", "Bo": "lose"}   # 16, 16 and 15 against 18


def test_moving_ace_swaps_chairs_with_one_visitor_between_rounds_only():
    t = table()                      # Ana 0, Bo 1, Ace 2
    t.seats[0].score = 2.0
    t.move_agent(0)                  # Ace first: Ana takes Ace's old chair, Bo stays
    assert [(s.index, s.name, s.is_agent) for s in t.seats] == [(0, "Ace", True), (1, "Bo", False), (2, "Ana", False)]
    assert t.agent_seat == 0 and t.agent.name == "Ace" and t.seats[2].score == 2.0   # scores go with the name
    deal(t, ["Ts", "6d"], ["Tc", "5h"], ["9s", "7d"], "Th")
    with pytest.raises(ValueError, match="between rounds"):
        t.move_agent(2)


def test_saving_a_setting_keeps_the_comments(tmp_path, monkeypatch):
    from booth.config import save_setting
    cfg = tmp_path / "config.yaml"
    cfg.write_text("table:\n  players: [Seat 1, Seat 2]\n  agent_seat: 2          # Ace's seat\n\nrules:\n  leave: false\n")
    monkeypatch.setenv("BOOTH_CONFIG", str(cfg))
    save_setting("table", "agent_seat", 0)
    assert cfg.read_text() == "table:\n  players: [Seat 1, Seat 2]\n  agent_seat: 0          # Ace's seat\n\nrules:\n  leave: false\n"
    cfg.write_text("table:\n  players: [Seat 1, Seat 2]\nrules:\n  leave: false\n")    # no agent_seat yet
    save_setting("table", "agent_seat", 1)
    assert "table:\n  agent_seat: 1\n  players" in cfg.read_text()



@pytest.mark.parametrize("seat", [0, 1, 2])
def test_the_simulated_table_shows_aces_stay_in_any_seat(seat):
    t = Table(["Ana", "Bo"], "Ace", agent_seat=seat, rules=Rules())
    vt = VirtualTable(t, [Visitor("Ana", 0.0), Visitor("Bo", 0.0)], seed=3, pause_steps=1)
    shown = []
    for _ in range(400):
        vt.step()
        t.observe(vt.observe())
        if t.need_agent:
            t.set_agent_action("stand")
        shown.append(vt.last_action)
        if t.phase == "results":
            break
    stay = [i for i, x in enumerate(shown) if x.startswith("Ace says stay")]
    assert stay, shown                                      # Ace's stay reaches the screen...
    assert shown[stay[0] + 1].startswith("Ace says stay")  # ...and stays there for more than one step


def test_a_card_between_zones_warns_until_it_is_moved():
    t = table()
    t.observe(Observation({0: C(["Ts"])}, [], loose=C(["6h"])))
    assert any("6" in w and "between zones" in w for w in t.warnings) and not t.alerts
    assert t.public_state()["warnings"] == t.warnings
    t.observe(Observation({0: C(["Ts"])}, C(["6h"])))      # moved into the dealer's spot
    assert t.warnings == [] and t.dealer == C(["6h"]) and t.phase == "dealing"


def test_a_dealer_card_read_again_is_swapped_not_drawn():
    """After the deal the camera re-reads the dealer's 6H as 6D: still one dealer card, the players play on."""
    t = table()
    obs = deal(t, ["Ts", "6d"], ["5c", "6h"], ["9s", "7d"], "8h")
    assert t.phase == "playing"
    obs.dealer = C(["8d"])
    t.observe(obs)
    assert t.phase == "playing" and t.dealer == C(["8d"]) and not t.alerts
    assert parse("8d") in t.count.seen and parse("8h") not in t.count.seen
