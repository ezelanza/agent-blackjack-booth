# Booth day: start and shut down

The same order every time gets Ace answering with the model before the first visitor sits down. The cluster is stopped between booth days, so each day starts it. Allow about 45 minutes.

You need the Mac with this repository and AWS access, and the booth PC (the Ubuntu NUC with the USB camera) with the booth connected and the table set up. First time: [deploy/eks/README.md](../deploy/eks/README.md), then [docs/install.md](install.md).

## Start

1. **Mac.** Sign in to AWS (a browser opens):

   ```bash
   aws sso login --profile AWSAdministratorAccess-902415107800
   ```

2. **Mac**, from the repository root. Start the cluster: about 30 minutes, and the nodes are billed from now.

   ```bash
   deploy/eks/cluster.sh up
   ```

   Expected at the end: under **Services the booth needs**, `ok` for `blackjack-booth`, `litellm`, `llm-inference`, `keycloak`, `langfuse`, and `istio-system`, then `platform-admin password: …`.

3. **Booth PC**, from the repository. Get the latest code and start the booth:

   ```bash
   ./booth.sh update
   ```

   It opens one Chrome window with the game, LiteLLM, and Langfuse, and prints `LiteLLM and Langfuse login:  user platform-admin   password …`.

4. **Booth PC.** Check the booth is ready:

   ```bash
   ./booth.sh check
   ```

   Each line is `ok`, or `check` with its fix: the container, the camera, the real table (camera picture and card model), playing on the real table, and the agent. Fix the `check` lines and run it again until it prints `Ready.` Then the one check by eye: open <http://localhost:8000/train?tab=test>, deal 3 overlapped cards in a seat and see all 3 read, then put the turn marker on Ace's spot and see it show on Ace's seat.

5. **Before visitors.** Open <http://localhost:8000/report> and click **Start over**, so the report counts only the day's visitors.

## Shut down

1. **Mac:** `deploy/eks/cluster.sh down`. The nodes drain in about 15 minutes. The control plane, EFS, and the load balancer stay, at about $3 per day.
2. **Booth PC:** `./booth.sh stop`.

## From a Mac on the Intel network

The Intel network blocks the cluster's load balancer, so a booth on it cannot reach the agent. Run the booth on the Mac instead, through `kubectl` tunnels, with `deploy/eks/demo.sh start`: [Run the booth from a Mac](../deploy/eks/README.md#run-the-booth-from-a-mac).

## Day-of problems

| Symptom | Fix |
|---|---|
| **Model: not used** (`LLM unavailable: APITimeoutError`) right after a start | Mac: `deploy/eks/cluster.sh tidy`. It warms the models and plays two real turns through the agent. |
| **Agent platform** shows a red dot, or `check` says `agent: no answer` | Mac: `deploy/eks/cluster.sh status`. A namespace `NOT READY`: run `deploy/eks/cluster.sh up` again. All `ok`: run `./booth.sh update` on the booth PC. Still red: run `deploy/eks/cluster.sh connect` and run the line it prints on the booth PC. |
| `check` says `agent: not connected` | Mac: `deploy/eks/cluster.sh connect`, then run the line it prints on the booth PC. |
| `check` says `playing on: the simulated table` | Click **Simulation** in the `/play` header. |
| `check` says `camera: none found`, or `real table: no picture from the camera` | Plug in the USB camera, then `./booth.sh restart`. |
| A yellow **⚠ … is between zones** on `/play` | Push that card fully into a player's spot or the dealer's spot. The warning goes away by itself, so there's no need to restart the round. |
| The login prints `Keycloak refuses it` | Mac: `deploy/eks/cluster.sh admin-password`, then `./booth.sh login` on the booth PC. |
| A step of `up` fails | Fix the cause it names and run `deploy/eks/cluster.sh up` again; every step is safe to repeat. More: [deploy/eks/README.md](../deploy/eks/README.md#stop-and-start). |
