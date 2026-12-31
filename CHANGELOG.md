# Changelog

Changes to the booth and the agent, newest first. Agent versions are the image tags in `deploy/eks/agent.yaml`.

## 2026-12-31

- **`./booth.sh update` gives the booth PC the agent's current address.** A booth connected before the platform moved to `lab.eze-lanza-ai.com` still had `agent.blackjack.example.com` in `.env`, so the agent showed as unreachable with the cluster up. `start`, `restart`, and `update` now replace that old address, save its certificate, and keep the token. If the agent doesn't answer, the booth starts anyway and tries again on the next start. `scripts/connect_agent.sh` and `deploy/eks/gateway-ca.pem` default to the current address and its root CA.
- **The two 8-core models go on the less loaded node.** `up` failed at the qwen3-4b deploy (`balloons: no suitable balloon instance available`). Most platform pods had landed on node a, and their shared pool took 4 of its 16 physical cores; qwen3guard had 8, so 4 were left for qwen3-4b, which needs 8. `cluster.sh` labelled the nodes by name order. Now slot a (qwen3-4b and qwen3guard) goes to the node with fewer CPU requests, and slot b (Llama, 6 cores) to the other. While models run, the labels don't move.

## 2026-12-30

- **`up` starts by saying what is new:** the demo's version, the agent's version, and the commits since the last successful start (kept in `~/.blackjack-demo/last-up`). Booth Ops posts it to Slack with the other steps.
- **`up` and `install` deploy a new agent version by themselves.** When the image tag in `deploy/eks/agent.yaml` differs from the one in the cluster, they build, push, and deploy it before the warm-up. `cluster.sh agent` still deploys it right away.
- **`up` no longer announces "Remove duplicate models in LiteLLM" when there are none.** `up` clears the models before the install, so there is normally nothing to remove. The check still runs, because an `install` with the models deployed can register them twice, and it shows up only when it removes one.

## 2026-12-15

- **llama-3-1-8b gets 6 cores, not 16.** `up` failed at the llama deploy: the NRI pre-flight found 7 free physical cores on node b (`per-NUMA free=[7]`). Node b also runs the platform pods (Langfuse, LiteLLM, monitoring, pgvector, about 15 CPUs of requests); once they outgrow the hyperthread siblings, their shared pool takes physical cores. Where those pods land changes with every start, so 16 fit on Dec 7 and not on Dec 15. `cpu: 6` in `booth_settings.py` fits on any start; Llama answers more slowly.

## 2026-12-07 (agent 0.3.13)

- **Ace no longer asks for JSON mode.** Intel® Inference Microservices 0.1.0, Intel® Inference Toolkit's default engine since this update, crashes on any JSON-mode request on CPU: vLLM's structured outputs call for pinned memory (`pin_memory=True requires a CUDA or other accelerator backend`), the engine stops, and the model restarts. Ace's prompt already asks for JSON, and `call_from` and `table_talk_from` read it from the plain reply, so `response_format` is gone from `_metadata` in `booth/agent/player.py`. The models stay on Intel® Inference Microservices.
- **llama-3-1-8b runs on the generic Intel® Inference Microservices image** (`intel/inference-xeon-base:0.1.0`, set in `booth_settings.py`). Its own image refuses the gated model without `HF_TOKEN` in the pod, even with the weights downloaded; Inference Toolkit PR #104 fixes that on `release-1.2`, not yet on `main`.

## 2026-12-07

- **The cluster is also a testing place for other demos.** `deploy/eks/demo.sh toolkit` opens only the toolkit from the Mac: the tunnels, LiteLLM and Langfuse in Chrome, and LiteLLM's API on `http://localhost:4000/v1`. No booth starts, so there is no camera prompt and the booth PC isn't needed. `deploy/eks/cluster.sh new-demo <name> [model…]` gives a new demo its own namespace in the mesh, LiteLLM access for that namespace, and Secret `<name>-litellm` with its own gateway key, `OPENAI_BASE_URL` and `REDIS_URL`. The booth's namespace and key are untouched. `booth_settings.py --allow-namespace` keeps the namespace in Toolkit Manager's settings, so later installs keep it. See "Use the toolkit without the booth" in `deploy/eks/README.md`.
- **Toolkit Manager moved to the current `intel/toolkit-manager` repository**, installing Intel® Agent Toolkit `main`. `cluster.sh` already picked `/work/toolkit-manager` before the old `enterprise-ai-solutions` checkout. Of the patches, `nri-probe-wait-every-node` is fixed upstream; the other two still apply.

## 2026-12-02

- **Marker training is 10 epochs, down from 80.** The marker is one class, so a few minutes at full speed is enough. To train longer, run `./booth.sh run python -m booth.training.train marker --epochs 30`.
- **Scan the turn marker by clicking it.** The scan used to cut out whatever changed since the empty-table photo, and it refused with "too many things changed" when anything else had moved. On `/train` → Turn marker, put the marker on Ace's spot and click it in the camera picture. Only the change under the click is cut out, and other changes on the table are ignored. Then generate and train as before. Code: `scan(at=…)` in `booth/training/marker_synth.py`, `/api/train/marker/scan` takes `{x, y}`.
- **"redo" on the `/train` steps works on the first click.** The 2-second refresh rewrote the step list every time, which replaced the redo buttons and dropped clicks that landed in between. The list now changes only when the steps do. Redoing **Photograph the empty table** (Some cards and Turn marker tabs) asks you to clear the table first, then says **Empty table saved.**
- **You can always retake the empty-table photo.** On `/train` → Deck (fast), the retake button only showed while fewer than 40 cards were scanned. After that it turned into "Generate with these cards", and after generating it was gone, so a new mat or a moved camera left you stuck. **Retake the empty-table photo** now has its own button under the Deck buttons, at every step once a photo exists, except while you're naming found cards or photos are being generated.
- **One dealer card no longer turns into two.** The booth counts a card once it's read in 7 of the last 10 frames, and keeps it until it's missing from 7 of 10. If the camera read the dealer's card as 6♥, then as 6♦, both were held. After the deal, that second card ended everyone's turn as if the dealer drew. There are three fixes. A corner read as two cards in the same spot in one frame keeps only the stronger read (`one_name_per_spot` in `booth/vision/reading.py`). In the steady reading, a new name replaces a card the camera stopped seeing unless recent frames show that many cards (`Stabilizer._cards`). The table swaps a re-read dealer card in its hand and in the count instead of adding it (`Table._reread`, dealer's spot only: in a fanned seat hand a new card can cover the one under it).
- **`/play` shows the count play's half point apart from the result.** A win with a count play showed as **Win +1.5**, which looked like a scoring bug. It now shows **Win +1 · count play +0.5**, on the seat, in the result line and in the pop-up. The points haven't changed. Visitors often earn the bonus by staying on 16 against a 10, which is a count play at a true count of 0 or higher.
- **A warning when a card falls between zones.** A card outside every zone used to be dropped without a word, so its hand looked short and the round got stuck. Now `/play` shows a yellow **⚠ 6♥ is between zones. Move it fully into a player's spot or the dealer's spot.** while the card is out, and the warning goes away once the card is back in a zone. With `vision.read_by_zone` (the default) the camera reads each zone plus a small margin, so it catches cards on a zone's edge. A card far from every zone isn't seen at all. Code: `LOOSE` in `booth/vision/reading.py`, `Table.warnings` in `booth/table.py`.
- **Dealing to the dealer too early no longer breaks the round.** Two dealer cards before the players raised "No hole card" and every player dealt after that sat out, so the round had to be restarted. Now the deal can go in any order: players can be dealt in after the dealer, and an early extra dealer card stays in the dealer's hand. A second dealer card still ends the deal when players already have both cards (the camera missed one), as before. Code: `_on_dealing` and `_deal_over_early` in `booth/table.py`.

## 2026-11-30

- **Generated training photos label the suit, not just the rank.** The corner box on each generated card came from where the model boxed the scanned cards, and the model often boxes the rank alone. The new model then learned the rank and guessed the suit: a Q of hearts read as QD. The box now always reaches at least the default corner (`DEFAULT_CORNER` in `booth/training/deck.py`, top 30% of the card), rank and suit. To use it: **Generate training photos**, then **Train cards** again on `/train`.
- **Sharper camera picture on the pages.** `/camera` and `/train` send the camera frame as JPEG at quality 95 (was 80). Detection is unchanged: it reads the raw frame.

## 2026-11-28 (agent 0.3.12)

- **Ace stops welcoming back visitors who never left.** It said "great to see you again" to anyone who had played a round today, about every other turn. Now it welcomes a visitor back only after a break (last round more than 10 minutes ago, `COME_BACK_S` in `booth/agent/memory.py`), once per return, and the prompt tells the model not to say it otherwise.

## 2026-11-28 (agent 0.3.11)

### Game

- **Tiebreak by total.** Two players with the same points who both beat the dealer with a plain win: the higher total wins. When both lose, both lost. `rules.tiebreak_total: false` turns it off. Over 40,000 simulated rounds, ties drop from 54% to 36% of visitor-against-Ace results.
- **Ace can sit in any seat.** **Ace plays: 1st · 2nd · 3rd** in the `/play` header, or `table.agent_seat`. On the real table it moves between rounds only, and Ace swaps chairs with the visitor in that seat; the choice is saved to `booth-data/config.yaml`. The seats on screen and the dealer's instructions follow. The turn marker needs no new training.
- **Dealer instructions name the next player** by the name they chose: "Play with Maria. Then put the marker on Ace's spot to ask Ace."
- **Ace's stay stays on screen** in any seat, on the real and the simulated table, until the next player moves.

### Agent

- **0.3.10: Ace's record against the math.** Before each move the model reads how its rounds ended today when it went against the math, and when it followed it. Kept in the toolkit's Redis; no screen shows it.
- **0.3.11: where Ace plays.** The prompt says whether Ace plays first, in the middle, or last, so the model never takes a hand still being played as final.
- Ace's strategy is unchanged: the model decides, with basic strategy and the count as its advice. A simulated Ace that played to beat the visitors won 3 more matchups in 100 but went against the math on 1 call in 6.

### Training (`/train`)

- **One card is now Some cards**, and fixes several cards at once: pick them, photograph them together, retrain once (`--fix 7H,QS,10C`). Found cards say **Which card?** until named, and **change** after.
- **Train while playing** (lowest CPU priority, half the cores) or **Train at full speed (don't play)** on every training step.
- **Stop training**, for a run started by mistake. Nothing is installed; a stopped photo generation deletes the photos it made.
- Marker training photos cover every seat evenly.

### EKS (`deploy/eks/cluster.sh`)

- Names missing command-line tools before any step; `agent` starts Docker Desktop when it is closed.
- Fixed: Toolkit Manager steps failed on the Mac with `No such container: AWS_PROFILE`.
- `tidy` restarts the agent once more when no warm-up turn reaches a model.
- One image per version, and ECR keeps the newest 5 (`ecr-keep`, also run after each `agent`).
