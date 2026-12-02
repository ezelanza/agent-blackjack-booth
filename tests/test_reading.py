"""Reading the table from detections: cards per zone, the marker, and keeping each zone steady."""

from booth.cards import parse
from booth.table import Observation
from booth.vision.detector import Detection
from booth.vision.reading import Stabilizer, read_frame
from booth.vision.zones import Zone

SEAT0 = Zone.from_any("seat0", [0.0, 0.5, 0.5, 1.0])
DEALER = Zone.from_any("dealer", [0.3, 0.0, 0.7, 0.3])


def card(label, x, y=0.7):
    return Detection(label, x, y)


def test_fanned_cards_stay_one_hand():
    # dealt overlapping, each card's corner 3% of the frame to the right of the last
    obs = read_frame([card("5H", 0.16), card("AS", 0.10), card("KD", 0.13)], [SEAT0, DEALER])
    assert [str(c) for c in obs.seats[0]] == ["As", "Kd", "5h"]


def test_two_corner_boxes_are_one_card():
    obs = read_frame([card("AS", 0.10, 0.65), card("AS", 0.14, 0.75)], [SEAT0])
    assert obs.seats[0] == [parse("AS")]


def test_the_marker_is_read_by_zone():
    assert read_frame([Detection("marker", 0.2, 0.9)], [SEAT0, DEALER]).marker == 0
    assert read_frame([Detection("marker", 0.5, 0.1)], [SEAT0, DEALER]).marker == "dealer"
    assert read_frame([Detection("chip_25", 0.2, 0.9)], [SEAT0]).seats == {}  # unknown labels are ignored


def test_a_flickering_seat_does_not_freeze_the_dealer():
    s = Stabilizer(seats=[0], window=10, min_hits=7)
    for i in range(10):
        seat_cards = [parse("AS")] if i % 2 else []  # seat 0 flickers every other frame
        s.push(Observation(seats={0: seat_cards} if seat_cards else {}, dealer=[parse("7C")]))
    steady = s.observation()
    assert steady.dealer == [parse("7C")]  # the dealer zone updated anyway
    assert 0 not in steady.seats           # the flickering seat is not trusted yet


def test_a_hand_passing_over_is_ignored():
    s = Stabilizer(seats=[0], window=10, min_hits=7)
    for _ in range(10):
        s.push(Observation(dealer=[parse("7C")]))
    for _ in range(3):  # three frames where a hand hides the dealer's card
        s.push(Observation())
    assert s.observation().dealer == [parse("7C")]


def test_weak_boxes_are_kept_for_display_but_not_read():
    import numpy as np

    from booth.vision.camera import OverheadCamera, VisionSettings

    class Fake:
        def detect(self, frame, region=None):
            return [Detection("8S", 0.2, 0.7, conf=0.74), Detection("5C", 0.15, 0.7, conf=0.38)]

    cam = OverheadCamera(VisionSettings(zones={"seat0": [0.0, 0.5, 0.5, 1.0]}, confidence=0.5))
    cam.cards = Fake()
    cam._process(np.zeros((10, 10, 3), np.uint8))
    assert [d.label for d in cam.detections] == ["8S", "5C"]  # the Test detection tab shows both
    assert cam.reading.seats[0] == [parse("8S")]              # the game reads only the confident one
    cam.settings.confidence = 0.3                             # the Test detection slider
    cam._process(np.zeros((10, 10, 3), np.uint8))
    assert [str(c) for c in cam.reading.seats[0]] == ["5c", "8s"]


def test_a_partly_covered_card_does_not_hold_back_the_hand():
    s = Stabilizer(seats=[0], window=10, min_hits=7)
    a, b, c = parse("9H"), parse("7C"), parse("5D")
    for i in range(20):  # the middle card is missed in every fourth frame, never at the same time as the others
        s.push(Observation(seats={0: [a, c] if i % 4 == 0 else [a, b, c]}))
    assert s.observation().seats[0] == [a, b, c]


def test_a_card_taken_away_leaves_the_hand():
    s = Stabilizer(seats=[0], window=10, min_hits=7)
    a, b = parse("9H"), parse("7C")
    for _ in range(10):
        s.push(Observation(seats={0: [a, b]}))
    for _ in range(3):  # a hand hides one card for a moment: it stays
        s.push(Observation(seats={0: [a]}))
    assert s.observation().seats[0] == [a, b]
    for _ in range(7):  # gone for good
        s.push(Observation(seats={0: [a]}))
    assert s.observation().seats[0] == [a]


def test_marker_next_to_a_seat_counts_for_the_nearest_seat():
    seat0 = Zone("seat0", [(0.0, 0.6), (0.4, 0.6), (0.4, 1.0), (0.0, 1.0)])
    seat1 = Zone("seat1", [(0.6, 0.6), (1.0, 0.6), (1.0, 1.0), (0.6, 1.0)])
    dealer = Zone("dealer", [(0.2, 0.0), (0.8, 0.0), (0.8, 0.3), (0.2, 0.3)])
    zones = [seat0, seat1, dealer]
    m = lambda x, y, **k: read_frame([Detection("marker", x, y)], zones, **k).marker
    assert m(0.2, 0.8) == 0            # inside, as before
    assert m(0.43, 0.8) == 0           # just outside seat0's right edge: seat0
    assert m(0.57, 0.8) == 1           # just outside seat1's left edge: seat1
    assert m(0.5, 0.33) == "dealer"    # just below the dealer zone
    assert m(0.5, 0.45) is None        # in the middle of the table, far from every zone: nobody
    assert m(0.43, 0.8, marker_reach=0.01) is None  # a tighter reach (vision.marker_reach)


def test_marker_and_cards_have_their_own_confidence():
    from booth.vision.camera import OverheadCamera, VisionSettings
    cam = OverheadCamera.__new__(OverheadCamera)
    cam.settings = VisionSettings(confidence=0.5, marker_confidence=0.25)
    assert cam.threshold("marker") == 0.25
    assert cam.threshold("AS") == 0.5


def test_a_card_between_zones_is_read_as_loose():
    obs = read_frame([card("AS", 0.10), card("7C", 0.8, 0.2)], [SEAT0, DEALER])  # 7C: right of the dealer zone
    assert obs.seats[0] == [parse("AS")] and obs.dealer == [] and obs.loose == [parse("7C")]
    s = Stabilizer(seats=[0], window=10, min_hits=7)
    for _ in range(10):
        s.push(obs)
    assert s.observation().loose == [parse("7C")]  # a steady loose card reaches the table


def test_one_corner_read_as_two_cards_keeps_the_stronger():
    box = (100, 100, 140, 150)
    obs = read_frame([Detection("6H", 0.6, 0.15, box, 0.9), Detection("6D", 0.6, 0.15, box, 0.6)], [SEAT0, DEALER])
    assert obs.dealer == [parse("6H")]


def test_a_card_read_again_under_another_name_replaces_it():
    """One dealer card: 6H for a while, then the camera settles on 6D. Never two cards."""
    s = Stabilizer(seats=[0], window=10, min_hits=7)
    for _ in range(10):
        s.push(Observation(dealer=[parse("6H")]))
    for _ in range(10):
        steady = s.push(Observation(dealer=[parse("6D")]))
        assert len(steady.dealer) == 1
    assert steady.dealer == [parse("6D")]


def test_a_real_second_card_still_joins():
    s = Stabilizer(seats=[0], window=10, min_hits=7)
    for _ in range(10):
        s.push(Observation(dealer=[parse("6H")]))
    for _ in range(10):
        steady = s.push(Observation(dealer=[parse("6H"), parse("9C")]))
    assert steady.dealer == [parse("6H"), parse("9C")]
