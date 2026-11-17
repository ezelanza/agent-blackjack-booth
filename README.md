# Beat the Agent: blackjack booth demo

A trade-show booth where visitors play blackjack with real cards next to an AI agent. The table has three seats: two visitors and the agent. Everyone plays against the house dealer, and there are no bets. The agent counts cards. Each round, a visitor beats the agent by finishing the round with a better result.

An overhead camera reads every card and a turn marker, so nobody types anything during play. The agent runs as a service on [Intel® Agent Toolkit](https://github.com/intel/enterprise-agent-toolkit) in the cloud: it calls its models through the toolkit's GenAI Gateway and Hybrid Router, and keeps its memory in the toolkit's Redis. Detection runs on OpenVINO™ on the booth PC.

## How a round works

1. The dealer deals one card face-up to each player, one face-up card to the dealer, and a second card to each player. There is no hole card. A seat that gets cards is in the round.
2. The dealer moves the turn marker to each player in order. Each player makes one of three calls:
   - **One more**: the dealer deals them a card. They can call again.
   - **Stay**: they keep their hand, and the dealer moves the marker on.
   - **Leave**: they give up the hand, and the dealer takes their cards away. Allowed on the first two cards only.
3. When the marker reaches the agent, the agent says its call on the TV and the dealer screen, and the dealer carries it out.
4. The dealer draws to 17 or more, following the dealer screen.
5. The dealer screen and the TV show who beat the agent. The TV also shows what the agent was thinking at each decision: the count, the math, and whether the count changed its play.
6. The dealer clears the cards. The next card dealt starts the next round.

### Scoring

Each hand scores against the dealer:

| Result | Points |
|---|---|
| Blackjack | 1.5 |
| Win | 1 |
| Push | 0 |
| Leave | −0.5 |
| Lose or bust | −1 |
| Count play (added to the result) | +0.5 |

A count play is a call that differs from basic strategy because of the true count, and matches the index play for that count. For example, staying on 12 against a 3 when the true count is +2 or higher, where basic strategy says one more. It earns the bonus whatever the hand's result, because it rewards the decision. The count is on the TV, so visitors can earn it too, and the TV marks each count play on the hand.

Without bets, counting cannot pay off through bet sizing, so the bonus is what makes it visible. In 4,632 simulated rounds the agent made a count play in about 1 round in 27. Against a visitor with perfect basic strategy, the rounds were even without the bonus, and the agent won about 2% more rounds with it. `rules.count_bonus: 0` turns it off.

Each round, every visitor's points are compared with the agent's. The visitor beats the agent, ties, or loses to it, and the TV keeps a running score for each seat. Leaving costs half a loss, so leaving a hand that will probably lose is a real decision.

## What the camera reads

A stay changes nothing on the table, so the dealer moves a turn marker (a puck) in front of the player who is acting. Everything else is inferred from the cards:

| Camera sees | The booth infers |
|---|---|
| The first card of the round | A new round; every seat dealt in plays it |
| A new card on a hand | One more |
| The marker moves to the next seat | Every hand before that seat stayed |
| The marker reaches the dealer | Every remaining hand stayed |
| A hand's two cards taken off the seat | That player left |
| A new dealer card | Dealer draw |
| No cards on the table | Round over |

The table logic is in `table.py`. A reading counts only after it appears in 7 of the last 10 frames, so a hand passing over the table does not register.

The deck is a single deck, so every card is unique. A card read twice before a shuffle, or in two places at once, is a misread, and the dealer screen says so. The dealer screen also reports a card dealt to the wrong hand, a dealer card that should not be drawn, and a hand taken away after one more (leaving is allowed only on the first two cards).

## Fairness

| Rule | Where it is enforced |
|---|---|
| Every card is public. | No hole card: the dealer's second card is drawn after the players finish (`rules.py`). The agent sees what every visitor sees, and never the order of the deck. |
| Counting cards is the agent's skill, not a hidden advantage. | The agent counts only the cards dealt since the shuffle (`agent/player.py`). The TV shows its count to everyone, and any player's count play earns the bonus (`table.py`). |
| The agent may not act out of turn. | The table asks the agent only when the marker is on its seat, and flags a card dealt to the agent before its call (`table.py`). |
| The agent may bluff in talk, not about the game. | The system prompt forbids claiming to know an unseen card (`agent/player.py`). |

## How the agent plays

The agent is built with [LangChain](https://python.langchain.com) (`agent/player.py`). On each of its turns it runs three tools and one model call:

| Step | LangChain piece | What it does |
|---|---|---|
| `count_cards` | tool | Hi-Lo running and true count from every card seen since the shuffle |
| `decide` | tool | Basic strategy, or the index play when the count changes the decision (`strategy.py`) |
| `visitor_notes` | tool | What the agent remembers about each visitor, from the toolkit's Redis |
| `talk` | chain: prompt, then `ChatOpenAI` on the toolkit's gateway | Ace's line of table talk, as JSON |

Each decision has two layers:

- **Math** (`strategy.py`): a Hi-Lo count of every card seen since the shuffle; basic strategy for these rules; when to leave (hard 14 to 16 against a 10, and hard 12 to 17 against an ace, on the first two cards); and index plays, where the true count changes the decision. For example, the agent stays on 16 against a 10 once the true count is 0 or higher, and leaves 15 against a 9 at +2.
- **LLM player** (`agent/player.py`): receives the table, the count, the call the math made, what it knows about each visitor, and its own recent rounds, and writes Ace's line of table talk. The TV shows the math's reason for each call after the round.

The math makes every call (one more, stay, or leave), because it is the optimal play. The model only speaks: it never changes the call.

To compare, **Who decides** on `/play` switches the call to the model alone. The model then gets the same table and count, but not the `decide` tool's answer, and returns its own call. The agent still runs `decide`, and the page counts the calls that went against the math in each mode. A call that is not legal falls back to the math.

If the model is unreachable, slower than the timeout, blocked by a guardrail, or returns no line, Ace says a stock line; the call is the same. If the booth cannot reach the agent service, the booth plays the math itself (`agent/remote.py`). Either way, a round never stalls.

The agent sits in the last seat by default (`table.agent_seat`). That seat acts last, so the agent has seen the most cards when it decides.

### What the agent remembers

The agent service keeps memory in the toolkit's Redis (`agent/memory.py`):

- **Visitor profiles**: rounds played, rounds that beat, tied, or lost to the agent, blackjacks, and plays that differ from basic strategy, for example `stayed on hard 12 against 2 (basic strategy: one more)`. The agent uses them for table talk.
- **The agent's own recent rounds**: its count, its calls, and the result.

Memory covers one booth day, so a visitor who comes back later the same day is recognized by name. Visitors left with a default seat name (`Seat 2`) are remembered for one session only, since different people sit there.

## Architecture

```mermaid
flowchart TB
    subgraph floor["At the booth"]
        direction LR
        felt["Table<br/>cards, turn marker"]
        dealer["Dealer<br/>follows the dealer screen"]
        screens["Table TV and<br/>dealer screen"]
    end

    subgraph pc["Booth PC"]
        direction LR
        cam["Overhead camera<br/>cards, marker<br/>OpenVINO"]
        table["Table state<br/>infers every play"]
    end

    subgraph cloud["Intel® Agent Toolkit · cloud"]
        agent["Blackjack agent service<br/>card count, strategy, LLM player"]
        subgraph gw["GenAI Gateway"]
            direction LR
            keys["Agent key"] --> guard["Guardrails"] --> router["Hybrid Router"]
        end
        small["Small model<br/>routine plays"]
        large["Large model<br/>hard spots"]
        redis[("Redis<br/>visitor profiles,<br/>agent's own rounds")]
        langfuse["Langfuse<br/>trace per round"]
    end

    felt -- "1 frames" --> cam
    cam -- "2 stable reading" --> table
    table -- "3 table state, on the agent's turn" --> agent
    agent -- "4 call + table talk" --> table
    table -- "5 next step, count, round review" --> screens
    dealer -- "6 deals, moves the marker, clears" --> felt
    agent --> keys
    router --> small
    router --> large
    agent <-.-> redis
    gw -.-> langfuse
```

1. The overhead camera sends frames to the booth PC.
2. The card and marker detectors read each frame into each zone's cards and the marker's seat. A stable reading goes to the table state.
3. On the agent's turn, the table state sends the agent service on Agent Toolkit the state of the table.
4. The agent service counts, consults the math, asks the LLM through the GenAI Gateway, and returns its call (one more, stay, or leave) and a line of table talk.
5. The TV shows the round, the agent's count and talk, and the round review. The dealer screen shows the next step and any problem.
6. The dealer deals, moves the marker, takes away the cards of a player who leaves, and clears the table, and the camera sees the result.

### Agent Toolkit features the agent uses

| Feature | What the agent does with it |
|---|---|
| GenAI Gateway | Calls every model through one OpenAI-compatible endpoint, with its own key limited to the `hybrid-router` model. |
| Hybrid Router | Calls the virtual model `hybrid-router`. In a hard spot (an index play, or the math says leave) the prompt asks the model to think carefully and weigh the options, which the router sends to the larger model. Routine plays go to smaller models. The gateway reports the model it chose in the `x-litellm-model-name` header; `/play` shows it for each call. |
| Guardrails | The gateway screens every request with the guard model, including visitor names. It lists the checks in the `x-litellm-applied-guardrails` header; `/play` shows them for each call. A blocked request returns `finish_reason: content_filter`; Ace says a stock line, and the review shows `request blocked by the toolkit guardrail`. |
| Redis | Visitor profiles and the agent's own rounds, for one booth day. |
| Langfuse | Each request carries LiteLLM `metadata`: `session_id` per booth session, `trace_name` per round, and a tag per decision type. |

## Booth rules

| Rule | Setting |
|---|---|
| One 52-card deck, shuffled when fewer than 20 cards remain before a round | `rules.reshuffle_below` |
| No hole card: the dealer draws its second card after the players | fixed |
| Dealer stands on soft 17 | `rules.dealer_hits_soft_17` |
| No bets. Calls are one more, stay, and leave | fixed |
| Leave on the first two cards only | fixed |
| A dealer blackjack beats every hand except a player blackjack, which pushes | fixed |
| Scoring: blackjack 1.5, win 1, push 0, leave −0.5, lose or bust −1 | `rules.POINTS` |
| Count play bonus: +0.5 | `rules.count_bonus` |

With one deck, keep the table to the agent and at most three visitors, so a round does not run out of cards.

## Hardware

| Item | Purpose |
|---|---|
| Booth PC (Intel® Core™ Ultra or Intel® Xeon®), with Docker | Runs the booth container: the table state, the screens, and the detectors |
| Overhead camera (1080p, mounted above the table) | Reads the cards and the turn marker |
| One deck of cards | The deck the detector was fine-tuned on |
| Turn marker (a puck in a bright color unlike the felt) | Shows whose turn it is |
| TV | Table screen for the audience |
| Monitor or tablet facing the dealer | Dealer screen |
| Agent Toolkit cluster (cloud) | Runs the agent service, the models, and Redis |
| Internet connection | HTTPS from the booth PC to the cluster |
| Diffuse, even lighting | Reduces glare on the cards, which causes most misreads |

## Quickstart: simulated table

The booth runs in a container. For a step-by-step install that includes the camera and the table setup page, see [INSTALL.md](INSTALL.md).

The simulated table needs no cameras and no model. It plays the dealer and two visitors with a seeded deck, and produces the same observations the camera would; the booth infers every play from them. Until `AGENT_URL` points at the agent service, the booth plays the agent's math itself.

```bash
cd agent-blackjack-booth
./booth.sh start
```

The first start builds the container, which takes a few minutes. `./booth.sh stop`, `restart`, `update`, `logs`, and `status` do the rest. On Linux, a USB camera is passed to the container on its own.

The booth's files are in `booth-data/` on the host: `config.yaml` (created on the first start), `zones.yaml`, `models/`, and `datasets/`. Edit `booth-data/config.yaml`, then run `./booth.sh restart`.

To run the tests on the host:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

`pytest` reports all tests passed. With the booth running, open:

| Page | Device |
|---|---|
| `http://<booth-pc>:8000/` | TV |
| `http://<booth-pc>:8000/dealer` | Dealer screen |
| `http://<booth-pc>:8000/play` | Simulated table that stops on the agent's turn: the agent's call, the scoreboard, player names, and the agent platform's status |
| `http://<booth-pc>:8000/camera` | What the camera sees, with detections |
| `http://<booth-pc>:8000/setup` | Before the booth opens: draw the camera's zones on the live picture |
| `http://<booth-pc>:8000/detect` | Before the booth opens: test the detectors on real cards and the marker |
| `http://<booth-pc>:8000/train` | Teach the detectors your own cards and turn marker, and train them |

Rounds start on their own. `simulation.step_seconds` sets the pace and `simulation.visitors` sets how often each visitor misses basic strategy. On the dealer screen, **Pause** stops the simulated dealer and **Next action** has it do one thing: deal a card, move the marker, or take cards away. On the agent's turn, the next action waits for the agent's call. **Auto** goes back to the set pace.

## Deploy the agent to Agent Toolkit

Install the toolkit with Toolkit Manager by following the [toolkit quickstart](https://github.com/intel/enterprise-agent-toolkit#quickstart). To run it on AWS EKS instead, follow [deploy/eks/README.md](deploy/eks/README.md): the cluster, its storage and gateway, the Toolkit Manager settings for EKS, and the scripts that start the cluster and the demo. The agent service runs in the toolkit cluster, reaches the gateway and Redis inside the cluster, and is served at `https://<cluster_url>/blackjack-agent` on the toolkit's ingress. The examples use `api.example.com` as the cluster URL.

On a machine with `kubectl` access to the cluster:

1. Build the agent image from the repository root and push it to a registry the cluster can pull from:

   ```bash
   docker build -f deploy/agent.Dockerfile -t <registry>/blackjack-agent:0.2.0 .
   docker push <registry>/blackjack-agent:0.2.0
   ```

2. Read the gateway's master key and list the models it serves:

   ```bash
   export LITELLM_MASTER_KEY=$(kubectl get deploy -n genai-gateway genai-gateway-deployment \
     -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="LITELLM_MASTER_KEY")].value}')
   curl -k https://api.example.com/v1/models -H "Authorization: Bearer $LITELLM_MASTER_KEY"
   ```

3. Register the `hybrid-router` virtual model. The Hybrid Router must be enabled on the gateway (`customRouter.enabled: true` in the `genai-gateway` Helm chart; see the toolkit's [Hybrid Router guide](https://github.com/intel/enterprise-agent-toolkit/blob/main/docs/hybrid-router.md)). Replace `<small-model>` and `<large-model>` with two `id` values from the list:

   ```bash
   curl -k https://api.example.com/model/new \
     -H "Authorization: Bearer $LITELLM_MASTER_KEY" -H "Content-Type: application/json" \
     -d '{
       "model_name": "hybrid-router",
       "litellm_params": {
         "model": "auto_router/hybrid_router",
         "hybrid_router_default_model": "<small-model>",
         "hybrid_router_config": {
           "bandit": "thompson",
           "tier_candidates": {
             "SIMPLE":    ["<small-model>"],
             "MEDIUM":    ["<small-model>", "<large-model>"],
             "COMPLEX":   ["<small-model>", "<large-model>"],
             "REASONING": ["<large-model>"]
           }
         }
       },
       "model_info": {}
     }'
   ```

   Hard spots go to `<large-model>`. For routine plays, the router's bandit learns which of the two models answers faster.

4. Create a gateway key for the agent, limited to `hybrid-router`, and check that it reaches a model:

   ```bash
   export AGENT_GATEWAY_KEY=$(curl -sk https://api.example.com/key/generate \
     -H "Authorization: Bearer $LITELLM_MASTER_KEY" -H "Content-Type: application/json" \
     -d '{"key_alias": "blackjack-booth-agent", "models": ["hybrid-router"]}' | jq -r .key)
   curl -k https://api.example.com/v1/chat/completions \
     -H "Authorization: Bearer $AGENT_GATEWAY_KEY" -H "Content-Type: application/json" \
     -d '{"model": "hybrid-router", "messages": [{"role": "user", "content": "Say hello."}]}'
   ```

   The response's `model` field shows which model the router picked.

5. In `deploy/blackjack-agent.yaml`, set `image` and replace `api.example.com` with your cluster URL.

6. Create the secret with the agent's gateway key, the toolkit's Redis URL, and a token the booth uses to call the agent:

   ```bash
   kubectl create namespace blackjack-booth
   export AGENT_TOKEN=$(openssl rand -hex 16)
   kubectl create secret generic blackjack-agent -n blackjack-booth \
     --from-literal=OPENAI_API_KEY="$AGENT_GATEWAY_KEY" \
     --from-literal=REDIS_URL="$(kubectl get secret redis-stack-server-credentials -n redis -o jsonpath='{.data.REDIS_URL}' | base64 -d)" \
     --from-literal=AGENT_TOKEN="$AGENT_TOKEN"
   echo "$AGENT_TOKEN"
   ```

7. Deploy the service and check that it answers:

   ```bash
   kubectl apply -f deploy/blackjack-agent.yaml
   kubectl rollout status deploy/blackjack-agent -n blackjack-booth
   curl -k https://api.example.com/blackjack-agent/healthz
   ```

   The response is `{"status":"ok"}`.

On the booth PC:

1. If the cluster URL is not in DNS, map it to the cluster's ingress IP:

   ```bash
   echo "<ingress-ip> api.example.com" | sudo tee -a /etc/hosts
   ```

2. Trust the cluster's self-signed certificate. Save it in `booth-data` and set `agent.ca_bundle: gateway.pem` in `booth-data/config.yaml`:

   ```bash
   openssl s_client -connect api.example.com:443 -servername api.example.com </dev/null 2>/dev/null \
     | openssl x509 > booth-data/gateway.pem
   ```

3. Give the booth the agent's address and the token printed in step 6. Put both in a `.env` file next to `booth.sh`:

   ```
   AGENT_URL=https://api.example.com/blackjack-agent
   AGENT_TOKEN=<token>
   ```

   Then run `./booth.sh restart`. On the dealer screen, **Check agent** asks the agent service's `/healthz`, and the agent panel shows who made the last decision (the agent service, or the booth's local math if the service did not answer), how long it took, and whether a model wrote the table talk. The simulated table uses the same agent service as a real table, so this checks the deployment before the camera is set up.

   In the round review on the TV, each line written by a model shows the model's name; a stock line carries a `(math)` tag with the reason. Each call also shows who made it and how long it took.

To follow the agent in Langfuse, open `https://trace-api.example.com` and filter by session `blackjack-booth-<session>`. The Langfuse login is in `core/inventory/metadata/vault.yml` on the machine that deployed the toolkit.

## Set up the camera

1. Give the container the camera. On Linux, `./booth.sh start` passes the first USB camera through (`CAMERA_DEVICE=/dev/video2 ./booth.sh restart` picks another). On macOS and Windows, Docker cannot pass a USB camera to a container, so use a network camera and set `vision.camera.source` to its stream address, for example `rtsp://192.168.1.50:554/stream`.
2. Get two YOLO detectors and fine-tune them on photos of the booth's own deck and marker under the booth's lighting:
   - **Cards**: 52 classes named by card (`AS`, `10H`, `Td`, and so on). The container comes with one: the build downloads [shrimantasatpati/yolov11_playing_cards_detection](https://huggingface.co/shrimantasatpati/yolov11_playing_cards_detection) (YOLO11n, MIT license) with `scripts/download_card_model.py`, pinned to one revision and checked against its SHA-256, and exports it to OpenVINO. The first start copies it to `booth-data/models/`. It was trained on a synthetic dataset, so fine-tune it on your own deck.
   - **Turn marker**: one class, `marker`.

   The `/train` page does this without drawing boxes by hand: it takes labelled photos of each card and of the marker, trains, exports to OpenVINO, and installs the result in `booth-data/models/`. See step 8 of [INSTALL.md](INSTALL.md).
3. Export both to OpenVINO. Copy the weights into `booth-data/models/` and run the export in the container:

   ```bash
   ./booth.sh run python scripts/export_detector.py /data/models/cards.pt --kind cards
   ./booth.sh run python scripts/export_detector.py /data/models/marker.pt --kind marker
   ```

4. In `booth-data/config.yaml`, set `vision.mode: camera`, `vision.cards_model` and `vision.marker_model` to the exported directories, `vision.camera.source`, and `table.players`.

   Until the marker model exists, leave `vision.marker_model: null`. The camera then reads cards only, and a stay is seen only when the next player takes a card or leaves. Nothing shows that the visitor just before the agent stayed, so the agent's turn does not start. Train the marker before playing real rounds.

5. Draw the zones. Run `./booth.sh restart` and open `http://localhost:8000/setup`. The page shows the live camera picture, in simulated mode too, and needs no detector.

   | Zone | What to mark |
   |---|---|
   | Felt | The green playing surface. **Detect felt** finds it from its color. Reference only. |
   | Dealer | Where the dealer's cards go |
   | Seat N | That seat's cards, with room for the turn marker in front of them. The agent's seat too. |

   **Suggest zones** detects the felt and places the dealer zone at the top of the picture and the seats along the lower part, seat 1 on the left. Drag a zone's corners to adjust it, drag on the picture to draw a rectangle, or click corner by corner and double-click to draw a polygon. **Save zones** writes `zones.yaml`, and the camera uses the new zones immediately. Until `zones.yaml` exists, the rectangles in `vision.zones` are used.

   To rehearse without the table, set `vision.camera.source` to a video file of the table. The file loops.

6. Test the detectors. Open `http://localhost:8000/detect` and click **Load detectors**. Lay cards in each seat zone and the dealer zone, and put the marker in front of a seat. The page shows:

   - every card and marker detected in the frame, with its confidence and its zone;
   - what the game reads: each seat's cards, the dealer's cards, and the turn marker.

   Detections outside every zone, and class names the booth does not recognize, are shown in red. The page loads each detector on its own, so it also works with only one of them, and in simulated mode.

   Adjust the zones until every reading is correct. The same reading in a terminal, once a second:

   ```bash
   ./booth.sh run python scripts/check_camera.py
   ```

## Configuration

All settings are in `booth-data/config.yaml`, which the first start creates from `config.example.yaml`. Run `./booth.sh restart` after editing it. `BOOTH_CONFIG` selects a different file.

| Setting | Default | Purpose |
|---|---|---|
| `table.agent_seat` | `2` | Agent's seat, counted from the dealer's left |
| `table.players` | `Seat 1`, `Seat 2` | Visitor names in camera mode. The table has one more seat, for the agent. |
| `rules.*` | see [Booth rules](#booth-rules) | Table rules |
| `agent.url` | `null` | Agent service on Agent Toolkit. `null` runs the agent's math inside the booth container. `AGENT_URL` overrides it. |
| `agent.ca_bundle` | `null` | PEM file to trust the cluster's self-signed certificate |
| `agent.use_llm` | `false` | With `agent.url: null`: `true` asks an LLM on the gateway; `false` plays the math only |
| `agent.model` | `Qwen/Qwen3-4B-Instruct-2507` | With `agent.url: null`: model id on the gateway. The agent service uses `AGENT_MODEL` in `deploy/blackjack-agent.yaml`. |
| `agent.timeout_seconds` | `20` | Time limit before the math plays |
| `agent.min_think_seconds` | `1.5` | Pause before the agent's call appears |
| `vision.mode` | `simulated` | `camera` reads the table with the overhead camera |
| `vision.camera.source` | `0` | OpenCV camera index, stream URL, or video file |
| `vision.zones_file` | `zones.yaml` | Zones drawn on the `/setup` page |
| `vision.zones` | three seats and the dealer | Rectangles used until `zones.yaml` exists |
| `vision.marker_model` | `null` | Turn marker model. `null`: no marker, so a stay is seen only when the next player acts or the dealer draws. |
| `simulation.*` | two visitors | Seed, pace, and visitors for the simulated table |

## Project layout

| Path | Contents |
|---|---|
| `booth/table.py` | Round state inferred from camera observations: one more, stay, leave, dealer, results against the agent |
| `booth/rules.py`, `cards.py` | Rules, hand values, scoring, cards |
| `booth/counting.py`, `strategy.py` | Hi-Lo count, basic strategy, when to leave, index plays |
| `booth/agent/` | LLM player, memory, the agent service (`service.py`), and the booth's client for it (`remote.py`) |
| `booth/vision/camera.py` | Camera loop: frame, detect, read, steady |
| `booth/vision/detector.py` | Runs a YOLO model on a frame; the only file that touches OpenVINO |
| `booth/vision/reading.py` | Detections to zone readings: cards, marker, and the per-zone stabilizer |
| `booth/training/` | Training photos (`dataset.py`), automatic boxes (`autolabel.py`), and training (`train.py`) |
| `booth/vision/zones.py` | Zone polygons, `zones.yaml`, felt detection, suggested layout |
| `booth/sim.py` | Simulated table: dealer, visitors, and the camera view |
| `booth/server/` | Booth server and its pages. `tools.py` serves `/setup` and `/detect`; `training.py` serves `/train`. |
| `booth.sh` | Start, stop, restart, update the booth container |
| `Dockerfile`, `docker-compose.yml`, `docker-compose.camera.yml` | The booth container: table state, screens, camera, detection, simulated table |
| `deploy/` | The booth container's start script; the agent service image (`agent.Dockerfile`) and Kubernetes manifest for Agent Toolkit |
| `deploy/eks/` | AWS EKS: `cluster.yaml` (eksctl), `platform.yaml` and `agent.yaml` (kubectl), the Toolkit Manager image, the step-by-step guide, `cluster.sh` (start and stop the cluster), and `demo.sh` (run the demo from a Mac) |
| `scripts/` | Detector export and camera calibration |
| `tests/` | Rules, strategy, table inference, simulated rounds, the agent, and the agent service |
