# Install the blackjack booth

This guide runs the booth in a container on one computer, plays a simulated game, and sets up the real table: the camera's zones and the detectors. You need about 10 minutes, plus a few minutes for the first build.

You need:

- Docker, with Docker Compose. On macOS and Windows, install Docker Desktop and start it.
- This folder, `agent-blackjack-booth`.
- A camera above the table. See [Cameras and the container](#cameras-and-the-container): on macOS and Windows the camera must be a network stream.

The container holds the table side of the booth: the table state, the game screen, the camera and detection, and the simulated table. The agent runs elsewhere, and the booth reaches it with `AGENT_URL` (step 9). Until then, the booth plays the agent's math itself.

## 1. Start the booth

```bash
cd agent-blackjack-booth
./booth.sh start
```

The first start builds the container: it downloads about 2.5 GB and takes a few minutes. Later starts take seconds. On Linux, a USB camera is found and passed to the container on its own; the script prints which one.

## 2. Use the booth

| To | Run |
|---|---|
| Start | `./booth.sh start` |
| Stop | `./booth.sh stop` |
| Restart, after editing `booth-data/config.yaml` or plugging in the camera | `./booth.sh restart` |
| Open the game, LiteLLM, and Langfuse in one browser window (start and restart do it on Ubuntu) | `./booth.sh screens` |
| Get the latest version | `./booth.sh update` |
| See the log | `./booth.sh logs` |
| Check it is running | `./booth.sh status` (shows `healthy` after about 30 seconds) |

## 3. Find the booth's files

The booth keeps its files in the `booth-data` folder, next to `booth.sh`:

| File | What it is |
|---|---|
| `booth-data/config.yaml` | The settings. Created from `config.example.yaml` on the first start. |
| `booth-data/zones.yaml` | The camera zones, saved by the **Zones** tab of `/train` (step 6) |
| `booth-data/models/` | The detectors. The card model (`cards_openvino_model`, and `cards.pt` for training) is added on the first start; `marker_openvino_model` appears once you train the marker. |
| `booth-data/datasets/` | Training photos from the `/train` page |
| `booth-data/stats/` | One line per finished round, for the `/report` page. **Start over** on `/report` moves them to `stats/archive/`. |

They stay when the booth stops or is updated.

## 4. Run the tests (optional)

The tests need Python 3.10 or newer on the computer, not the container:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

Expected: the last line reports tests `passed` and none `failed`.

## 5. Watch a simulated game

The booth plays on the real table. Until the camera gives a picture and the card model is ready, it starts on the simulated table, and the `/play` header says why.

Open <http://localhost:8000/play>, the page for the booth's TV. The simulated game runs on its own, with no one pressing anything: the simulated dealer deals and plays the visitors, the agent decides on Ace's turn on the agent platform, its call appears in large letters (for example **Ace: One more. I need a card.**), and the dealer carries it out and goes on, round after round. **Pause** in the header stops it, and clicking it again resumes.

The page also has:

- **Scoreboard**: each player's score (every hand's points against the dealer, added up: win +1, blackjack +1.5, leave −0.5, lose −1, count play +0.5), and each visitor's wins and ties against the agent. A star marks the leader. **Reset scores** starts again from zero. The last row, **Dealer (today)**, counts every hand the dealer won and tied today, and its score; it is kept across restarts and **Reset scores**, and **Start over** on `/report` clears it.
- **Restart round**: when the screen and the table disagree (for example, a card stuck on the screen), it clears the round's cards and you deal again. The cards go back to the count, the round number stays, and nothing is scored. During the deal you rarely need it: a card taken off the table before play starts leaves the screen on its own.
- **Players**: visitor names. Edit them and click **Save names**. The agent's name is set in `booth-data/config.yaml`.
- **Agent platform**: the agent's pod and node, who made the last call and how long it took, the model the gateway's router picked and its time, and the guardrails that checked the request. **Check agent** asks the service's `/healthz`.
- **Simulation** in the header turns the simulated table on and off. With simulation off, the page shows the real table: the cards the overhead camera reads, and Ace's call, which the dealer carries out. Click it again to go back to the simulated table. The switch refuses camera mode, and says why, when there is no camera picture or the card model is not ready.
- **Pause** and **Resume** in the header, in simulation only.

The real table and the simulated one each keep their own names and scores until the booth restarts.

## 6. Mark the table

This needs the camera (see [Cameras and the container](#cameras-and-the-container)). Open <http://localhost:8000/train?tab=zones> (the **Zones** tab of `/train`). You see the camera picture.

1. Click **Suggest zones**. The page finds the green felt and draws a dealer zone and one zone per seat.
2. Drag each zone's corners until it covers the right spot:
   - **Dealer**: where the dealer's cards go.
   - **Seat 1**, **Seat 2**: each visitor's cards.
   - **Seat 3 (agent)**: the agent's cards.
3. Click **Save zones**.

Leave room in Ace's seat zone for the turn marker, in front of the cards: the marker is only put on Ace's spot, to ask for Ace's call. It calls Ace when it is inside Ace's zone, or anywhere Ace's zone is the nearest zone, up to `vision.agent_marker_reach` (0.3 of the frame width) away. Keep the marker off the table, or nearer another zone, when it is not Ace's turn. For the other zones, the marker does not need to be inside a zone: next to one, it counts for the nearest seat or the dealer within `vision.marker_reach` (0.06, about a card's width, as a fraction of the frame width). Farther from every zone, it counts for nobody.

## 7. Test card detection

The card model and the detector libraries come with the container. The build downloads the model from Hugging Face ([shrimantasatpati/yolov11_playing_cards_detection](https://huggingface.co/shrimantasatpati/yolov11_playing_cards_detection), MIT license), and the first start copies it to `booth-data/models/`.

1. Open <http://localhost:8000/train?tab=test> (the **Test detection** tab of `/train`) and click **Load detectors**. Expected: **Cards: ok**, and **Camera: ok** with the picture size, for example `1920×1080`. If it shows `640×480`, the camera does not give a larger picture, and overlapped cards are hard to read.
2. Hold cards in a seat zone, overlapped the way the dealer deals them. Each card shows on the picture with its name and confidence, and under **What the game reads** for that seat.

The booth reads each zone on its own, at the camera's full resolution, so every card in a hand keeps enough pixels to be read. Cards outside the zones are not read. Cards the model is unsure of are listed in grey as ignored. Lower the **Card confidence** slider to see whether they count; keep it near 0.5, because lower lets misreads in. The turn marker has its own slider, **Marker confidence** (default 0.25). If the marker isn't seen, lower it; if more than one marker shows up (the **Turn marker** line says how many), raise it. Teaching the marker more photos on `/train` fixes both for good. Both sliders reset when the booth restarts; to keep a value, set `vision.confidence` or `vision.marker_confidence` in `booth-data/config.yaml`.

## 8. Teach the models your cards and turn marker

Do this at the booth, with its table, light, and camera position. Open <http://localhost:8000/train>.

**Whole deck: the quickest way to a model for your deck**

Photograph each card once, flat, and let the booth make the training photos. About 10 minutes at the table, then the computer works on its own.

1. Open the **Whole deck** tab. Take every card off the table and click **Photograph the empty table**. Keep the camera and the light as they will be at the booth.
2. Lay 6 to 8 cards **face up, flat, apart** (not touching) and click **Find the cards**. Each card is cut out and shown with the name the current model guesses; if one is wrong, tap **change** under it, then tap its right name in the grid; a card it couldn't name says **Which card?**. Click **Save these cards**, pick them up, and lay the next ones. The page lists the cards still to scan.
3. When all 52 are scanned (40 or more works), click **Generate training photos**. The booth deals your scanned cards into about 1,200 overlapped hands on the photo of your own table (half staggered, half in an abanico fanned around a point near the bottom), in every zone, with the light, blur and angle varied, and labels every visible corner exactly. A few minutes.
4. Click **Train cards while playing** or **at full speed (don't play)** under **Training and its log** (see **Train** below): about 30 to 60 minutes on the booth PC at full speed, from the current card model. Then **Use the new model**, and check it on the **Test detection** tab.

You can scan the cards anywhere (at home, on any surface: each card is cut out and straightened), and do the rest at the booth: retake the empty-table photo on the booth's table, lay 6 to 8 cards and click **Find the cards** once so it measures their size there (a new empty-table photo forgets the old size), draw the zones on the **Zones** tab, then generate. A dark surface, like the booth's green mat, makes white cards easiest to find.

Generating again replaces the generated photos (`synth_*`) and keeps your own. Real photos from the **Real hands** tab are trained together with the generated ones, so a few of them help with what your camera does that a generated photo can't.

Changing to a different deck? Click **Start over with a new deck** first. It deletes the scanned cards and their generated photos, and the next card training starts from the model that came with the booth instead of from the old deck (the trained one is kept as `cards.replaced-<time>.pt`). The empty-table photo stays. Tick **also delete the Some cards and Real hands tab photos** to remove those too. The booth keeps the current card model until you train and click **Use the new model**.

**Some cards** (to add a card, or fix a few)

The same scan as Whole deck, for a few cards: use it when cards are missing or keep being misread. Like the Turn marker tab, it guides you one step at a time, through **Train cards** and **Use the new model**.

To add a card:

1. The empty table must be photographed (on this tab or on Whole deck).
2. Pick the card in the grid. A green 1 means it is scanned already; scanning it again replaces it.
3. Lay only that card on the table, face up, flat. The picture shows what the scan sees: a green outline around the card when it is found, or a red box with the reason (too small, too big, not card-shaped, two cards touching), and the top line says how many cards it sees. When the card has a green outline, click **Scan this card**. The scan finds a card by what changed since the empty-table photo, and, when that finds nothing (the light or the camera changed since the photo), by the card's white face against the darker table.
4. Click **Generate training photos**, then **Train while playing** or **Train at full speed (don't play)** (the whole deck, 30 to 60 minutes at full speed).

**A few cards wrong?** Use the steps at the bottom, **Fix just those**. Retraining needs new photos of the cards, so the box asks for them first:

1. Tap every card the booth reads wrong in the grid under the steps, then click **Done picking**.
2. Lay the picked cards on the empty table, face up, flat and apart, under the booth's light, and click **Find the cards**. Up to 8 fit at once; lay the rest after saving. Use the physical cards the booth will play with. Each card found is named after the model's guess when that guess is one of the picked cards; a card it couldn't name says **Which card?**: tap it and pick its name (**change** fixes a wrong one, **Don't save this one** leaves it out), then click **Save**. The new photos replace the old ones. The step is done when every picked card has a new photo.
3. Click **Train while playing** or **Train at full speed (don't play)** to retrain just these cards. It makes about 300 hands (100 more for each extra card) that each include at least one of them, adds about 300 of your existing card photos so the rest of the deck isn't forgotten, and trains for 15 epochs from the current card model: about 10 minutes on the booth PC at full speed for one card, a few more for each extra card.
4. Click **Use the new model** and check those cards on the **Test detection** tab.

It needs a card model trained on the whole deck once. From a terminal, after the new photos: `.venv/bin/python -m booth.training.train cards --fix 7H,QS,10C`.

**Real hands** (overlapped cards from real photos)

Whole deck and Some cards already generate overlapped hands, so you rarely need this tab. It builds real photos of overlapped hands, one step at a time:

1. Clear a seat zone and click **Start a hand**.
2. It names a card to lay, the one in the fewest hands so far. Lay it in the zone, overlapping the cards already there, with its corner (rank and suit) showing. When it says **✓ I can see the new card**, click **Add**.
3. Repeat for 2 to 4 cards, then click **Finish this hand**, pick the cards up, and start the next hand in another seat.

Mostly 2-card and 3-card hands, like a game: a hand built to 3 cards saves photos with 1, 2, and 3 cards. In the picture, cards already in the hand are boxed in blue with their names, and the new card in green. The progress line counts the hands built and the cards in 5 or more hands; at about 40 of 52, train cards. To lay a different card, open **Pick a different card**. If a card is never seen, scan it on the **Some cards** tab first. The photos go with the card photos, so **Train cards** uses them.

**Turn marker**

One photo of the marker is enough: the booth makes the training photos from it. The tab guides you one step at a time: the current step's button is the only one active, done steps show ✓ with **redo**, and later steps are greyed out until their turn. The steps go all the way to **Use the new model**.

1. Open the **Turn marker** tab. Clear the table and click **Photograph empty table**.
2. Put the marker on Ace's spot, with nothing else on the table, and click **Scan the marker**. The page shows the marker it cut out.
3. Click **Generate training photos** (about 300, a minute or two). The booth pastes your marker on the empty-table photo, in and around every seat's zone evenly (so moving Ace with **Ace plays** on `/play` needs no new training), turned and scaled a little, in different light, with scanned cards around it (if the deck is scanned on Whole deck), and some photos with no marker at all, so the model also learns what is not a marker.
4. Click **Train marker while playing** or **at full speed (don't play)** under **Training and its log**.


Changing to a different marker object? Click **Start over with a new marker** first. It deletes the marker scan and every marker photo, and the next training starts fresh instead of from the old marker. The booth keeps the current marker model until you train the new one and click **Use the new model**.

**Train**

Every training step has two buttons:

| Button | What it does | Use it when |
|---|---|---|
| **Train while playing** | Trains at the lowest CPU priority, on half the cores, with one data loader. The camera and `/play` keep their speed; training takes longer | The booth is in use |
| **Train at full speed (don't play)** | Trains on every core. Fastest, but the camera reads cards more slowly meanwhile | Nobody is playing |

Training takes 10 to 30 minutes at full speed, and the log shows its progress and the mode. Started one by mistake? **Stop training** (under **Training and its log**, or in the step while it runs) ends it. Nothing is installed, so the booth keeps its current model, and a stopped photo generation deletes the photos it made so far. When it finishes, click **Use the new model**, and check it on the **Test detection** tab.

- Training runs inside the container, on the CPU. Card training starts from `booth-data/models/cards.pt`.
- The new model is installed in `booth-data/models/`, and the previous one is kept as `cards.previous.pt` or `marker.previous.pt`.
- The first marker training starts from a small pretrained model, `yolo11n.pt`, which Ultralytics downloads once. Later ones start from `booth-data/models/marker.pt`, unless **Start over with a new marker** moved it aside (as `marker.replaced-<time>.pt`).
- After marker training, `booth-data/config.yaml` points `vision.marker_model` at the new model. Run `./booth.sh restart` to use the marker.

## 9. Connect the agent

The agent runs on Agent Toolkit, outside this container. Deploy it and connect the booth with [deploy/eks/README.md](deploy/eks/README.md); step 5 there runs `scripts/connect_agent.sh` on this computer. Until then, or when the agent cannot be reached, the booth plays the agent's math, and **Move chosen by** on `/play` says who chose the move.

Check it: open <http://localhost:8000/play> and click **Check agent** under **Agent platform**. Expected: **Up** and the time. After the agent's next turn, **Move chosen by** says **the model** (and whether it went against the math), and **Model** names the model that answered.

Once it is connected, `./booth.sh start` and `restart` on Ubuntu open one Chrome window with the game, LiteLLM, and Langfuse, and print the `platform-admin` login for LiteLLM and Langfuse; `./booth.sh login` prints it any time. The password comes from the agent's token, so there is nothing to type or remember.

## 10. Count the booth's numbers

Open <http://localhost:8000/report>. It counts every finished round on the real table: how many people played, how their hands did against Ace, Ace against the dealer, and the agent's calls (hard spots, which model wrote the line, time per call). It refreshes every 10 seconds.

- **Before the booth opens**, after testing, click **Start over**. The numbers so far move to `booth-data/stats/archive/<date-time>/` and the report counts from zero.
- **People who played** is an estimate: a new person is counted when a seat's name changes, or when a seat plays again after sitting out a round or after 5 minutes. Renaming the seat on `/play` when someone sits down makes it exact.
- Click **+1 stopped by** for someone who talks with you but doesn't play.
- **The router** shows what the gateway's router did with the turns a model answered: **Routine turns on the small model** (qwen3-4b) and **Hard spots on the bigger model**. Set the small model's name in `booth-data/config.yaml`, `report.small_model`, if you change models.
- **Copy summary** copies one line with the totals, for an email or a report.
- Rounds on the simulated table only count when **Include the simulated table** is ticked.

## Cameras and the container

| Computer | How the container gets the camera |
|---|---|
| Linux | `./booth.sh start` passes the first USB camera (`/dev/video0`, usually) to the container. To use another one: `CAMERA_DEVICE=/dev/video2 ./booth.sh restart`. Keep `vision.camera.source: 0`. |
| macOS or Windows | Docker Desktop cannot pass a USB camera to a container. Use a camera that streams over the network (an IP camera, or a stream from the computer's camera), and set `vision.camera.source` to its address, for example `rtsp://192.168.1.50:554/stream`. |

To rehearse without a camera, copy a video of the table into `booth-data`, and set `vision.camera.source: /data/table.mp4`. The video loops.

## The booth's pages

Open `http://<booth-pc>:8000`, with the computer's IP address, from any device on the same network. Every page is listed in [README.md](README.md#the-booths-pages).

## If something goes wrong

| Problem | Fix |
|---|---|
| `command not found: pytest` | Activate the environment again: `source .venv/bin/activate` |
| `Cannot connect to the Docker daemon` | Start Docker Desktop, or the Docker service on Linux (`sudo systemctl start docker`), and run the command again. |
| The booth is not `healthy` | Read the log: `./booth.sh logs`. A typing error in `booth-data/config.yaml` stops the booth from starting. |
| The **Zones** tab shows no picture | Wait a few seconds. If it stays empty, the container cannot reach the camera: see [Cameras and the container](#cameras-and-the-container). |
| **Suggest zones** says no felt was found | Point the camera so the green felt fills most of the picture, and turn on more light. |
| Other devices cannot open the pages | Use the computer's IP address, not `localhost`, and check the firewall allows port 8000. |

## Next steps

Once the card model and the marker model are installed (steps 7 and 8), run `./booth.sh restart`. The booth starts on the real table. On the **Test detection** tab of <http://localhost:8000/train?tab=test>, click **Load detectors**, put cards in the zones and the marker in front of Ace's seat, and check that each seat shows the right cards and the marker shows on Ace's seat.
