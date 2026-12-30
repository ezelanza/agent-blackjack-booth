# AGENTS.md

Instructions for coding agents (Claude Code, Codex, Cursor) working in this repository.

Beat the Agent is a booth demo: visitors play blackjack with real cards next to Ace, a LangChain agent that counts cards. The booth (camera, table state, pages) runs in a container on an Ubuntu booth PC; the agent runs on Intel® Agent Toolkit on an AWS EKS cluster.

## Layout

| Path | Contents |
|---|---|
| `booth/` | The booth: `table.py` (round state), `rules.py`, `strategy.py`, `sim.py`, `vision/`, `training/`, `server/` (FastAPI app and pages in `server/static/`) |
| `booth/agent/` | The agent: `player.py`, `memory.py`, `service.py`, and the booth's client `remote.py`. Built into its own image |
| `booth.sh` | Starts, stops, and checks the booth container |
| `container/` | The booth's container: Dockerfile, compose file, example config |
| `scripts/` | `connect_agent.sh` (booth PC to agent), `open_screens.sh`, `platform_login.sh`, camera and model helpers |
| `deploy/agent.Dockerfile`, `deploy/blackjack-agent.yaml` | The agent's image, and a manifest for a cluster with an ingress |
| `deploy/eks/` | The EKS cluster: `cluster.sh`, `demo.sh`, `agent.yaml`, `cluster.yaml`, `booth_settings.py`, Toolkit Manager patches |
| `tests/` | pytest suite |
| `README.md`, `docs/` (`install.md`, `booth-day.md`, `reference.md`), `deploy/eks/README.md`, `deploy/eks/reference.md` | The docs the owner runs from |
| `CHANGELOG.md` | Changes by date and agent version, newest first |

## Commands

| Command | Where | What it does |
|---|---|---|
| `pytest` | Mac | Runs the tests (after `python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"`) |
| `node --check booth/server/static/*.js` | Mac | Checks the page scripts parse |
| `./booth.sh start`, `stop`, `restart`, `update`, `check`, `status`, `logs`, `screens`, `login`, `run …` | Booth PC | The booth container. `./booth.sh` alone prints the list |
| `scripts/connect_agent.sh [load-balancer] [token]` | Booth PC | Connects the booth to the agent and tests the link |
| `deploy/eks/cluster.sh create`, `connect`, `up`, `down`, `status`, `install`, `agent`, `tidy`, `admin-password`, `ecr-keep`, `undeploy <model>`, `new-demo <name> [model…]`, `links`, `tls` | Mac or the Booth Ops instance | The EKS cluster. `deploy/eks/cluster.sh` alone prints the list. `new-demo` makes an isolated namespace for another demo; `links` lists the platform pages; `tls` renews the domain's certificate |
| `deploy/eks/demo.sh start`, `toolkit`, `stop`, `status`, `calls`, `browser`, `trust-ca` | Mac | Runs the booth on the Mac through `kubectl` tunnels; `toolkit` opens only the toolkit (LiteLLM, Langfuse, API on localhost:4000), no booth |

The day-of routine: [docs/booth-day.md](docs/booth-day.md). The skill `.claude/skills/booth-ops` runs it.

## Rules

- **Never start the booth on the Mac.** `./booth.sh start`, `restart`, `update`, and `deploy/eks/demo.sh start` trigger the camera permission prompt. The booth runs on the NUC. On the Mac, run only `pytest` and `node --check booth/server/static/*.js`; the owner tries changes on the NUC.
- **Cluster commands cost money**, about $4/hour while the nodes run. Don't run `deploy/eks/cluster.sh up`, `create`, or `install` unless the owner asks. `agent` is part of an agent change (below). Read-only checks (`status`) are fine when asked about the cluster.
- **An agent change** (anything in `booth/agent/`):
  1. Bump the image tag in both `deploy/eks/agent.yaml` and `deploy/blackjack-agent.yaml` (same version).
  2. Add a `CHANGELOG.md` entry, newest first: `## <date> (agent x.y.z)`.
  3. Release it without being asked: the owner asks for the change, never for the deploy.
     - On the Mac: commit and push to `main`. The Booth Ops instance picks it up and deploys it if the cluster is up.
     - On the Booth Ops instance: commit, then run `deploy/eks/cluster.sh agent` if the nodes are up.
     - Cluster down: nothing more to do. The next `up` deploys the new version.
- **A manual fix made while starting the cluster** goes into `deploy/eks/cluster.sh` (or `booth.sh`) in the same change, so every start is the same.
- **Keep the docs current.** After each change, re-read `README.md`, `docs/`, and the `deploy/eks/` docs against the code, and fix what drifted. The owner runs from them. Every command, flag, path, and expected output in them must match the scripts.
- **Commit and push straight to `main`.** No branches. No `Co-Authored-By` or "Generated with" lines in commits.
- **Naming:** "Intel® Agent Toolkit", "Toolkit Manager", "Intel® Inference Toolkit", "Intel® Xeon® processors", always the full name with both marks, and "open source", never hyphenated. Old names appear only as "Formerly …".

Intel, the Intel logo and Xeon are trademarks of Intel Corporation or its subsidiaries.
