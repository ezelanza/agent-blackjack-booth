# Install the blackjack booth

This guide installs the booth on one computer, runs a simulated game, and marks the table for the camera. You need about 10 minutes.

You need:

- Python 3.10 or newer. Check with `python3 --version`.
- This folder, `agent-blackjack-booth`.
- A camera above the table. A laptop's built-in camera works for a first try.

## 1. Install

Open a terminal and run:

```bash
cd agent-blackjack-booth
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,camera]"
```

On Windows, run `.venv\Scripts\activate` instead of `source .venv/bin/activate`.

## 2. Check the install

```bash
pytest
```

Expected: `44 passed`.

## 3. Create the config

```bash
cp config.example.yaml config.yaml
```

Open `config.yaml` and change one line:

```yaml
  use_llm: false
```

The agent then plays without a language model.

## 4. Allow the camera (macOS only)

macOS asks for permission the first time an app uses the camera. Run this once and click **Allow**:

```bash
python -c "import cv2; print(cv2.VideoCapture(0).read()[0])"
```

Expected: `True`. If it prints `False`, open **System Settings > Privacy & Security > Camera**, turn on your terminal app, and run the command again.

## 5. Start the booth

From the `agent-blackjack-booth` folder:

```bash
.venv/bin/uvicorn booth.server.app:app --host 0.0.0.0 --port 8000
```

`.venv/bin/` makes sure the booth runs with the libraries installed in step 1, even in a new terminal. Keep this terminal open. Press `Ctrl+C` to stop the booth.

## 6. Watch a simulated game

Open <http://localhost:8000/>. A simulated dealer and two simulated visitors play against the agent. Rounds start on their own.

## 7. Mark the table

Open <http://localhost:8000/setup>. You see the camera picture.

1. Click **Suggest zones**. The page finds the green felt and draws a dealer zone and one zone per seat.
2. Drag each zone's corners until it covers the right spot:
   - **Dealer**: where the dealer's cards go.
   - **Seat 1**, **Seat 2**: each visitor's cards.
   - **Seat 3 (agent)**: the agent's cards.
3. Click **Save zones**.

Leave room in each seat zone for the turn marker, in front of the cards.

## 8. Test card detection

This needs the card model in `models/cards_openvino_model` (see [Next steps](#next-steps)).

1. Install the detector libraries, once:

   ```bash
   .venv/bin/pip install -e ".[vision]"
   ```

2. Restart the booth (step 5).
3. Open <http://localhost:8000/detect> and click **Load detectors**. Expected: **Cards: ok**.
4. Hold cards in a seat zone. Each card shows on the picture with its name and confidence, and under **What the game reads** for that seat.

Cards the model is unsure of are listed in grey as ignored. Lower the **Confidence threshold** slider to see whether they count.

## The booth's pages

| Screen | Address |
|---|---|
| TV | `http://<booth-pc>:8000/` |
| Dealer screen | `http://<booth-pc>:8000/dealer` |
| Camera view | `http://<booth-pc>:8000/camera` |
| Table setup | `http://<booth-pc>:8000/setup` |
| Detection test | `http://<booth-pc>:8000/detect` |
| Train the models | `http://<booth-pc>:8000/train` |

Replace `<booth-pc>` with the computer's IP address. All devices must be on the same network.

## If something goes wrong

| Problem | Fix |
|---|---|
| `command not found: uvicorn` or `pytest` | Activate the environment again: `source .venv/bin/activate` |
| **Cards: error: ... ultralytics is not installed** | The booth is running with another Python. Start it with `.venv/bin/uvicorn` (step 5). If the error stays, run step 8.1. |
| The setup page shows no picture | Wait a few seconds. If it stays empty, another app is using the camera, or the wrong camera is selected. Close the other app, or set `vision.camera.source` in `config.yaml` to `1`, then restart the booth. |
| **Suggest zones** says no felt was found | Point the camera so the green felt fills most of the picture, and turn on more light. |
| Other devices cannot open the pages | Use the computer's IP address, not `localhost`, and check the firewall allows port 8000. |

## 9. Teach the models your cards and turn marker

Do this at the booth, with its table, light, and camera position. Open <http://localhost:8000/train>.

**Cards** (about 20 minutes for the deck)

1. Pick a card in the grid.
2. Hold only that card in front of the camera.
3. Click **Record 30 photos**, and move and tilt the card slowly until it stops.
4. Repeat for every card. The number under each card turns green at 30.

The current card model finds the card's corners, and the photos are saved with the card you picked. Frames with no card, or with more than one, are skipped.

**Turn marker**

1. Open the **Turn marker** tab. Clear the table and click **Photograph empty table**.
2. Put the marker on the table, in front of a seat or the dealer.
3. Check that it has a green box, and click **Save photo**.
4. Move the marker and save again, 30 times.

**Train**

Click **Train cards** or **Train marker**. Training takes 10 to 30 minutes, and the log shows its progress. When it finishes, click **Use the new model**, and check it on <http://localhost:8000/detect>.

- The new model is installed in `models/`, and the previous one is kept as `models/cards.previous.pt` or `models/marker.previous.pt`.
- Marker training starts from a small pretrained model, `yolo11n.pt`, which Ultralytics downloads once.
- After marker training, `config.yaml` points `vision.marker_model` at the new model. Restart the booth to use the marker.

## Next steps

Playing with real cards needs two detectors: one for cards, and one for the turn marker. See **Set up the camera** in [README.md](README.md). Once they are installed, open <http://localhost:8000/detect>, click **Load detectors**, put cards in the zones and the marker in front of a seat, and check that each seat shows the right cards and the marker's seat.
