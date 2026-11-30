# Run the agent on AWS EKS

One command on a Mac builds an AWS EKS cluster with Intel® Xeon® processor nodes, installs Intel® Agent Toolkit on it with [Toolkit Manager](https://github.com/intel/toolkit-manager), and deploys the booth's agent. A second command prints the line that connects the booth PC to it.

![The booth PC, the load balancer, and the agent with Intel® Agent Toolkit on the EKS cluster](architecture.jpg)

Steps 1 and 2 run on the Mac, from the repository root. Step 3 runs on the booth PC. What each command does, and why: [reference.md](reference.md).

## 1. Prerequisites

- On the Mac: `aws` CLI v2, `eksctl`, `kubectl`, `helm`, `jq`, and Docker Desktop. `cluster.sh` names any missing tool before it starts (`brew install …`), and starts Docker Desktop itself when it needs it.
- An AWS role that can create EKS clusters, IAM roles, EFS file systems, and load balancers.
- A Hugging Face token with access to [meta-llama/Llama-3.1-8B-Instruct](https://huggingface.co/meta-llama/Llama-3.1-8B-Instruct), saved where `cluster.sh` reads it:

  ```bash
  mkdir -p ~/.blackjack-demo && (umask 077; echo "<your-hugging-face-token>" > ~/.blackjack-demo/hf_token)
  ```

- Signed in to AWS. With IAM Identity Center:

  ```bash
  aws sso login --profile AWSAdministratorAccess-902415107800
  ```

### Your own account and cluster

The examples use account `902415107800`, region `us-east-1`, cluster `blackjack-booth`, and the domain `blackjack.example.com`. `cluster.sh` and `demo.sh` read these variables; export the ones that differ before you run them:

| Variable | Default | Set it when |
|---|---|---|
| `AWS_PROFILE` | `AWSAdministratorAccess-902415107800` | You sign in with another AWS profile |
| `CLUSTER_REGION` | `us-east-1` | Your cluster runs in another region |
| `CLUSTER` | `blackjack-booth` | You named the cluster differently in `cluster.yaml` |
| `KUBE_CONTEXT` | The context `eksctl` or `aws eks update-kubeconfig` made for `CLUSTER` in `CLUSTER_REGION` | Your kubeconfig names it differently |
| `HF_TOKEN` | Read from `~/.blackjack-demo/hf_token` | You keep the Hugging Face token elsewhere |
| `TM_CONTAINER` | `toolkit-manager` | Your Toolkit Manager container has another name |
| `TM_CHECKOUT` | `/work/toolkit-manager`, or `/work/enterprise-ai-solutions` from before the rename | Your checkout is elsewhere under `/work` |
| `USE_INSTANCE_ROLE` (`cluster.sh`) | Not set | Set to `1` on an AWS instance that signs in with its own IAM role instead of `AWS_PROFILE` |
| `DOMAIN` (`demo.sh`) | `blackjack.example.com` | You use another domain |
| `CA_FILE` (`demo.sh`) | The gateway CA in Toolkit Manager's `env/local/logs/` | It is somewhere else |

Another cluster name or region also goes in `cluster.yaml` (`metadata.name`, `metadata.region`); `create` stops if the name there differs from `CLUSTER`. Another domain also needs editing in `booth_settings.py`, `agent.yaml`, `platform.yaml`, `container/docker-compose.yml`, `scripts/connect_agent.sh`, `scripts/open_screens.sh`, and `scripts/platform_login.sh`.

## 2. Create the cluster and deploy the agent

```bash
deploy/eks/cluster.sh create
```

It creates the cluster, prepares it, installs Agent Toolkit, and builds and deploys the agent ([each step](reference.md#what-create-does)). It takes about 1.5 hours, most of it model downloads, and the nodes are billed from the start. Every step checks what is already there: if one fails, fix the cause and run `create` again.

Expected, at the end:

```text
platform-admin password: <24 characters>
...
== On the booth PC, from the repository, run
  git pull && scripts/connect_agent.sh <load-balancer-name> <agent-token>
```

Keep that last line for step 3. If `create` also printed `updated deploy/eks/gateway-ca.pem`, the cluster has a new root CA. Commit and push it, so the booth PC gets it with `git pull`:

```bash
git add deploy/eks/gateway-ca.pem && git commit -m "gateway-ca.pem for the new cluster" && git push
```

Check it:

```bash
deploy/eks/cluster.sh status
```

Expected: under **Services the booth needs**, `ok` for `blackjack-booth`, `litellm`, `llm-inference`, `keycloak`, `langfuse`, and `istio-system`.

## 3. Start the booth and connect it

On the booth PC, an Ubuntu computer with Docker (with Docker Compose), git, access to this repository, and a USB camera. Its network must allow outbound HTTPS to the cluster's load balancer; the Intel network blocks it.

```bash
git clone https://github.com/ezelanza/agent-blackjack-booth.git
cd agent-blackjack-booth
./booth.sh start
```

The first start builds the container: it downloads about 2.5 GB and takes a few minutes. Then run the line from step 2. To print it again, run `deploy/eks/cluster.sh connect` on the Mac.

```bash
git pull && scripts/connect_agent.sh <load-balancer-name> <agent-token>
```

Expected: `Connected.` The script writes the agent's address, token, and the cluster's CA into the booth's settings ([what it writes](reference.md#what-connect_agentsh-writes)) and restarts the booth. With Chrome or Chromium installed, the restart opens one window with the game, LiteLLM, and Langfuse, and prints the `platform-admin` login for LiteLLM and Langfuse.

Open <http://localhost:8000/play>. After Ace's next turn, **Agent platform** shows a green dot, **Move chosen by: the model**, the agent's pod, and the model that answered.

Next: set up the real table with [docs/install.md](../../docs/install.md).

## Stop and start

The cluster runs only for booth days. The day's routine, with the booth PC: [docs/booth-day.md](../../docs/booth-day.md).

```bash
deploy/eks/cluster.sh down     # stop the nodes, about 15 minutes to drain
deploy/eks/cluster.sh up       # start them again, about 30 minutes
deploy/eks/cluster.sh status   # nodes, and the services the booth needs
deploy/eks/cluster.sh connect  # print the booth PC's connect line; refresh gateway-ca.pem
deploy/eks/cluster.sh install  # rerun the install, after a settings change, with the nodes running
deploy/eks/cluster.sh tidy     # remove duplicate models, restart the agent, warm the models and the agent
deploy/eks/cluster.sh agent    # after a code change: build, push, and deploy the image named in agent.yaml
deploy/eks/cluster.sh admin-password   # set the platform-admin password from the agent's token
deploy/eks/cluster.sh ecr-keep # keep only the newest 5 agent images in ECR (agent does it after each push)
deploy/eks/cluster.sh undeploy qwen2-5-coder-14b   # stop serving a model, before replacing it
```

`down` stops the Toolkit Manager container and scales both node groups to 0. The control plane, load balancer, and storage stay, at about $3 per day ([cost](reference.md#cost)).

`up` signs in to AWS if needed (a browser opens), starts Docker Desktop, repairs what a stop breaks ([each step](reference.md#what-up-does)), reruns the install, and sets the `platform-admin` password. If a step fails, fix the cause and run `up` again. When it ends, `status` reports `ok` for `blackjack-booth`, `litellm`, `llm-inference`, `keycloak`, `langfuse`, and `istio-system`.

## Run the booth from a Mac

The Intel network blocks the cluster's load balancer, so from it the booth runs on the Mac and reaches the cluster through `kubectl` tunnels. `.env` in the repository needs these two lines, with the token from `~/.blackjack-agent-token`:

```text
AGENT_URL=http://host.docker.internal:18081
AGENT_TOKEN=<token>
```

Then:

```bash
deploy/eks/demo.sh trust-ca   # once: trust the cluster's certificate in the macOS keychain
deploy/eks/demo.sh start
```

`start` signs in to AWS if needed, opens three tunnels that restart on their own if they drop, starts the booth, checks that the booth reaches the agent, and opens a Chrome window with three tabs:

| Tab | What it shows |
|---|---|
| `http://localhost:8000/play` | The game |
| `https://litellm-ui.blackjack.example.com/ui/` | LiteLLM. **Logs** lists each of the agent's calls under the key `blackjack-booth-agent`. |
| `https://langfuse.blackjack.example.com/` | Langfuse traces |

Sign in to LiteLLM and Langfuse as `platform-admin`, with the password `cluster.sh admin-password` (and `up`) prints and saves in `~/.blackjack-demo/platform-admin-password`.

```bash
deploy/eks/demo.sh status    # tunnels, booth, and agent
deploy/eks/demo.sh calls     # the agent's recent calls in LiteLLM
deploy/eks/demo.sh browser   # reopen the browser window
deploy/eks/demo.sh stop      # close the tunnels; ./booth.sh stop stops the booth
```

After a reboot or a long sleep, run `deploy/eks/demo.sh start` again. It opens the AWS sign-in page when the SSO session (usually 8 to 12 hours) has expired. The tunnels and the browser window: [reference.md](reference.md#run-the-booth-from-a-mac-tunnels-and-browser).

<details><summary><b>Something went wrong?</b></summary>

| Problem | Fix |
|---|---|
| `Missing on this machine: …` | Install the tools it names (`brew install …`), then run the command again. |
| `deploy/eks/cluster.yaml names the cluster …, but CLUSTER is …` | Set `CLUSTER` to the name in `cluster.yaml`, or edit `cluster.yaml`. |
| `The cluster has no nodes: it is stopped` | The cluster exists and is stopped. Run `deploy/eks/cluster.sh up`. |
| `No kubectl context for cluster blackjack-booth in us-east-1` | Run `aws eks update-kubeconfig --name blackjack-booth --region us-east-1`, or set `KUBE_CONTEXT`. |
| `Expected 2 model nodes` | The `xeon` node group is not at 2 nodes. Run `eksctl scale nodegroup --cluster blackjack-booth --name xeon --nodes 2`, then the same command again. |
| `<patch>: no version of this patch applies` | Toolkit Manager or Intel® Inference Toolkit changed where the patch edits it. Check whether it is fixed upstream; if not, add an updated version to `toolkit-manager-patches/` ([patches](reference.md#toolkit-manager-patches)), then run the command again. |
| `llama-3-1-8b` does not download | The Hugging Face token is missing or has no access to Llama 3.1 8B. Check `~/.blackjack-demo/hf_token`, then run the command again. |
| Langfuse or Loki logs `No writable volumes` | `seaweedfs-max-volumes.patch` was not applied ([patches](reference.md#toolkit-manager-patches)). Run `deploy/eks/cluster.sh install` again and check that it prints `applied seaweedfs-max-volumes.patch` or no patch error. |
| `status` shows `keycloak` `NOT READY` and logins fail | Run `deploy/eks/cluster.sh install`. It puts back Keycloak's pod security level ([Keycloak](reference.md#keycloaks-pod-security-level)). |
| `The gateway has no load balancer yet` | Run `deploy/eks/cluster.sh status`; once `istio-system` and the gateway are up, run `connect` again. |
| `connect_agent.sh`: `no answer from … on port 443` | The network blocks the load balancer, or the cluster is stopped. Use another network, or [run the booth from a Mac](#run-the-booth-from-a-mac). |
| `connect_agent.sh`: `the agent refused the token given` | The token changed. Run `deploy/eks/cluster.sh connect` on the Mac and use the line it prints. |
| **Model: not used** (`LLM unavailable: APITimeoutError`) on `/play` right after a start | The first calls with the agent's long prompt are slow. Run `deploy/eks/cluster.sh tidy`: it warms the models and plays two real turns through the agent. |

</details>

Intel, the Intel logo and Xeon are trademarks of Intel Corporation or its subsidiaries.
