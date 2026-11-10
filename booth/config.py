"""Find and load config.yaml."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[1]  # booth/config.py -> project folder


def find_config() -> Path:
    """``BOOTH_CONFIG``, else ``config.yaml`` here or in the project folder, else the example."""
    if os.getenv("BOOTH_CONFIG"):
        return Path(os.environ["BOOTH_CONFIG"]).resolve()
    for path in (Path("config.yaml"), REPO / "config.yaml", REPO / "config.example.yaml"):
        if path.exists():
            return path.resolve()
    raise FileNotFoundError("no config.yaml: copy config.example.yaml to config.yaml")


def load_config() -> dict[str, Any]:
    """Load the config. Relative model and zone paths are relative to the config file's folder,
    so the booth finds them whichever folder it is started from."""
    path = find_config()
    cfg = yaml.safe_load(path.read_text())
    v = cfg.get("vision", {})
    for key in ("cards_model", "marker_model", "zones_file"):
        if isinstance(v.get(key), str) and not Path(v[key]).is_absolute():
            v[key] = str(path.parent / v[key])
    print(f"Booth config: {path}", flush=True)
    return cfg
