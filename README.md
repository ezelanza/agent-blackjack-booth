# Beat the Agent: Blackjack Booth Demo

Visitors play blackjack with real cards next to an AI agent, Ace. Everyone plays against the house dealer, and there are no bets. Ace counts cards. Each round, a visitor beats Ace by finishing with a better result.

An overhead camera reads the cards, so nobody types during play. Ace is a LangChain agent on [Intel® Agent Toolkit](https://github.com/intel/agent-toolkit). The math makes its calls; a model writes its table talk through the toolkit's gateway, router, and guardrails; and the toolkit's Redis holds its memory.

## Install

| Part | Where it runs | Guide |
|---|---|---|
| 1. Run the booth; it plays on a simulated table until the camera is set up | Any computer with Docker | [Below](#1-run-the-booth) |
| 2. Deploy the agent on Agent Toolkit | A Kubernetes cluster | [deploy/eks/README.md](deploy/eks/README.md) |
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

Expected: the `booth` service is `healthy`. Then open <http://localhost:8000/play>. The booth plays on the real table, but without a camera it starts on the simulated one, and the header says why. A simulated dealer deals to two simulated visitors and stops on Ace's turn. Ace's call appears in large letters, with a button to carry it out.

### 2. Deploy the agent

Follow [deploy/eks/README.md](deploy/eks/README.md). It creates an AWS EKS cluster, installs Agent Toolkit with Toolkit Manager, and deploys the agent. On a cluster that already runs Agent Toolkit, follow its step 5 only, with your own image registry.

Then connect the booth to the agent, on a network that allows outbound HTTPS to the cluster's load balancer:

```bash
scripts/connect_agent.sh
```

The script asks for the agent's token (printed in the guide's step 5) and checks it with the agent. It then writes the agent's address, token, and load balancer IP to `.env`, trusts the cluster's root CA (`deploy/eks/gateway-ca.pem`), restarts the booth, and tests the link. It stops with the reason at the first step that fails. For another cluster, pass its load balancer: `scripts/connect_agent.sh <dns-name-or-ip>`, and replace `deploy/eks/gateway-ca.pem` with that cluster's `env/local/logs/toolkit-manager-ca.crt` (`ai-solutions-ca.crt` on installs from before the rename).

What it sets:

| Setting | Value | Why |
|---|---|---|
| `AGENT_URL` in `.env` | `https://agent.blackjack.example.com` | The agent's route on the gateway |
| `AGENT_TOKEN` in `.env` | The agent's token | The agent refuses requests without it |
| `AGENT_HOST_IP` in `.env` | The load balancer's IP | `booth.sh` then adds `docker-compose.agent.yml`, which maps the agent's name inside the container. A container does not read the computer's `/etc/hosts`. |
| `agent.ca_bundle` in `booth-data/config.yaml` | `gateway.pem` | The gateway's certificate is signed by the cluster's own root CA |

Check it: on `/play`, after Ace's next turn, **Agent platform** shows a green dot and **Decided by: the agent's decide tool**, the agent's pod, and the model that wrote Ace's line.

On the booth PC (Ubuntu, with Chrome or Chromium), `./booth.sh start` opens the game, LiteLLM, and Langfuse in one browser window, once `scripts/connect_agent.sh` has run. `./booth.sh screens` opens it again.

From a Mac on a network that blocks the cluster's load balancer, `deploy/eks/demo.sh start` opens tunnels to the cluster, starts the booth, and opens the game, LiteLLM, and Langfuse in one browser window.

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

Open `http://<booth-pc>:8000`. The home page links to every page, and every other page has a **☰ Menu** button in its bottom-right corner.

| Page | For |
|---|---|
| `http://<booth-pc>:8000/` | Home: links to every page, and whether the agent platform is up |
| `http://<booth-pc>:8000/play` | The game, for the TV: the real table or the simulated one (the **Simulation** button), Ace's call, the scoreboard, player names, and the agent platform's status |
| `http://<booth-pc>:8000/dealer` | The dealer screen: the next step and any misread |
| `http://<booth-pc>:8000/camera` | What the camera sees, with detections |
| `http://<booth-pc>:8000/setup`, `/detect`, `/train` | Before the booth opens: zones, detection test, training |

## How a round works

1. The dealer deals two face-up cards to each player and one to the dealer. There is no hole card. Ace sits in the last seat.
2. Each visitor in turn says **one more** (take a card) or **stay**. The dealer deals the cards; nothing else is needed. A visitor over 21 busts and loses the round, and `/play` shows it.
3. When the visitors are done, the dealer puts the turn marker on Ace's spot. `/play` shows Ace's call, one more or stay, and the dealer carries it out. After each card, Ace calls again.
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

## How the agent works

Ace is a [LangChain](https://python.langchain.com) agent (`booth/agent/player.py`). On each turn it runs three tools and one model call:

| Step | LangChain piece | What it does |
|---|---|---|
| `count_cards` | tool | Hi-Lo running and true count from every card seen since the shuffle |
| `decide` | tool | Basic strategy, or the index play when the count changes the decision (`booth/strategy.py`) |
| `visitor_notes` | tool | What Ace remembers about each visitor, from the toolkit's Redis |
| `talk` | chain: prompt, then `ChatOpenAI` | Ace's line of table talk, through the toolkit's gateway |

The `decide` tool makes every call. The model only writes Ace's line, and never changes the call. If the model is slow or blocked, Ace says a stock line; if the booth cannot reach the agent, the booth plays the math itself.

A turn is a **hard spot** when the count changes the play, the math says leave (with `rules.leave: true`), or Ace has a stiff hand (hard 12 to 16) against a dealer 7 through ace. That is about 1 of Ace's turns in 4. Then the agent asks for a careful line, and the toolkit's router sends the request to the larger model. `/play` shows hard spot or routine while Ace decides, then the model that answered.

| Agent Toolkit | What the agent uses it for | Shown on `/play` |
|---|---|---|
| Gateway (LiteLLM) | One endpoint for every model, with the agent's own key, limited to `hybrid-router` | **Service**, **Decided by** |
| Hybrid Router | Picks the model for each line. In the EKS setup: `qwen3-4b` for routine plays, `llama-3-1-8b` for hard spots | **Model**, and **Hard spot** or **Routine** |
| Guardrails | Checks every request before the model sees it | **Guardrail: checked: content_safety** |
| Redis | Visitor profiles and Ace's recent rounds, for one booth day | Ace's table talk |
| Langfuse | A trace for each model call: prompt, reply, model, time | In Langfuse |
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
| `vision.camera.width`, `height` | `1920`, `1080` | The picture size asked of the USB camera. `/detect` shows the size it gives |
| `vision.read_by_zone` | `true` | Read each zone at the camera's full resolution, so overlapped cards keep enough pixels; `false` reads the whole frame at once |
| `table.players` | `Seat 1`, `Seat 2` | Visitor names on the real table; `/play` renames them while it runs |
| `agent.url` | `null` | The agent service. `AGENT_URL` in `.env` overrides it. |
| `agent.ca_bundle` | `null` | PEM file to trust the cluster's self-signed certificate |
| `agent.timeout_seconds` | `20` | Time limit before the booth plays the math |
| `rules.*` | one deck, dealer stands on soft 17 | Table rules and scoring |
| `simulation.*` | two visitors | Pace and visitors for the simulated table |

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
