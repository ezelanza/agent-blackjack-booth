"""Scanning the turn marker by clicking it: other changes on the table are ignored."""

import numpy as np
import pytest

from booth.training.marker_synth import scan

cv2 = pytest.importorskip("cv2")


def _table():
    empty = np.full((360, 640, 3), (40, 120, 40), np.uint8)  # a green mat
    frame = empty.copy()
    cv2.circle(frame, (500, 250), 18, (0, 200, 255), -1)      # the marker
    cv2.rectangle(frame, (60, 60), (110, 130), (240, 240, 240), -1)  # a card left on the table
    return frame, empty


def test_clicking_the_marker_ignores_the_rest(tmp_path):
    frame, empty = _table()
    r = scan(frame, empty, out=tmp_path, at=(500 / 640, 250 / 360))
    assert abs(r["at"][0] - 500 / 640) < 0.02 and r["size"][0] < 50   # the marker, not the card
    assert (tmp_path / "marker.png").exists()


def test_clicking_where_nothing_changed_says_so(tmp_path):
    frame, empty = _table()
    with pytest.raises(ValueError, match="nothing changed where you clicked"):
        scan(frame, empty, out=tmp_path, at=(0.5, 0.9))
