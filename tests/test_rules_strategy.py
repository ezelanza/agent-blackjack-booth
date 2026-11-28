from booth.cards import parse, parse_many
from booth.counting import Count
from booth.rules import Rules, dealer_should_draw, hand_value, is_blackjack, outcome, tiebreak, versus
from booth.strategy import advise


def test_hand_values():
    assert hand_value(parse_many(["As", "6d"])) == (17, True)
    assert hand_value(parse_many(["As", "6d", "Kc"])) == (17, False)
    assert hand_value(parse_many(["As", "Ad", "9c"])) == (21, True)
    assert is_blackjack(parse_many(["As", "Kd"])) and not is_blackjack(parse_many(["As", "5d", "5c"]))
    assert parse("10h") == parse("Th")


def test_dealer_stands_on_soft_17():
    assert not dealer_should_draw(parse_many(["As", "6d"]), Rules())
    assert dealer_should_draw(parse_many(["As", "6d"]), Rules(dealer_hits_soft_17=True))
    assert dealer_should_draw(parse_many(["Ts", "6d"]), Rules())


def test_count_catches_duplicate_cards_in_one_deck():
    c = Count()
    assert c.see(parse("5h")) and c.see(parse("Ks"))
    assert not c.see(parse("5h"))
    assert c.running == 0 and c.remaining == 50


def a(hand, up, tc=0.0, leave=True):
    return advise(parse_many(hand), parse(up), tc, leave)


def test_basic_strategy():
    assert a(["Ts", "6d"], "7h").action == "hit"
    assert a(["Ts", "6d"], "6h").action == "stand"
    assert a(["6s", "5d"], "6h").action == "hit"       # no doubling without bets: 11 takes one more
    assert a(["As", "7d"], "4h").action == "stand"
    assert a(["As", "7d"], "9h").action == "hit"
    assert a(["Ts", "Td"], "6h").action == "stand"


def test_leave_on_bad_first_two_cards():
    assert a(["Ts", "6d"], "Th").action == "leave"
    assert a(["Ts", "4d"], "Ah").action == "leave"
    assert a(["Ts", "6d"], "Th", tc=-1, leave=False).action == "hit"  # after one more, leaving is not allowed
    assert a(["Ts", "3d"], "Th").action == "hit"               # 13 against a 10 is worth playing
    assert a(["As", "5d"], "Ah").action == "hit"               # soft hands never leave


def test_count_changes_the_play():
    assert a(["Ts", "6d"], "Th", tc=-1, leave=False).action == "hit"
    d = a(["Ts", "6d"], "Th", tc=0.5, leave=False)
    assert d.action == "stand" and d.basic == "hit" and d.deviation
    assert a(["Ts", "2d"], "4h", tc=-1).action == "hit"
    d = a(["Ts", "5d"], "9h", tc=2.5)
    assert d.action == "leave" and d.basic == "hit" and d.deviation
    assert a(["Ts", "5d"], "9h", tc=1.0).action == "hit"


def test_outcomes_and_the_round_against_the_agent():
    dealer = parse_many(["Th", "8c"])
    assert outcome(parse_many(["Ts", "9d"]), False, dealer) == "win"
    assert outcome(parse_many(["Ts", "8d"]), False, dealer) == "push"
    assert outcome(parse_many(["Ts", "6d"]), True, dealer) == "left"
    assert outcome(parse_many(["Ts", "6d", "9c"]), False, dealer) == "bust"
    assert outcome(parse_many(["As", "Kd"]), False, dealer) == "blackjack"
    assert outcome(parse_many(["As", "Kd"]), False, parse_many(["Ah", "Qc"])) == "push"
    assert versus(1.5, 1.0) == "beat"    # blackjack beats a win
    assert versus(-0.5, -1.0) == "beat"  # leaving loses half
    assert versus(-1.0, -1.0) == "tie"
    assert versus(0.0, 1.0) == "lost"    # a push loses to a win


def test_total_breaks_a_tie_only_when_both_beat_the_dealer():
    rules = Rules()
    hand = lambda outcome, total: {"outcome": outcome, "total": total}
    # Dealer busts: 17 and 12 both win (+1 each); the higher total wins.
    assert versus(1.0, 1.0, tiebreak(hand("win", 17), hand("win", 12), rules)) == "beat"
    assert versus(1.0, 1.0, tiebreak(hand("win", 15), hand("win", 15), rules)) == "tie"
    # Dealer 18: 17 and 12 both lose; both lost, no tiebreak.
    assert tiebreak(hand("lose", 17), hand("lose", 12), rules) is None
    assert versus(-1.0, -1.0, tiebreak(hand("lose", 17), hand("lose", 12), rules)) == "tie"
    # Pushes and blackjacks stay tied; points still come first.
    assert tiebreak(hand("push", 18), hand("push", 18), rules) is None
    assert tiebreak(hand("blackjack", 21), hand("blackjack", 21), rules) is None
    assert versus(1.0, 1.5, tiebreak(hand("win", 20), hand("blackjack", 21), rules)) == "lost"
    # rules.tiebreak_total: false is plain blackjack.
    assert tiebreak(hand("win", 17), hand("win", 12), Rules(tiebreak_total=False)) is None
