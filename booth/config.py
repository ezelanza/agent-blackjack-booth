"""Find and load config.yaml, and where the booth keeps its files.

``BOOTH_HOME`` is the folder for everything the booth writes or you add:
``config.yaml``, ``zones.yaml``, ``models/``, and ``datasets/``. It defaults to
the project folder. The container sets it to ``/data``, a folder on the host.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[1]  # booth/config.py -> project folder
HOME = Path(os.getenv("BOOTH_HOME") or REPO).resolve()


def find_config() -> Path:
    """``BOOTH_CONFIG``, else ``config.yaml`` here or in ``BOOTH_HOME``, else the example."""
    if os.getenv("BOOTH_CONFIG"):
        return Path(os.environ["BOOTH_CONFIG"]).resolve()
    for path in (Path("config.yaml"), HOME / "config.yaml", REPO / "config.example.yaml"):
        if path.exists():
            return path.resolve()
    raise FileNotFoundError("no config.yaml: copy config.example.yaml to config.yaml")


def load_config() -> dict[str, Any]:
    """Load the config. Relative model, zone, and certificate paths are relative to the config file's folder,
    so the booth finds them whichever folder it is started from."""
    path = find_config()
    cfg = yaml.safe_load(path.read_text())
    v = cfg.get("vision", {})
    for key in ("cards_model", "marker_model", "zones_file"):
        if isinstance(v.get(key), str) and not Path(v[key]).is_absolute():
            v[key] = str(path.parent / v[key])
    a = cfg.get("agent", {})
    if isinstance(a.get("ca_bundle"), str) and not Path(a["ca_bundle"]).is_absolute():
        a["ca_bundle"] = str(path.parent / a["ca_bundle"])
    print(f"Booth config: {path}", flush=True)
    return cfg
