# Set up the real table

The booth reads every card from an overhead camera, so before visitors play, the camera needs zones for each seat and detectors that know your deck and your turn marker. Do this at the booth, with its table, light, and camera position. The deck scan takes about 10 minutes at the table; training then runs on the booth PC on its own, 30 to 60 minutes at full speed.

Before you start:

- The booth runs on the booth PC and is connected to the agent: [deploy/eks/README.md](../deploy/eks/README.md), step 2.
- A camera is above the table and the container gets its picture: [Cameras and the container](#cameras-and-the-container).
- The pages below open on the booth PC at `http://localhost:8000`, or from another device at `http://<booth-pc>:8000`.

Until the camera gives a picture and the card model is ready, the booth starts on the simulated table, and the `/play` header says why.

## 1. Mark the table

Open <http://localhost:8000/train?tab=zones> (the **Zones** tab of `/train`). You see the camera picture.

1. Click **Suggest zones**. The page finds the green felt and draws a dealer zone and one zone per seat.
2. Drag each zone's corners until it covers its spot:
   - **Dealer**: where the dealer's cards go.
   - **Seat 1**, **Seat 2**: each visitor's cards.
   - **Seat 3 (agent)**: the agent's cards.
3. Leave room in Ace's seat zone for the turn marker, in front of the cards.
4. Click **Save zones**.

How the turn marker is read:

- It is only put on Ace's spot, to ask for Ace's call. It calls Ace inside Ace's zone, or anywhere Ace's zone is the nearest zone, up to `vision.agent_marker_reach` (0.3 of the frame width) away.
- Keep it off the table, or nearer another zone, when it is not Ace's turn.
- For the other zones it does not need to be inside a zone: next to one, it counts for the nearest seat or the dealer within `vision.marker_reach` (0.06, about a card's width, as a fraction of the frame width). Farther from every zone, it counts for nobody.

## 2. Test card detection

The card model and the detector libraries come with the container. The build downloads the model from Hugging Face ([shrimantasatpati/yolov11_playing_cards_detection](https://huggingface.co/shrimantasatpati/yolov11_playing_cards_detection), MIT license), and the first start copies it to `booth-data/models/`.

1. Open <http://localhost:8000/train?tab=test> (the **Test detection** tab of `/train`).
2. Click **Load detectors**. Expected: **Cards: ok**, and **Camera: ok** with the picture size, for example `1920×1080`. `640×480` means the camera does not give a larger picture, and overlapped cards are hard to read.
3. Hold cards in a seat zone, overlapped the way the dealer deals them. Expected: each card shows on the picture with its name and confidence, and under **What the game reads** for that seat.

What you see:

- The booth reads each zone on its own, at the camera's full resolution, so every card in a hand keeps enough pixels to be read. Cards outside the zones are not read.
- Cards the model is unsure of are listed in grey as ignored. Lower the **Card confidence** slider to see whether they count; keep it near 0.5, because lower lets misreads in.
- The turn marker has its own slider, **Marker confidence** (default 0.25). Marker not seen: lower it. More than one marker (the **Turn marker** line says how many): raise it. Teaching the marker more photos (step 4) fixes both for good.
- Both sliders reset when the booth restarts. To keep a value, set `vision.confidence` or `vision.marker_confidence` in `booth-data/config.yaml`.

## 3. Teach the detectors your deck

Open <http://localhost:8000/train>. Every training step ends with two buttons, **Train while playing** and **Train at full speed (don't play)**: see [Train](#train-the-two-buttons).

### Whole deck: the quickest way to a model for your deck

Photograph each card once, flat, and let the booth make the training photos. About 10 minutes at the table, then the computer works on its own.

1. Open the **Whole deck** tab.
2. Take every card off the table and click **Photograph the empty table**. Keep the camera and the light as they will be at the booth.
3. Lay 6 to 8 cards **face up, flat, apart** (not touching) and click **Find the cards**. Each card is cut out and shown with the name the current model guesses.
4. If a name is wrong, tap **change** under it, then tap its right name in the grid. A card it couldn't name says **Which card?**: name it the same way.
5. Click **Save these cards**, pick them up, and lay the next ones. The page lists the cards still to scan.
6. When all 52 are scanned (40 or more works), click **Generate training photos**. A few minutes: the booth deals your scanned cards into about 1,200 overlapped hands on the photo of your own table (half staggered, half in an abanico fanned around a point near the bottom), in every zone, with the light, blur and angle varied, and labels every visible corner exactly.
7. Under **Training and its log**, click **Train cards while playing** or **at full speed (don't play)**: about 30 to 60 minutes on the booth PC at full speed, from the current card model.
8. Click **Use the new model**, and check it on the **Test detection** tab (step 2).

Scanning away from the booth: you can scan the cards anywhere (at home, on any surface: each card is cut out and straightened), and do the rest at the booth:

1. On the booth's table, click **Retake the empty-table photo** under the Deck (fast) buttons. It's there at every step once a photo exists, except while you're naming found cards or photos are being generated.
2. Lay 6 to 8 cards and click **Find the cards** once, so it measures their size there (a new empty-table photo forgets the old size).
3. Draw the zones on the **Zones** tab (step 1).
4. Generate the training photos.

A dark surface, like the booth's green mat, makes white cards easiest to find.

Generating again replaces the generated photos (`synth_*`) and keeps your own. Real photos from the **Real hands** tab are trained together with the generated ones, so a few of them help with what your camera does that a generated photo can't.

**Changing to a different deck:**

1. Click **Start over with a new deck**. It deletes the scanned cards and their generated photos, and the next card training starts from the model that came with the booth instead of from the old deck (the trained one is kept as `cards.replaced-<time>.pt`). The empty-table photo stays.
2. To remove the **Some cards** and **Real hands** tab photos too, tick **also delete the Some cards and Real hands tab photos**.

The booth keeps the current card model until you train and click **Use the new model**.

### Some cards: add a card

The same scan as Whole deck, for a few cards: use it when cards are missing or keep being misread. Like the Turn marker tab, it guides you one step at a time, through **Train cards** and **Use the new model**.

1. Photograph the empty table, on this tab or on Whole deck, if it isn't already.
2. Pick the card in the grid. A green 1 means it is scanned already; scanning it again replaces it.
3. Lay only that card on the table, face up, flat. The picture shows what the scan sees: a green outline around the card when it is found, or a red box with the reason (too small, too big, not card-shaped, two cards touching). The top line says how many cards it sees.
4. When the card has a green outline, click **Scan this card**. The scan finds a card by what changed since the empty-table photo, and, when that finds nothing (the light or the camera changed since the photo), by the card's white face against the darker table.
5. Click **Generate training photos**.
6. Click **Train while playing** or **Train at full speed (don't play)**: the whole deck, 30 to 60 minutes at full speed.

### A few cards wrong: fix just those

Use the steps at the bottom of the **Some cards** tab, **Fix just those**. Retraining needs new photos of the cards, so the box asks for them first. It needs a card model trained on the whole deck once.

1. Tap every card the booth reads wrong in the grid under the steps, then click **Done picking**.
2. Lay the picked cards on the empty table, face up, flat and apart, under the booth's light. Up to 8 fit at once; lay the rest after saving. Use the physical cards the booth will play with.
3. Click **Find the cards**. Each card found is named after the model's guess when that guess is one of the picked cards.
4. A card it couldn't name says **Which card?**: tap it and pick its name. **change** fixes a wrong one; **Don't save this one** leaves it out.
5. Click **Save**. The new photos replace the old ones. The step is done when every picked card has a new photo.
6. Click **Train while playing** or **Train at full speed (don't play)**. It makes about 300 hands (100 more for each extra card) that each include at least one of them, adds about 300 of your existing card photos so the rest of the deck isn't forgotten, and trains for 15 epochs from the current card model: about 10 minutes on the booth PC at full speed for one card, a few more for each extra card.
7. Click **Use the new model** and check those cards on the **Test detection** tab.

From a terminal, after the new photos: `.venv/bin/python -m booth.training.train cards --fix 7H,QS,10C`.

### Real hands: overlapped cards from real photos

Whole deck and Some cards already generate overlapped hands, so you rarely need this tab. It builds real photos of overlapped hands, one step at a time.

1. Clear a seat zone and click **Start a hand**.
2. It names a card to lay, the one in the fewest hands so far. Lay it in the zone, overlapping the cards already there, with its corner (rank and suit) showing.
3. When it says **✓ I can see the new card**, click **Add**.
4. Repeat for 2 to 4 cards, then click **Finish this hand**.
5. Pick the cards up, and start the next hand in another seat.

Build mostly 2-card and 3-card hands, like a game: a hand built to 3 cards saves photos with 1, 2, and 3 cards.

- In the picture, cards already in the hand are boxed in blue with their names, and the new card in green.
- The progress line counts the hands built and the cards in 5 or more hands. At about 40 of 52, train cards.
- To lay a different card, open **Pick a different card**.
- If a card is never seen, scan it on the **Some cards** tab first.
- The photos go with the card photos, so **Train cards** uses them.

## 4. Teach the detectors your turn marker

One photo of the marker is enough: the booth makes the training photos from it. The **Turn marker** tab guides you one step at a time: the current step's button is the only one active, done steps show ✓ with **redo**, and later steps are greyed out until their turn. The steps go all the way to **Use the new model**.

1. Open the **Turn marker** tab.
2. Clear the table and click **Photograph empty table**.
3. Put the marker on Ace's spot and **click the marker in the camera picture**. Other things on the table can stay: only the change under your click is cut out. The page shows the marker it cut out.
4. Click **Generate training photos**: about 300, a minute or two. The booth pastes your marker on the empty-table photo, in and around every seat's zone evenly (so moving Ace with **Ace plays** on `/play` needs no new training), turned and scaled a little, in different light, with scanned cards around it (if the deck is scanned on Whole deck), and some photos with no marker at all, so the model also learns what is not a marker.
5. Under **Training and its log**, click **Train marker while playing** or **at full speed (don't play)**.
6. Click **Use the new model**.
7. Run `./booth.sh restart` to use the marker. After marker training, `booth-data/config.yaml` points `vision.marker_model` at the new model.

**Changing to a different marker object:** click **Start over with a new marker** first. It deletes the marker scan and every marker photo, and the next training starts fresh instead of from the old marker. The booth keeps the current marker model until you train the new one and click **Use the new model**.

### Train: the two buttons

| Button | What it does | Use it when |
|---|---|---|
| **Train while playing** | Trains at the lowest CPU priority, on half the cores, with one data loader. The camera and `/play` keep their speed; training takes longer | The booth is in use |
| **Train at full speed (don't play)** | Trains on every core. Fastest, but the camera reads cards more slowly meanwhile | Nobody is playing |

- At full speed, training the marker takes a few minutes (10 epochs) and the cards take 30 to 60 minutes. The log shows the progress and the mode. If the marker still reads badly on **Test detection**, train it longer: `./booth.sh run python -m booth.training.train marker --epochs 30`.
- **Stop training** (under **Training and its log**, or in the step while it runs) ends a training started by mistake. Nothing is installed, so the booth keeps its current model, and a stopped photo generation deletes the photos it made so far.
- When it finishes, click **Use the new model**, and check it on the **Test detection** tab.
- Training runs inside the container, on the CPU. Card training starts from `booth-data/models/cards.pt`.
- The new model is installed in `booth-data/models/`, and the previous one is kept as `cards.previous.pt` or `marker.previous.pt`.
- The first marker training starts from a small pretrained model, `yolo11n.pt`, which Ultralytics downloads once. Later ones start from `booth-data/models/marker.pt`, unless **Start over with a new marker** moved it aside (as `marker.replaced-<time>.pt`).

## 5. Play on the real table

1. Run `./booth.sh restart`. The booth starts on the real table; **Simulation** in the `/play` header switches to the simulated table and back.
2. Open <http://localhost:8000/train?tab=test> and click **Load detectors**.
3. Put cards in the zones and the marker on Ace's spot.

Expected: each seat shows the right cards, and the marker shows on Ace's seat. `./booth.sh check` then reports `ok` for the real table: [booth-day.md](booth-day.md).

## Count the booth's numbers

Open <http://localhost:8000/report>. It counts every finished round on the real table: how many people played, how their hands did against Ace, Ace against the dealer, and the agent's calls (hard spots, which model wrote the line, time per call). It refreshes every 10 seconds.

- **Before the booth opens**, after testing, click **Start over**. The numbers so far move to `booth-data/stats/archive/<date-time>/` and the report counts from zero.
- **People who played** is an estimate: a new person is counted when a seat's name changes, or when a seat plays again after sitting out a round or after 5 minutes. Renaming the seat on `/play` when someone sits down makes it exact.
- **+1 stopped by** counts someone who talks with you but doesn't play.
- **The router** shows what the gateway's router did with the turns a model answered: **Routine turns on the small model** (qwen3-4b) and **Hard spots on the bigger model**. If you change models, set the small model's name in `booth-data/config.yaml`, `report.small_model`.
- **Copy summary** copies one line with the totals, for an email or a report.
- Rounds on the simulated table only count when **Include the simulated table** is ticked.

## Cameras and the container

| Computer | How the container gets the camera |
|---|---|
| Linux | `./booth.sh start` passes the first USB camera (`/dev/video0`, usually) to the container. To use another one: `CAMERA_DEVICE=/dev/video2 ./booth.sh restart`. Keep `vision.camera.source: 0`. |
| macOS or Windows | Docker Desktop cannot pass a USB camera to a container. Use a camera that streams over the network (an IP camera, or a stream from the computer's camera), and set `vision.camera.source` to its address, for example `rtsp://192.168.1.50:554/stream`. |

To rehearse without a camera, copy a video of the table into `booth-data`, and set `vision.camera.source: /data/table.mp4`. The video loops.

## The booth's files

The booth keeps its files in the `booth-data` folder, next to `booth.sh`. They stay when the booth stops or is updated.

| File | What it is |
|---|---|
| `booth-data/config.yaml` | The settings ([all of them](reference.md#configuration)). Created from `container/config.example.yaml` on the first start. |
| `booth-data/zones.yaml` | The camera zones, saved by the **Zones** tab of `/train` (step 1) |
| `booth-data/models/` | The detectors. The card model (`cards_openvino_model`, and `cards.pt` for training) is added on the first start; `marker_openvino_model` appears once you train the marker. |
| `booth-data/datasets/` | Training photos from the `/train` page |
| `booth-data/stats/` | One line per finished round, for the `/report` page. **Start over** on `/report` moves them to `stats/archive/`. |

## If something goes wrong

| Problem | Fix |
|---|---|
| The **Zones** tab shows no picture | Wait a few seconds. If it stays empty, the container cannot reach the camera: see [Cameras and the container](#cameras-and-the-container). |
| **Suggest zones** says no felt was found | Point the camera so the green felt fills most of the picture, and turn on more light. |
| **Camera: ok** shows `640×480` | The camera does not give a larger picture, and overlapped cards are hard to read. Use a camera that gives `1920×1080`. |
| Cards in a zone show in grey as ignored | Teach those cards (step 3, **A few cards wrong**), or lower **Card confidence** a little. |
| The marker isn't seen, or more than one shows | Lower or raise **Marker confidence**, or teach the marker more photos (step 4). |
| The booth is not `healthy` | Read the log: `./booth.sh logs`. A typing error in `booth-data/config.yaml` stops the booth from starting. |
| Other devices cannot open the pages | Use the booth PC's IP address, not `localhost`, and check the firewall allows port 8000. |
