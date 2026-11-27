"""Print what the overhead camera reads, once a second, to calibrate the zones.

Usage: python scripts/check_camera.py [config.yaml]

Draw the zones first on the Zones tab of /train. Lay cards in each seat zone and in
the dealer zone, put the turn marker in front of a seat, and adjust the zones
until every card and the marker's seat print correctly.
"""

import os
import sys
import time

from booth.config import load_config
from booth.vision.camera import OverheadCamera, VisionSettings

if len(sys.argv) > 1:
    os.environ["BOOTH_CONFIG"] = sys.argv[1]
cam = OverheadCamera(VisionSettings.from_config(load_config()["vision"]))
print(cam.load_detectors())
cam.start()
while True:
    time.sleep(1)
    obs = cam.observe()
    seats = {s: " ".join(map(str, cards)) for s, cards in sorted(obs.seats.items())}
    print(f"dealer: {' '.join(map(str, obs.dealer)) or '-'} | marker: {obs.marker} | seats: {seats}"
          + (f" | {cam.error}" if cam.error else ""))
