# Install the blackjack booth

This guide runs the booth in a container on one computer, plays a simulated game, and marks the table for the camera. You need about 10 minutes, plus a few minutes for the first build.

You need:

- Docker, with Docker Compose. On macOS and Windows, install Docker Desktop and start it.
- This folder, `agent-blackjack-booth`.
- A camera above the table. See [Cameras and the container](#cameras-and-the-container): on macOS and Windows the camera must be a network stream.

The container holds the table side of the booth: the table state, the TV and dealer screens, the camera and detection, and the simulated table. The agent runs elsewhere, and the booth reaches it with `AGENT_URL` (step 10). Until then, the booth plays the agent's math itself.

## 1. Build and start the booth

```bash
cd agent-blackjack-booth
docker compose up --build -d
```

The first build downloads about 2.5 GB and takes a few minutes. Later starts take seconds.

## 2. Check that it is running

```bash
docker compose ps
```

Expected: the `booth` service shows `healthy` after about 30 seconds. To see its log, run `docker compose logs -f booth`.

## 3. Find the booth's files

The booth keeps its files in the `booth-data` folder, next to `docker-compose.yml`:

| File | What it is |
|---|---|
| `booth-data/config.yaml` | The settings. Created from `config.example.yaml` on the first start. |
| `booth-data/zones.yaml` | The camera zones, saved by the setup page (step 7) |
| `booth-data/models/` | The detectors. The card model (`cards_openvino_model`, and `cards.pt` for training) is added on the first start; `marker_openvino_model` appears once you train the marker. |
| `booth-data/datasets/` | Training photos from the `/train` page |

After you edit `config.yaml`, restart the booth:

```bash
docker compose restart
```

## 4. Stop the booth

```bash
docker compose down
```

The files in `booth-data` stay.

## 5. Run the tests (optional)

The tests need Python 3.10 or newer on the computer, not the container:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

Expected: `49 passed`.

## 6. Watch a simulated game

Open <http://localhost:8000/>. A simulated dealer and two simulated visitors play against the agent. Rounds start on their own.

## 7. Mark the table

This needs the camera (see [Cameras and the container](#cameras-and-the-container)). Open <http://localhost:8000/setup>. You see the camera picture.

1. Click **Suggest zones**. The page finds the green felt and draws a dealer zone and one zone per seat.
2. Drag each zone's corners until it covers the right spot:
   - **Dealer**: where the dealer's cards go.
   - **Seat 1**, **Seat 2**: each visitor's cards.
   - **Seat 3 (agent)**: the agent's cards.
3. Click **Save zones**.

Leave room in each seat zone for the turn marker, in front of the cards.

## 8. Test card detection

The card model and the detector libraries come with the container. The build downloads the model from Hugging Face ([shrimantasatpati/yolov11_playing_cards_detection](https://huggingface.co/shrimantasatpati/yolov11_playing_cards_detection), MIT license), and the first start copies it to `booth-data/models/`.

1. Open <http://localhost:8000/detect> and click **Load detectors**. Expected: **Cards: ok**.
2. Hold cards in a seat zone. Each card shows on the picture with its name and confidence, and under **What the game reads** for that seat.

Cards the model is unsure of are listed in grey as ignored. Lower the **Confidence threshold** slider to see whether they count.

## Cameras and the container

| Computer | How the container gets the camera |
|---|---|
| Linux | Pass the USB camera through: `docker compose -f docker-compose.yml -f docker-compose.camera.yml up -d`. For a camera other than `/dev/video0`, put `CAMERA_DEVICE=/dev/video2` (for example) in front of the command. Keep `vision.camera.source: 0`. |
| macOS or Windows | Docker Desktop cannot pass a USB camera to a container. Use a camera that streams over the network (an IP camera, or a stream from the computer's camera), and set `vision.camera.source` to its address, for example `rtsp://192.168.1.50:554/stream`. |

To rehearse without a camera, copy a video of the table into `booth-data`, and set `vision.camera.source: /data/table.mp4`. The video loops.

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
| `command not found: pytest` | Activate the environment again: `source .venv/bin/activate` |
| `docker compose` reports `Cannot connect to the Docker daemon` | Start Docker Desktop, or the Docker service on Linux, and run the command again. |
| The booth is not `healthy` | Read the log: `docker compose logs booth`. A typing error in `booth-data/config.yaml` stops the booth from starting. |
| The setup page shows no picture | Wait a few seconds. If it stays empty, the container cannot reach the camera: see [Cameras and the container](#cameras-and-the-container). |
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

- Training runs inside the container, on the CPU. Card training starts from `booth-data/models/cards.pt`.
- The new model is installed in `booth-data/models/`, and the previous one is kept as `cards.previous.pt` or `marker.previous.pt`.
- Marker training starts from a small pretrained model, `yolo11n.pt`, which Ultralytics downloads once.
- After marker training, `booth-data/config.yaml` points `vision.marker_model` at the new model. Restart the booth (`docker compose restart`) to use the marker.

## 10. Connect the agent

The agent runs outside this container, for example on Agent Toolkit (see **Deploy the agent to Agent Toolkit** in [README.md](README.md)). Start the booth with its address:

```bash
AGENT_URL=https://api.example.com/blackjack-agent AGENT_TOKEN=<token> docker compose up -d
```

Or put both in a `.env` file next to `docker-compose.yml`:

```
AGENT_URL=https://api.example.com/blackjack-agent
AGENT_TOKEN=<token>
```

If the agent cannot be reached, the booth plays the agent's math for that decision, and the round review on the TV shows `agent service unavailable`.

## Next steps

Playing with real cards needs two detectors: one for cards, which comes with the container, and one for the turn marker, which you train on `/train`. See **Set up the camera** in [README.md](README.md). Once they are installed, open <http://localhost:8000/detect>, click **Load detectors**, put cards in the zones and the marker in front of a seat, and check that each seat shows the right cards and the marker's seat.
