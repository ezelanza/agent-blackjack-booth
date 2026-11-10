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
