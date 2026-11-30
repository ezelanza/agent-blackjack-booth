# Beat the Agent: Blackjack Booth Demo

Visitors play blackjack with real cards next to an AI agent, Ace. Everyone plays against the house dealer, and there are no bets. Ace counts cards. Each round, a visitor beats Ace by finishing with a better result.

An overhead camera reads the cards, so nobody types during play. Ace is a LangChain agent on [Intel® Agent Toolkit](https://github.com/intel/agent-toolkit). A model makes its moves, with the card-counting math as its advice, through the toolkit's gateway, router, and guardrails; and the toolkit's Redis holds its memory.

## Set up the booth

Four parts, in this order. The agent comes first, so the booth has something to connect to.

| Part | Where it runs | Guide |
|---|---|---|
| 1. Deploy the agent on AWS: one command, `deploy/eks/cluster.sh create` | A Mac (macOS, Homebrew, Docker Desktop) signed in to AWS | [deploy/eks/README.md](deploy/eks/README.md) |
| 2. Start the booth and connect it to the agent: paste the one line `create` prints | The booth PC: Ubuntu, Docker, git, a USB camera | [deploy/eks/README.md, step 2](deploy/eks/README.md#2-start-the-booth-and-connect-it) |
| 3. Set up the real table: camera zones, card detection, the detectors for your deck and turn marker | The booth PC | [docs/install.md](docs/install.md) |
| 4. Run the booth on the day: start the cluster, check, open, shut down | The Mac and the booth PC | [docs/booth-day.md](docs/booth-day.md) |

Until the camera and the card model are ready, the booth starts on a simulated table, and **Simulation** in the `/play` header switches between the two.

## The booth's pages

Open `http://<booth-pc>:8000`, with the booth PC's IP address, from any device on the same network. The home page links to every page, and every other page has a **☰ Menu** button in its bottom-right corner.

| Page | For |
|---|---|
| `/` | Home: links to every page, and whether the agent platform is up |
| `/play` | The game, for the TV: Ace's call, the dealer's next step, the scoreboard, player names, the agent platform's status, and the **Simulation** and **Ace plays: 1st · 2nd · 3rd** switches ([details](docs/reference.md#the-play-page)) |
| `/camera` | What the camera sees, with detections |
| `/report` | How many people played, how they did against Ace, and the agent's calls. **Start over** after testing. |
| `/train` | Before the booth opens: **Set up the table**, with tabs to draw the zones, test detection, and train the detectors |

## How it works

The booth PC runs the table side in one container: the camera, card detection, the round, and the pages. On Ace's turn it sends the table to the agent on the cluster. The agent counts the cards, works out the math's advice, reads its notes on the visitors, and asks a model for the move through the toolkit's gateway; the booth shows the call on `/play`, and the dealer carries it out. If the booth cannot reach the agent, it plays the math itself. The agent and the models run on Kubernetes nodes with Intel® Xeon® processors.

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

<details><summary><b>If something goes wrong</b></summary>

| Problem | Fix |
|---|---|
| `Cannot connect to the Docker daemon` | Start Docker Desktop, or `sudo systemctl start docker` on Linux. |
| The booth is not `healthy` in `./booth.sh status` | Read `./booth.sh logs`. A typing error in `booth-data/config.yaml` stops the booth. |
| **Agent platform** shows a red dot, and **Move chosen by** says **booth (local math)** | The booth cannot reach the agent. On the Mac: `deploy/eks/cluster.sh status`, then `deploy/eks/cluster.sh connect` and run the line it prints on the booth PC. |
| **Model: not used** with a reason | The agent answered, but its model did not: a timeout, the guardrail, or the gateway. Right after a cluster start, run `deploy/eks/cluster.sh tidy` on the Mac. |
| Other devices cannot open the pages | Use the booth PC's IP address, not `localhost`, and allow port 8000. |

More day-of problems: [docs/booth-day.md](docs/booth-day.md#day-of-problems).

</details>

## Reference

| Page | Contents |
|---|---|
| [docs/reference.md](docs/reference.md) | How a round works, scoring and the tiebreak, how the agent works, the `/play` page, `booth.sh` commands, configuration, project layout |
| [deploy/eks/reference.md](deploy/eks/reference.md) | What `cluster.sh` does and sets, the Toolkit Manager patches, Keycloak, cost, the files in `deploy/eks/` |
| [CHANGELOG.md](CHANGELOG.md) | What changed, by date and agent version |
| [AGENTS.md](AGENTS.md) | Rules and commands for coding agents working in this repository |

Intel, the Intel logo and Xeon are trademarks of Intel Corporation or its subsidiaries.
