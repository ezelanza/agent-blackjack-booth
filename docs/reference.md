# Booth reference

How the game is played and scored, how Ace decides, and every setting. Read it to explain the booth to a visitor, to change the rules, or before changing the code. The setup steps are in [README.md](../README.md).

## How a round works

1. The dealer shuffles the whole deck, then deals two face-up cards to each player and one to the dealer. There is no hole card. The deal can go in any order: if the dealer gets a card or two too early by mistake, they stay in the dealer's hand and the round goes on. Ace sits in the last seat by default, so it acts last and sees the most cards; **Ace plays: 1st · 2nd · 3rd** in the `/play` header (or `table.agent_seat`) puts it first or in the middle.
2. Each player in turn, from the dealer's left, says **one more** (take a card) or **stay**. The dealer deals the cards; nothing else is needed. A visitor over 21 busts and loses the round, and `/play` shows it.
3. On Ace's turn (when the players before it are done), the dealer puts the turn marker on Ace's spot. `/play` shows Ace's call, one more or stay, while the marker is on Ace's spot, and the dealer carries it out. The dealer's next step (for example **Dealer: draw a card.**) shows in the same big panel all through the round. After each card, Ace calls again. When Ace stays, `/play` keeps **Ace: STAY** on screen: with Ace 1st or 2nd until the next player makes a move (the panel then says **Play with** that player, by the name they chose; the marker can stay on Ace's spot), with Ace last while the dealer draws.
4. The dealer draws to 17 or more. `/play` shows the winner, each player's result, and Ace's count.
5. The dealer clears the cards and takes the marker off Ace's spot. The next card starts the next hand.

### What the camera infers

The camera infers every play from the cards (`booth/table.py`): a new card is one more, the next player's card means the player before stayed, and the first dealer card after the deal means every player stayed. The dealer then draws, and the round is scored when the dealer stands or busts. A dealer card while the screen still shows the deal (the camera missed a player's card) also ends the players' turns, and the screen names the hand it read short.

The marker only calls Ace: inside Ace's zone, or anywhere Ace's zone is the nearest one (`vision.agent_marker_reach`). Ace decides only while the marker is there, and only if it was put there during play, so the visitors are never assumed done because of their totals. Take it away and Ace waits; put it back for Ace's next call. It counts when it is put there: a marker left there from the last hand calls nobody until it is lifted and put back.

## Scoring

| Result | Points |
|---|---|
| Blackjack | 1.5 |
| Win | 1 |
| Push | 0 |
| Leave (only with `rules.leave: true`) | −0.5 |
| Lose or bust | −1 |
| Count play, added to the result | +0.5 |

### The count bonus

A count play is a call that differs from basic strategy because of the true count, for example staying on 12 against a 3 at a true count of +2. Without bets, the bonus is what makes counting pay: over 4,632 simulated rounds, Ace won about 2% more rounds than a perfect basic-strategy player. `rules.count_bonus: 0` turns it off. Visitors earn it too, often without counting: staying on 16 against a 10 is a count play whenever the true count is 0 or higher, and the deck is fresh every round. `/play` shows the bonus apart from the result, for example **Win +1 · count play +0.5**.

### The tiebreak

A visitor beats Ace with more points. When they have the same points and both beat the dealer with a plain win, the higher total wins: if the dealer busts, a visitor who stayed on 17 beats Ace on 12. When both lose, both lost, whatever their totals: against a dealer 18, a 17 and a 12 tie. Pushes and blackjacks stay tied. The winner on `/play` follows the same rule. `rules.tiebreak_total: false` turns it off.

## How the agent works

Ace is a [LangChain](https://python.langchain.com) agent (`booth/agent/player.py`). On each turn it runs three tools and one model call:

| Step | LangChain piece | What it does |
|---|---|---|
| `count_cards` | tool | Hi-Lo running and true count from every card seen since the shuffle |
| `decide` | tool | Basic strategy, or the index play when the count changes the decision (`booth/strategy.py`) |
| `visitor_notes` | tool | What Ace remembers about each visitor, from the toolkit's Redis |
| `play` | chain: prompt, then `ChatOpenAI` | Ace's move and its line, through the toolkit's gateway |

The model makes the move. It reads the whole table, where Ace plays this round (first, in the middle, or last, so it never takes a hand still being played as final), the count, the `decide` tool's advice and why, the options it has, what Ace remembers about the visitors, and Ace's record today (how its rounds ended when it went against the math, and when it followed it), and answers with its move and a line. The math is its advice, not its orders: `/play` shows **Move chosen by: the model**, and whether it went against the math. The record lets the model learn from its own results during the day; no screen shows it. If the model is slow, blocked, or answers with a move the table doesn't allow, Ace plays the math's advice with a stock line; if the booth cannot reach the agent, the booth plays the math itself. The model has made the moves since agent 0.3.0; the version running is the image tag in `deploy/eks/agent.yaml`. Up to release [v0.2.2](https://github.com/ezelanza/agent-blackjack-booth/releases/tag/v0.2.2), the math made every move and the model only wrote the line.

### Hard spots

A turn is a **hard spot** when the count changes the play, the math says leave (with `rules.leave: true`), or Ace has a stiff hand (hard 12 to 16) against a dealer 7 through ace. That is about 1 of Ace's turns in 4. Then the agent asks the model to think carefully about the move, and the toolkit's router sends the request to the larger model. `/play` shows hard spot or routine while Ace decides, then the model that answered.

### What the agent uses from Intel® Agent Toolkit

| Agent Toolkit | What the agent uses it for | Shown on `/play` |
|---|---|---|
| Gateway (LiteLLM) | One endpoint for every model, with the agent's own key, limited to `hybrid-router` | **Service**, **Move chosen by** |
| Hybrid Router | Picks the model for each move. In the EKS setup: `qwen3-4b` for routine plays, `llama-3-1-8b` for hard spots | **Model**, and **Hard spot** or **Routine** |
| Guardrails | Checks every request before the model sees it | **Guardrail: checked: content_safety** |
| Redis | Visitor profiles, Ace's recent rounds, and Ace's record against the math, for one booth day | Ace's table talk (the record is not shown) |
| Langfuse | One session per booth start (`booth <date> <id>`), one trace per round (`Round 12`) with each of Ace's moves inside it (`Ace's move`, `Ace's move (hard spot)`): prompt, reply, model, time. Warm-up turns are tagged `warm-up` | In Langfuse |
| Kubernetes on Intel® Xeon® processors | Runs the agent and the models | **Agent pod**, **Node** |

## The /play page

`http://<booth-pc>:8000/play` is the page for the booth's TV. On the simulated table the game runs on its own: the simulated dealer deals and plays the visitors, the agent decides on Ace's turn, its call appears in large letters (for example **Ace: One more. I need a card.**), and the dealer carries it out and goes on, round after round.

| Control | What it does |
|---|---|
| **Scoreboard** | Each player's score (every hand's points against the dealer, added up: win +1, blackjack +1.5, leave −0.5, lose −1, count play +0.5), and each visitor's wins and ties against the agent. A star marks the leader. **Reset scores** starts again from zero. The last row, **Dealer (today)**, counts every hand the dealer won and tied today, and its score; it is kept across restarts and **Reset scores**, and **Start over** on `/report` clears it. |
| **Restart round** | When the screen and the table disagree (for example, a card stuck on the screen), it clears the round's cards and you deal again. The cards go back to the count, the round number stays, and nothing is scored. During the deal you rarely need it: a card taken off the table before play starts leaves the screen on its own. |
| **Players** | Visitor names. Edit them and click **Save names**. The agent's name is set in `booth-data/config.yaml`. |
| **Agent platform** | The agent's pod and node, who made the last call and how long it took, the model the gateway's router picked and its time, and the guardrails that checked the request. **Check agent** asks the service's `/healthz`: expected **Up** and the time. |
| **Simulation** (header) | Switches between the real table (the cards the overhead camera reads) and the simulated one. It refuses the real table, and says why, when there is no camera picture or the card model is not ready. |
| **Ace plays: 1st · 2nd · 3rd** (header) | Ace's seat; see `table.agent_seat` below. |
| **Pause** and **Resume** (header) | Stop and resume the simulated table. Simulation only. |

The real table and the simulated one each keep their own names and scores until the booth restarts.

## booth.sh commands

| To | Run |
|---|---|
| Start (builds the container the first time: about 2.5 GB, a few minutes) | `./booth.sh start` |
| Stop | `./booth.sh stop` |
| Restart, after editing `booth-data/config.yaml` or plugging in the camera | `./booth.sh restart` |
| Get the latest code, rebuild, and start | `./booth.sh update` |
| Check it is ready for visitors: container, camera, real table, agent | `./booth.sh check` |
| Check it is running | `./booth.sh status` (shows `healthy` about 30 seconds after a start) |
| See the log | `./booth.sh logs` |
| Run a command in the container | `./booth.sh run python scripts/check_camera.py` |
| Open the game, LiteLLM, and Langfuse in one browser window (start and restart do it on Ubuntu) | `./booth.sh screens` |
| Show the LiteLLM and Langfuse login (start and restart show it too) | `./booth.sh login` |

`CAMERA_DEVICE=/dev/video2 ./booth.sh restart` uses another camera than the first `/dev/video*`.

## Configuration

Settings are in `booth-data/config.yaml`, created from [`container/config.example.yaml`](../container/config.example.yaml) on the first start. Run `./booth.sh restart` after editing it.

| Setting | Default | Purpose |
|---|---|---|
| `vision.mode` | `camera` | The table the booth starts on. `camera` reads the real table; without a camera picture or the card model, the booth starts on the simulated table. `simulated` always starts there. `/play` switches while it runs |
| `vision.camera.width`, `height` | `1920`, `1080` | The picture size asked of the USB camera. The **Test detection** tab on `/train` shows the size it gives |
| `vision.read_by_zone` | `true` | Read each zone at the camera's full resolution, so overlapped cards keep enough pixels; `false` reads the whole frame at once |
| `vision.marker_reach`, `vision.agent_marker_reach` | `0.06`, `0.3` | How far from a zone the turn marker still counts, as a fraction of the frame width ([install.md](install.md#1-mark-the-table)) |
| `table.players` | `Seat 1`, `Seat 2` | Visitor names on the real table; `/play` renames them while it runs |
| `table.agent_seat` | `2`, the last seat | Ace's seat, 0-based from the dealer's left: `0` plays first, `1` in the middle. **Ace plays** on `/play` sets it while the booth runs and saves it here: on the real table between rounds only (no cards out), and Ace swaps chairs with the visitor in that seat; the simulated table deals again with Ace there. It's the zone Ace's cards go in. The turn marker is read in any seat, so moving Ace needs no new training |
| `agent.url` | `null` | The agent service. `AGENT_URL` in `.env` overrides it. |
| `agent.ca_bundle` | `null` | PEM file to trust the cluster's self-signed certificate |
| `agent.timeout_seconds` | `20` | Time limit before the booth plays the math |
| `rules.*` | one deck, shuffled before every round, dealer stands on soft 17 | Table rules and scoring. `rules.shuffle_every_round: false` keeps the deck going between rounds until fewer than `rules.reshuffle_below` cards are left. `rules.tiebreak_total: false` drops the tiebreak by total |
| `report.small_model` | `qwen3-4b` | The model `/report` counts as **Routine turns on the small model** |
| `simulation.*` | two visitors | Pace and visitors for the simulated table |
| `links` | Intel® Agent Toolkit (github.com/intel/agent-toolkit), Intel® Software Catalog (swcatalog.intel.com/developers) | The QR codes under the game on `/play`, "Build your own agent": a label, a note and a URL each. The booth draws them itself, no internet needed |

## Project layout

| Path | Contents |
|---|---|
| `README.md` | What the booth is, and the setup order |
| `AGENTS.md`, `CLAUDE.md` | Rules and commands for coding agents |
| `CHANGELOG.md` | What changed, by date and agent version |
| `booth.sh` | Starts, stops, updates, and checks the booth container |
| `pyproject.toml` | The Python package and its test settings |
| `booth/agent/` | The agent (`player.py`), its memory (`memory.py`), its service (`service.py`), and the booth's client for it (`remote.py`) |
| `booth/table.py`, `rules.py`, `strategy.py` | Round state, rules and scoring, basic strategy and index plays |
| `booth/vision/`, `booth/training/` | Camera, detection, zones, and training the detectors |
| `booth/server/` | The booth server and its pages |
| `booth/sim.py` | The simulated table |
| `container/` | The booth's container: Dockerfile, compose file, example config |
| `scripts/` | `connect_agent.sh` (connects the booth to the agent on the cluster and tests the link), the browser window and login helpers, camera and model helpers |
| `deploy/` | The agent's image (`agent.Dockerfile`), and a manifest for a cluster with an ingress (`blackjack-agent.yaml`) |
| `deploy/eks/` | AWS EKS: the cluster, the toolkit settings, the agent's manifest, and the `cluster.sh` and `demo.sh` scripts ([files](../deploy/eks/reference.md#files-in-this-folder)) |
| `docs/` | Table setup (`install.md`), the booth-day runbook (`booth-day.md`), and this reference |
| `tests/` | Rules, table, simulation, the agent, and its service |

## Run the tests

The tests need Python 3.10 or newer on the computer, not the container:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

Expected: the last line reports tests `passed` and none `failed`. `command not found: pytest`: activate the environment again, `source .venv/bin/activate`.

Intel, the Intel logo and Xeon are trademarks of Intel Corporation or its subsidiaries.
