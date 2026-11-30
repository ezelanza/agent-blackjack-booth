---
name: booth-ops
description: Start, stop, check, or diagnose the blackjack booth and its EKS cluster. Use when asked to bring the booth up or shut it down ("bring the booth up for tomorrow", "shut the booth down"), whether the cluster is up ("is the cluster up"), why Ace plays local math or the model is not used ("why is Ace playing local math"), or to connect the booth PC to the agent.
---

# Booth ops

Runs the booth day from [docs/booth-day.md](../../../docs/booth-day.md) by calling the scripts. Never copy a script's internals into commands; if a script lacks a step, say so and propose the change to the script.

## Cost and permission

- The cluster costs about $4/hour while the nodes run. Run `deploy/eks/cluster.sh up`, `create`, `install`, or `agent` only when the user asks for that start or deploy. `down` stops the cost; confirm before running it during a booth day.
- The AWS SSO login opens a browser. Don't run it yourself: ask the user to run `! aws sso login --profile AWSAdministratorAccess-902415107800`, then continue.
- Never start the booth on the Mac (camera permission prompt). `./booth.sh` commands run on the booth PC: give the user the command to run there, or run it over SSH only if the user gives the host.

## Start

1. Ask the user to sign in (above). Check with `aws sts get-caller-identity --profile AWSAdministratorAccess-902415107800`.
2. Mac: `deploy/eks/cluster.sh up` (about 30 minutes; run it in the background and wait for it to exit).
   Done when `status` at the end shows `ok` for `blackjack-booth`, `litellm`, `llm-inference`, `keycloak`, `langfuse`, and `istio-system`, and `platform-admin password: …` is printed. A step that fails: fix the cause it names, run `up` again.
3. Booth PC: `./booth.sh update`. Prints `LiteLLM and Langfuse login:  user platform-admin   password …`.
4. Booth PC: `./booth.sh check` until `Ready.`. Each `check` line names its fix. Then remind the user of the check by eye it prints.
5. Remind the user: **Start over** on `/report` before visitors.

## Shut down

1. Mac: `deploy/eks/cluster.sh down` (nodes drain in about 15 minutes; about $3/day remains for the control plane, EFS, and the load balancer).
2. Booth PC: `./booth.sh stop`.

## Is the cluster up?

Mac: `deploy/eks/cluster.sh status`. Under **Nodes**, three nodes `Ready` means it runs; no nodes means it is stopped. Under **Services the booth needs**, each namespace is `ok (<n> pods)`, `no pods`, or `NOT READY` with the failing pods.

## Symptom to command

| Symptom | Run |
|---|---|
| `/play` **Move chosen by** says **booth (local math)**, red dot on **Agent platform** | Mac: `deploy/eks/cluster.sh status`. Nodes stopped: `up` (ask first). `NOT READY`: `up` again. All `ok`: `deploy/eks/cluster.sh connect`, then the user runs the printed line on the booth PC. |
| `./booth.sh check`: `agent: not connected` | Mac: `deploy/eks/cluster.sh connect`; the user runs `git pull && scripts/connect_agent.sh <lb> <token>` on the booth PC. |
| `connect` printed `updated deploy/eks/gateway-ca.pem` | Commit and push the file, then the booth PC's `git pull` gets it. |
| **Model: not used** (`LLM unavailable: APITimeoutError`) after a start | Mac: `deploy/eks/cluster.sh tidy`. |
| `connect_agent.sh`: `no answer from … on port 443` | The booth PC's network blocks the load balancer (the Intel network does), or the cluster is stopped. Check `status`; on the Intel network use `deploy/eks/demo.sh start` on a Mac (see docs/booth-day.md). |
| Login prints `Keycloak refuses it` | Mac: `deploy/eks/cluster.sh admin-password`. |
| `status`: `keycloak` `NOT READY` | Mac: `deploy/eks/cluster.sh install` (ask first). |
| `./booth.sh check`: `camera: none found` or `real table: …` | The user plugs in the camera, then `./booth.sh restart` on the booth PC. |
| `./booth.sh check`: `playing on: the simulated table` | The user clicks **Simulation** on `/play`. |

More fixes: the "Something went wrong?" table in [deploy/eks/README.md](../../../deploy/eks/README.md).
