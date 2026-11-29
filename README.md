# Beat the Agent: Blackjack Booth Demo

Visitors play blackjack with real cards next to an AI agent, Ace. Everyone plays against the house dealer, and there are no bets. Ace counts cards. Each round, a visitor beats Ace by finishing with a better result.

An overhead camera reads the cards, so nobody types during play. Ace is a LangChain agent on [Intel® Agent Toolkit](https://github.com/intel/agent-toolkit). A model makes its moves, with the card-counting math as its advice, through the toolkit's gateway, router, and guardrails; and the toolkit's Redis holds its memory.

## Install

| Part | Where it runs | Guide |
|---|---|---|
| 1. Run the booth; it plays on a simulated table until the camera is set up | Any computer with Docker | [Below](#1-run-the-booth) |
| 2. Deploy the agent on Agent Toolkit | An AWS EKS cluster | [deploy/eks/README.md](deploy/eks/README.md) |
| 3. Set up the real table: camera, zones, detectors | The booth PC | [INSTALL.md](INSTALL.md), steps 6 to 8 |

Part 1 works on its own: until the agent is deployed, the booth plays Ace's math itself.

### 1. Run the booth

You need Docker and git.

```bash
git clone https://github.com/ezelanza/agent-blackjack-booth.git
cd agent-blackjack-booth
./booth.sh start
```

The first start builds the container, in a few minutes. Check it:

```bash
./booth.sh status
```

Expected: the `booth` service is `healthy`. Then open <http://localhost:8000/play>. The booth plays on the real table, but without a camera it starts on the simulated one, and the header says why. A simulated dealer deals to two simulated visitors and plays on its own, round after round. Ace's call appears in large letters on each of Ace's turns.

### 2. Deploy the agent

Follow [deploy/eks/README.md](deploy/eks/README.md). Its five steps create an AWS EKS cluster, install Agent Toolkit with Toolkit Manager, deploy the agent, and connect this booth to it. On a cluster that already runs Agent Toolkit, follow its steps 4 and 5, with your own image registry.

### 3. Set up the real table

Follow [INSTALL.md](INSTALL.md) from step 6: draw the camera's zones, test card detection, and teach the detectors your deck and turn marker. Then run `./booth.sh restart`. The booth starts on the real table, and **Simulation** in the `/play` header switches to the simulated table and back.

### If something goes wrong

| Problem | Fix |
|---|---|
| `Cannot connect to the Docker daemon` | Start Docker Desktop, or `sudo systemctl start docker` on Linux. |
| The booth is not `healthy` | Read `./booth.sh logs`. A typing error in `booth-data/config.yaml` stops the booth. |
| **Agent platform** shows a red dot and **booth (local math)** | The booth cannot reach `AGENT_URL`. Check the address, the token, and `agent.ca_bundle` for a self-signed certificate. |
| **Model: not used** with a reason | The agent answered, but its model did not. The reason says why: a timeout, the guardrail, or the gateway. Ace's call is the same. |
| Other devices cannot open the pages | Use the computer's IP address, not `localhost`, and allow port 8000. |

## The booth's pages

Open `http://<booth-pc>:8000`, with the booth PC's IP address, from any device on the same network. The home page links to every page, and every other page has a **☰ Menu** button in its bottom-right corner.

| Page | For |
|---|---|
| `http://<booth-pc>:8000/` | Home: links to every page, and whether the agent platform is up |
| `http://<booth-pc>:8000/play` | The game, for the TV: the real table or the simulated one (the **Simulation** button), where Ace plays (**Ace plays: 1st · 2nd · 3rd**), Ace's call, the dealer's next step and any misread, the scoreboard, player names, and the agent platform's status |
| `http://<booth-pc>:8000/camera` | What the camera sees, with detections |
| `http://<booth-pc>:8000/report` | How many people played, how they did against Ace, and the agent's calls. **Start over** after testing. |
| `http://<booth-pc>:8000/train` | Before the booth opens: one page, **Set up the table**, with tabs to draw the zones, test detection, and train the detectors |

## How a round works

1. The dealer shuffles the whole deck, then deals two face-up cards to each player and one to the dealer. There is no hole card. Ace sits in the last seat by default, so it acts last and sees the most cards; **Ace plays: 1st · 2nd · 3rd** in the `/play` header (or `table.agent_seat`) puts it first or in the middle.
2. Each player in turn, from the dealer's left, says **one more** (take a card) or **stay**. The dealer deals the cards; nothing else is needed. A visitor over 21 busts and loses the round, and `/play` shows it.
3. On Ace's turn (when the players before it are done), the dealer puts the turn marker on Ace's spot. `/play` shows Ace's call, one more or stay, while the marker is on Ace's spot, and the dealer carries it out. The dealer's next step (for example **Dealer: draw a card.**) shows in the same big panel all through the round. After each card, Ace calls again. When Ace stays, `/play` keeps **Ace: STAY** on screen: with Ace 1st or 2nd until the next player makes a move (the panel then says **Play with** that player, by the name they chose; the marker can stay on Ace's spot), with Ace last while the dealer draws.
4. The dealer draws to 17 or more. `/play` shows the winner, each player's result, and Ace's count.
5. The dealer clears the cards and takes the marker off Ace's spot. The next card starts the next hand.

The camera infers every play from the cards (`booth/table.py`): a new card is one more, the next player's card means the player before stayed, and the first dealer card after the deal means every player stayed. The dealer then draws, and the round is scored when the dealer stands or busts. A dealer card while the screen still shows the deal (the camera missed a player's card) also ends the players' turns, and the screen names the hand it read short. The marker only calls Ace: inside Ace's zone, or anywhere Ace's zone is the nearest one (`vision.agent_marker_reach`). Ace decides only while the marker is there, and only if it was put there during play, so the visitors are never assumed done because of their totals. Take it away and Ace waits; put it back for Ace's next call. It counts when it is put there: a marker left there from the last hand calls nobody until it is lifted and put back.

| Result | Points |
|---|---|
| Blackjack | 1.5 |
| Win | 1 |
| Push | 0 |
| Leave (only with `rules.leave: true`) | −0.5 |
| Lose or bust | −1 |
| Count play, added to the result | +0.5 |

A count play is a call that differs from basic strategy because of the true count, for example staying on 12 against a 3 at a true count of +2. Without bets, the bonus is what makes counting pay: over 4,632 simulated rounds, Ace won about 2% more rounds than a perfect basic-strategy player. `rules.count_bonus: 0` turns it off.

A visitor beats Ace with more points. When they have the same points and both beat the dealer with a plain win, the higher total wins: if the dealer busts, a visitor who stayed on 17 beats Ace on 12. When both lose, both lost, whatever their totals: against a dealer 18, a 17 and a 12 tie. Pushes and blackjacks stay tied. The winner on `/play` follows the same rule. `rules.tiebreak_total: false` turns it off.

## How the agent works

Ace is a [LangChain](https://python.langchain.com) agent (`booth/agent/player.py`). On each turn it runs three tools and one model call:

| Step | LangChain piece | What it does |
|---|---|---|
| `count_cards` | tool | Hi-Lo running and true count from every card seen since the shuffle |
| `decide` | tool | Basic strategy, or the index play when the count changes the decision (`booth/strategy.py`) |
| `visitor_notes` | tool | What Ace remembers about each visitor, from the toolkit's Redis |
| `play` | chain: prompt, then `ChatOpenAI` | Ace's move and its line, through the toolkit's gateway |

The model makes the move. It reads the whole table, where Ace plays this round (first, in the middle, or last, so it never takes a hand still being played as final), the count, the `decide` tool's advice and why, the options it has, what Ace remembers about the visitors, and Ace's record today (how its rounds ended when it went against the math, and when it followed it), and answers with its move and a line. The math is its advice, not its orders: `/play` shows **Move chosen by: the model**, and whether it went against the math. The record lets the model learn from its own results during the day; no screen shows it. If the model is slow, blocked, or answers with a move the table doesn't allow, Ace plays the math's advice with a stock line; if the booth cannot reach the agent, the booth plays the math itself. Up to release [v0.2.2](https://github.com/ezelanza/agent-blackjack-booth/releases/tag/v0.2.2), the math made every move and the model only wrote the line.

A turn is a **hard spot** when the count changes the play, the math says leave (with `rules.leave: true`), or Ace has a stiff hand (hard 12 to 16) against a dealer 7 through ace. That is about 1 of Ace's turns in 4. Then the agent asks the model to think carefully about the move, and the toolkit's router sends the request to the larger model. `/play` shows hard spot or routine while Ace decides, then the model that answered.

| Agent Toolkit | What the agent uses it for | Shown on `/play` |
|---|---|---|
| Gateway (LiteLLM) | One endpoint for every model, with the agent's own key, limited to `hybrid-router` | **Service**, **Move chosen by** |
| Hybrid Router | Picks the model for each move. In the EKS setup: `qwen3-4b` for routine plays, `llama-3-1-8b` for hard spots | **Model**, and **Hard spot** or **Routine** |
| Guardrails | Checks every request before the model sees it | **Guardrail: checked: content_safety** |
| Redis | Visitor profiles, Ace's recent rounds, and Ace's record against the math, for one booth day | Ace's table talk (the record is not shown) |
| Langfuse | One session per booth start (`booth <date> <id>`), one trace per round (`Round 12`) with each of Ace's moves inside it (`Ace's move`, `Ace's move (hard spot)`): prompt, reply, model, time. Warm-up turns are tagged `warm-up` | In Langfuse |
| Kubernetes on Intel® Xeon® processors | Runs the agent and the models | **Agent pod**, **Node** |

```mermaid
flowchart LR
    camera["Overhead camera"] --> booth["Booth PC<br/>table state, screens"]
    booth -- "table, on Ace's turn" --> agent["Agent<br/>LangChain: count, decide, notes, talk"]
    agent -- "call + line" --> booth
    subgraph toolkit["Intel® Agent Toolkit"]
        agent --> gateway["Gateway<br/>key, guardrail, router"]
        gateway --> models["qwen3-4b · llama-3-1-8b"]
        agent <--> redis[("Redis")]
        gateway -.-> langfuse["Langfuse"]
    end
```

## Configuration

Settings are in `booth-data/config.yaml`, created from [`config.example.yaml`](config.example.yaml) on the first start. Run `./booth.sh restart` after editing it.

| Setting | Default | Purpose |
|---|---|---|
| `vision.mode` | `camera` | The table the booth starts on. `camera` reads the real table; without a camera picture or the card model, the booth starts on the simulated table. `simulated` always starts there. `/play` switches while it runs |
| `vision.camera.width`, `height` | `1920`, `1080` | The picture size asked of the USB camera. The **Test detection** tab on `/train` shows the size it gives |
| `vision.read_by_zone` | `true` | Read each zone at the camera's full resolution, so overlapped cards keep enough pixels; `false` reads the whole frame at once |
| `table.players` | `Seat 1`, `Seat 2` | Visitor names on the real table; `/play` renames them while it runs |
| `table.agent_seat` | `2`, the last seat | Ace's seat, 0-based from the dealer's left: `0` plays first, `1` in the middle. **Ace plays** on `/play` sets it while the booth runs and saves it here: on the real table between rounds only (no cards out), and Ace swaps chairs with the visitor in that seat; the simulated table deals again with Ace there. It's the zone Ace's cards go in. The turn marker is read in any seat, so moving Ace needs no new training |
| `agent.url` | `null` | The agent service. `AGENT_URL` in `.env` overrides it. |
| `agent.ca_bundle` | `null` | PEM file to trust the cluster's self-signed certificate |
| `agent.timeout_seconds` | `20` | Time limit before the booth plays the math |
| `rules.*` | one deck, shuffled before every round, dealer stands on soft 17 | Table rules and scoring. `rules.shuffle_every_round: false` keeps the deck going between rounds until fewer than `rules.reshuffle_below` cards are left. `rules.tiebreak_total: false` drops the tiebreak by total |
| `simulation.*` | two visitors | Pace and visitors for the simulated table |
| `links` | Intel® Agent Toolkit (github.com/intel/agent-toolkit), Intel® Software Catalog (swcatalog.intel.com/developers) | The QR codes under the game on `/play`, "Build your own agent": a label, a note and a URL each. The booth draws them itself, no internet needed |

## Project layout

| Path | Contents |
|---|---|
| `booth/agent/` | The agent (`player.py`), its memory (`memory.py`), its service (`service.py`), and the booth's client for it (`remote.py`) |
| `booth/table.py`, `rules.py`, `strategy.py` | Round state, rules and scoring, basic strategy and index plays |
| `booth/vision/`, `booth/training/` | Camera, detection, zones, and training the detectors |
| `booth/server/` | The booth server and its pages |
| `booth/sim.py` | The simulated table |
| `booth.sh`, `Dockerfile`, `docker-compose*.yml` | The booth container |
| `scripts/connect_agent.sh` | Connects the booth to the agent on the cluster and tests the link |
| `deploy/` | The agent's image (`agent.Dockerfile`), and a manifest for a cluster with an ingress (`blackjack-agent.yaml`) |
| `deploy/eks/` | AWS EKS: the cluster, the toolkit settings, the agent's manifest, and the `cluster.sh` and `demo.sh` scripts |
| `tests/` | Rules, table, simulation, the agent, and its service. Run `pytest`. |
| `CHANGELOG.md` | What changed, by date and agent version |

Intel, the Intel logo and Xeon are trademarks of Intel Corporation or its subsidiaries.
