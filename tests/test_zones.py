import pytest

from booth.cards import parse
from booth.vision.detector import Detection
from booth.vision.reading import read_frame
from booth.vision.zones import Zone, load_zones, save_zones, suggest_zones, zone_names


def test_rectangle_becomes_polygon():
    z = Zone.from_any("dealer", [0.2, 0.3, 0.6, 0.7])
    assert z.points == [(0.2, 0.3), (0.6, 0.3), (0.6, 0.7), (0.2, 0.7)]
    assert z.contains(0.4, 0.5)
    assert not z.contains(0.1, 0.5)


def test_contains_follows_polygon_not_bounding_box():
    tri = Zone.from_any("seat0", [[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]])
    assert tri.contains(0.2, 0.2)
    assert not tri.contains(0.8, 0.8)  # inside the bounding box, outside the triangle


@pytest.mark.parametrize("bad", [[[0.1, 0.1], [0.2, 0.2]], [[0.1, 0.1], [1.5, 0.2], [0.3, 0.9]]])
def test_rejects_invalid_zones(bad):
    with pytest.raises(ValueError):
        Zone.from_any("dealer", bad)


def test_zone_names_cover_every_seat():
    assert zone_names(3) == ["felt", "dealer", "seat0", "seat1", "seat2"]


def test_zones_file_replaces_config_rectangles(tmp_path):
    path = tmp_path / "zones.yaml"
    fallback = {"dealer": [0.3, 0.0, 0.7, 0.3]}
    assert load_zones(path, fallback)["dealer"].points[0] == (0.3, 0.0)
    zones = {"dealer": Zone.from_any("dealer", [0.2, 0.1, 0.8, 0.3]),
             "seat0": Zone.from_any("seat0", [[0.1, 0.8], [0.3, 0.75], [0.35, 0.95]])}
    save_zones(path, zones)
    assert load_zones(path, fallback) == zones


def test_suggested_layout_puts_dealer_on_top_and_seat0_left():
    felt = [(0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)]
    s = suggest_zones(felt, seats=3)
    assert set(s) == {"dealer", "seat0", "seat1", "seat2"}
    cx = lambda pts: sum(p[0] for p in pts) / len(pts)
    cy = lambda pts: sum(p[1] for p in pts) / len(pts)
    assert cx(s["seat0"]) < cx(s["seat1"]) < cx(s["seat2"])
    assert all(cy(s["dealer"]) < cy(s[f"seat{i}"]) for i in range(3))
    zones = [Zone.from_any(n, p) for n, p in s.items()]
    for i, a in enumerate(zones):  # zones do not overlap
        for b in zones[i + 1:]:
            assert not any(b.contains(x, y) for x, y in a.points)


def test_polygon_zones_read_cards_and_the_marker():
    seat = Zone.from_any("seat0", [[0.0, 0.5], [0.4, 0.4], [0.5, 1.0], [0.0, 1.0]])
    dealer = Zone.from_any("dealer", [0.3, 0.0, 0.7, 0.3])
    cards = [Detection("AS", 0.2, 0.7, (0, 0, 0, 0)), Detection("KH", 0.5, 0.1, (0, 0, 0, 0)),
             Detection("2C", 0.9, 0.9, (0, 0, 0, 0))]  # outside every zone
    marker = [Detection("marker", 0.25, 0.9, (0, 0, 0, 0))]
    obs = read_frame(cards + marker, [seat, dealer])
    assert obs.dealer == [parse("KH")]
    assert obs.seats == {0: [parse("AS")]} and obs.marker == 0


def test_detect_felt_finds_green_table_despite_cards_on_edge():
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    from booth.vision.zones import detect_felt

    img = np.full((720, 1280, 3), (40, 60, 90), np.uint8)
    cv2.ellipse(img, (640, 380), (560, 300), 0, 0, 360, (30, 110, 20), -1)
    cv2.rectangle(img, (350, 560), (450, 650), (250, 250, 250), -1)  # a card straddling the felt's edge
    felt = Zone("felt", detect_felt(img))
    assert felt.contains(0.5, 0.5)
    assert felt.contains(400 / 1280, 605 / 720)  # the card does not dent the outline
    assert not felt.contains(0.02, 0.02)
    assert detect_felt(np.full((720, 1280, 3), (40, 60, 90), np.uint8)) is None


def test_missing_models_are_reported_not_raised(tmp_path):
    from booth.vision.camera import OverheadCamera, VisionSettings

    cam = OverheadCamera(VisionSettings(cards_model=str(tmp_path / "nope"), marker_model=None,
                                        zones_file=str(tmp_path / "zones.yaml")))  # not started: no camera needed
    models = cam.load_detectors()
    assert models["cards"].startswith("missing:")
    assert models["marker"].startswith("none:")  # marker_model null: play without a turn marker
    assert cam.cards is None and cam.marker is None


def test_config_paths_resolve_from_config_folder(tmp_path, monkeypatch):
    from booth.config import load_config

    cfg = tmp_path / "booth" / "config.yaml"
    cfg.parent.mkdir()
    cfg.write_text("vision:\n  cards_model: models/cards_openvino_model\n  marker_model: null\n  zones_file: zones.yaml\n")
    monkeypatch.setenv("BOOTH_CONFIG", str(cfg))
    monkeypatch.chdir(tmp_path)  # started from another folder
    v = load_config()["vision"]
    assert v["cards_model"] == str(cfg.parent / "models/cards_openvino_model")
    assert v["zones_file"] == str(cfg.parent / "zones.yaml")
    assert v["marker_model"] is None
