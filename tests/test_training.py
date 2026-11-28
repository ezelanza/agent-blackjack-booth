"""Training photos: saving in YOLO format, automatic boxes for cards and the turn marker."""

import pytest

from booth.training.autolabel import card_boxes, marker_boxes
from booth.training.dataset import CARD_CLASSES, MARKER_CLASSES, Box, Dataset
from booth.vision.detector import Detection

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")


def test_card_classes_match_the_downloaded_model_order():
    assert len(CARD_CLASSES) == 52 and len(set(CARD_CLASSES)) == 52
    assert CARD_CLASSES[:5] == ["10C", "10D", "10H", "10S", "2C"] and CARD_CLASSES[-1] == "QS"


def test_photos_are_saved_in_yolo_format_with_a_val_split(tmp_path):
    ds = Dataset(tmp_path / "cards", CARD_CLASSES)
    frame = np.zeros((100, 200, 3), np.uint8)
    for _ in range(5):
        ds.save(frame, [Box("5C", 20, 10, 60, 50)])
    assert len(list((tmp_path / "cards/images/train").glob("*.jpg"))) == 4
    assert len(list((tmp_path / "cards/images/val").glob("*.jpg"))) == 1  # every fifth photo
    line = next((tmp_path / "cards/labels/train").glob("*.txt")).read_text().split()
    assert line == [str(CARD_CLASSES.index("5C")), "0.200000", "0.300000", "0.200000", "0.400000"]
    assert ds.counts()["5C"] == 5 and ds.counts()["AS"] == 0
    assert "names" in ds.write_data_yaml().read_text()


def test_undo_deletes_the_newest_photo(tmp_path):
    ds = Dataset(tmp_path / "marker", MARKER_CLASSES)
    frame = np.zeros((50, 50, 3), np.uint8)
    ds.save(frame, [Box("marker", 1, 1, 9, 9)])
    ds.save(frame, [Box("marker", 2, 2, 9, 9)])
    assert ds.delete_last()
    assert ds.counts() == {"marker": 1}
    assert ds.delete_last() and ds.delete_last() is None


def test_card_boxes_take_the_card_you_picked():
    dets = [Detection("8S", .3, .3, (10, 10, 30, 40), .19), Detection("5C", .6, .6, (50, 50, 70, 80), .4),
            Detection("marker", .8, .8, (90, 90, 99, 99))]
    boxes = card_boxes(dets, "5C")
    assert [(b.label, b.x1) for b in boxes] == [("5C", 10), ("5C", 50)]  # the marker is not a card box


def test_marker_boxes_find_a_new_round_thing_on_the_table():
    empty = np.full((480, 640, 3), (30, 110, 20), np.uint8)  # green felt
    frame = empty.copy()
    cv2.circle(frame, (250, 240), 30, (0, 210, 255), -1)            # the yellow turn marker
    cv2.rectangle(frame, (500, 50), (620, 70), (200, 200, 200), -1)  # a long thin thing: not the marker
    boxes = marker_boxes(frame, empty)
    assert len(boxes) == 1 and boxes[0].label == "marker"
    assert round((boxes[0].x1 + boxes[0].x2) / 2) == 250
    assert marker_boxes(frame, None) == []  # no empty-table photo yet


def test_hand_boxes_name_only_the_new_card():
    from booth.training.autolabel import hand_boxes
    W = 1000
    # photo 1: the 5H alone, two corners; the model calls it "5D" (wrong), which doesn't matter
    d1 = [Detection("5D", 0, 0, (100, 100, 120, 130), .4), Detection("5D", 0, 0, (200, 300, 220, 330), .3)]
    b1, new1 = hand_boxes(d1, [], "5H", W)
    assert new1 == 2 and {b.label for b in b1} == {"5H"}
    # photo 2: the KS added on top, covering the 5H's lower corner; the 5H's top corner moved 3 px
    d2 = [Detection("5H", 0, 0, (103, 101, 123, 131), .5), Detection("KC", 0, 0, (140, 110, 160, 140), .2),
          Detection("KC", 0, 0, (240, 310, 260, 340), .2), Detection("7S", 0, 0, (900, 900, 910, 910), .1)]
    b2, new2 = hand_boxes(d2, b1, "KS", W)
    assert new2 == 2                                   # the 0.1 proposal is noise and dropped
    assert [b.label for b in b2] == ["5H", "KS", "KS"]  # the covered 5H corner is simply gone


def test_delete_a_card_removes_every_photo_that_shows_it(tmp_path):
    import numpy as np
    ds = Dataset(tmp_path, CARD_CLASSES)
    frame = np.zeros((100, 100, 3), np.uint8)
    ds.save(frame, [Box("5H", 1, 1, 10, 10)])                               # 5H alone
    ds.save(frame, [Box("5H", 1, 1, 10, 10), Box("KS", 20, 20, 30, 30)])    # a hand with 5H
    ds.save(frame, [Box("KS", 20, 20, 30, 30)])                             # KS alone
    assert ds.photos_of("5H") == {"alone": 1, "in_hands": 1}
    assert ds.delete_class("5H") == {"alone": 1, "in_hands": 1}
    assert ds.counts()["5H"] == 0 and ds.counts()["KS"] == 1 and ds.photos() == 1


def test_train_while_playing_runs_at_low_priority(monkeypatch, tmp_path):
    import asyncio
    from booth.server import training as T
    started = {}

    class Proc:
        def poll(self): return None

    def popen(args, **kw):
        started.update(args=args, env=kw["env"])
        return Proc()

    monkeypatch.setattr(T, "DATASETS", tmp_path)
    monkeypatch.setattr(T, "_dataset", lambda kind: None)
    monkeypatch.setattr(T.subprocess, "Popen", popen)
    monkeypatch.setattr(T, "job", {})
    r = asyncio.run(T.run(T.TrainIn(kind="cards", while_playing=True)))
    assert r["while_playing"] and started["env"].get("TRAIN_WHILE_PLAYING") == "1"
    assert started["args"][:3] == ["nice", "-n", "19"]
    monkeypatch.setattr(T, "job", {})
    asyncio.run(T.run(T.TrainIn(kind="cards")))
    assert started["args"][0] != "nice" and "TRAIN_WHILE_PLAYING" not in started["env"]


def test_stop_ends_the_training_and_its_children(monkeypatch, tmp_path):
    import asyncio
    import subprocess
    import sys
    from booth.server import training as T
    log = tmp_path / "train.log"
    # a stand-in training: a parent with a child, like the trainer with its data loaders
    code = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
    proc = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
    monkeypatch.setattr(T, "job", {"kind": "cards", "process": proc, "log": log})
    r = asyncio.run(T.stop())
    assert r == {"stopped": "cards"} and proc.poll() is not None and T.job["stopped"]
    assert "Nothing was installed" in log.read_text()
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        asyncio.run(T.stop())        # nothing running now


def test_stopping_photo_generation_deletes_the_half_set(monkeypatch, tmp_path):
    import asyncio
    import subprocess
    import sys
    from booth.server import training as T
    half = tmp_path / "cards" / "images" / "train"
    half.mkdir(parents=True)
    (half / "synth_00001.jpg").write_bytes(b"x")
    (half / "real_0001.jpg").write_bytes(b"x")       # photos taken on /train stay
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    monkeypatch.setattr(T, "DATASETS", tmp_path)
    monkeypatch.setattr(T, "job", {"kind": "generate", "process": proc, "log": tmp_path / "generate.log"})
    asyncio.run(T.stop())
    assert not (half / "synth_00001.jpg").exists() and (half / "real_0001.jpg").exists()
