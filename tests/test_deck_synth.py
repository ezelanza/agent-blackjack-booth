import random

import cv2
import numpy as np

from booth.training import deck as D
from booth.training import synth as S
from booth.vision.zones import Zone

W, H = 1920, 1080


def _table():
    t = np.full((H, W, 3), (40, 110, 40), np.uint8)
    return t + np.random.default_rng(1).integers(0, 12, t.shape, dtype=np.uint8)


def _card(label):
    c = np.full((D.CARD_H, D.CARD_W, 3), 245, np.uint8)
    cv2.putText(c, label, (8, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 200), 3)
    return c


def test_scan_finds_each_card_and_its_size_on_the_table():
    table, frame = _table(), _table()
    for i, angle in enumerate([0, 15, -20, 90, 5, -10]):
        M = cv2.getRotationMatrix2D((D.CARD_W / 2, D.CARD_H / 2), angle, 0.45)
        M[0, 2] += 250 + i * 270 - D.CARD_W / 2
        M[1, 2] += 540 - D.CARD_H / 2
        w = cv2.warpAffine(_card("X"), M, (W, H))
        m = cv2.warpAffine(np.full((D.CARD_H, D.CARD_W), 255, np.uint8), M, (W, H))
        frame[m > 127] = w[m > 127]
    quads = D.find_cards(frame, table)
    assert len(quads) == 6
    heights = [np.linalg.norm(q[3] - q[0]) for q in quads]
    assert abs(np.median(heights) - D.CARD_H * 0.45) < 4
    up = D.straighten(frame, quads[0])
    assert up.shape[:2] == (D.CARD_H, D.CARD_W)


def test_generated_hands_label_only_visible_corners():
    zone = Zone("seat0", [(0.1, 0.55), (0.45, 0.55), (0.45, 0.95), (0.1, 0.95)])
    region = S._regions([zone])[0][1]
    cards = {k: _card(k) for k in ["5H", "KS", "9D", "AC", "QD"]}
    rng = random.Random(4)
    for _ in range(10):
        img, labels = S.make_one(_table(), cards, D.DEFAULT_CORNER, D.CARD_H * 0.45, region, zone, rng)
        assert img.shape[0] < H and img.shape[1] < W          # a zone crop, like the booth reads
        assert labels and all(0 <= x <= 1 and 0 <= y <= 1 and 0 < w < 1 and 0 < h < 1 for _, x, y, w, h in labels)
        assert len(labels) <= 2 * 4                            # at most 2 corners per card, 4 cards



def test_fixing_a_few_cards_puts_them_in_every_hand():
    from booth.training.dataset import CARD_CLASSES
    zone = Zone("seat0", [(0.1, 0.55), (0.45, 0.55), (0.45, 0.95), (0.1, 0.95)])
    region = S._regions([zone])[0][1]
    cards = {k: _card(k) for k in ["5H", "KS", "9D", "AC", "QD", "2C"]}
    focus, rng, seen, with_focus = ["5H", "KS"], random.Random(4), set(), 0
    ids = {CARD_CLASSES.index(c) for c in focus}
    for _ in range(40):
        img, labels = S.make_one(_table(), cards, D.DEFAULT_CORNER, D.CARD_H * 0.45, region, zone, rng, focus)
        classes = {c for c, *_ in labels}
        seen |= classes & ids
        with_focus += bool(classes & ids)
    assert seen == ids            # both cards are taught, not just one
    assert with_focus >= 36       # nearly every photo shows one (a covered corner can hide it)


def test_a_new_table_photo_forgets_the_card_size_but_keeps_the_cards(tmp_path):
    deck = D.Deck(tmp_path)
    deck.save_table(_table())
    quad = np.array([[0, 0], [90, 0], [90, 126], [0, 126]], np.float32)
    deck.save_card("5H", _card("5H"), quad, [])        # scanned at home: 126 px tall
    assert round(deck.card_height_px()) == 126
    deck.save_table(_table())                          # the booth's green mat
    assert deck.card_height_px() is None and deck.cards() == ["5H"]
    deck.measure([quad * 0.6])                         # one scan on the booth table measures them there
    assert round(deck.card_height_px()) == round(126 * 0.6)


def test_corner_label_covers_the_suit_when_the_model_boxes_the_rank_alone(tmp_path):
    deck = D.Deck(tmp_path)
    quad = np.array([[0, 0], [90, 0], [90, 126], [0, 126]], np.float32)
    for k in ["5H", "KS", "9D", "AC", "QD", "QH"]:
        deck.save_card(k, _card(k), quad, [[0.04, 0.03, 0.18, 0.16]])   # rank only, no suit
    x1, y1, x2, y2 = deck.corner_template()
    assert y2 >= D.DEFAULT_CORNER[3] and x2 >= D.DEFAULT_CORNER[2]      # reaches down over the suit
    assert x1 <= 0.04 and y1 <= 0.03
