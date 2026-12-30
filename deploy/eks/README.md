# Run the agent on AWS EKS

One command on a Mac builds an AWS EKS cluster with Intel® Xeon® processor nodes, installs Intel® Agent Toolkit on it with [Toolkit Manager](https://github.com/intel/toolkit-manager), and deploys the booth's agent. It ends by printing one line to paste on the booth PC, which starts the booth and connects it.

![The booth PC, the load balancer, and the agent with Intel® Agent Toolkit on the EKS cluster](architecture.jpg)

Step 1 runs on a Mac (macOS, with Homebrew and Docker Desktop), from the repository root. Step 2 runs on the booth PC. What each command does, and why: [reference.md](reference.md).

## 1. Create the cluster and deploy the agent

You need:

- An AWS account you are signed in to with the AWS CLI (`aws configure`, or `aws configure sso` and `aws sso login`), with a role that can create EKS clusters, IAM roles, EFS file systems, and load balancers.
- A Hugging Face token with access to [meta-llama/Llama-3.1-8B-Instruct](https://huggingface.co/meta-llama/Llama-3.1-8B-Instruct). `create` asks for it once and saves it in `~/.blackjack-demo/hf_token`.

Then run one command:

```bash
deploy/eks/cluster.sh create
```

It installs any missing tool with Homebrew (`aws`, `eksctl`, `kubectl`, `helm`, `jq`), starts Docker Desktop when it needs it, creates the cluster, installs Agent Toolkit, and builds and deploys the agent ([each step](reference.md#what-create-does)). It takes about 1.5 hours, most of it model downloads, and the nodes are billed from the start. Every step checks what is already there: if one fails, fix the cause and run `create` again.

Expected, at the end: `ok` for every service the booth needs, `platform-admin password: <24 characters>`, and one line for the booth PC:

```text
== On the booth PC (Ubuntu with Docker and git), paste this one line

[ -d agent-blackjack-booth ] || git clone https://github.com/…/agent-blackjack-booth.git; cd agent-blackjack-booth && git pull && scripts/connect_agent.sh <load-balancer> <token> <ca>
```

To print the line again: `deploy/eks/cluster.sh connect`.

## 2. Start the booth and connect it

On the booth PC, an Ubuntu computer with Docker (with Docker Compose), git, access to this repository, and a USB camera. Its network must allow outbound HTTPS to the cluster's load balancer; the Intel network blocks it.

Paste the line from step 1. It gets the code, writes the agent's address, token, and the cluster's CA into the booth's settings ([what it writes](reference.md#what-connect_agentsh-writes)), and starts the booth. The first start builds the container: it downloads about 2.5 GB and takes a few minutes.

Expected: `Connected.` With Chrome or Chromium installed, the booth opens one window with the game, LiteLLM, and Langfuse, and prints the `platform-admin` login. Then:

```bash
./booth.sh check
```

Expected: every line `ok`, with the agent `up`. On <http://localhost:8000/play>, after Ace's next turn, **Agent platform** shows a green dot and **Move chosen by: the model**.

Next: set up the real table with [docs/install.md](../../docs/install.md).

### Your own account and cluster

`cluster.sh` uses the AWS sign-in you have: `AWS_PROFILE` when it is set, otherwise the default credentials. The defaults are region `us-east-1`, cluster `blackjack-booth`, and the domain `blackjack.example.com`. Export a variable before you run `cluster.sh` or `demo.sh` to change one:

| Variable | Default | Set it when |
|---|---|---|
| `AWS_PROFILE` | Not set: the default credentials | You sign in with a named AWS profile |
| `CLUSTER_REGION` | `us-east-1` | Your cluster runs in another region |
| `CLUSTER` | `blackjack-booth` | You named the cluster differently in `cluster.yaml` |
| `KUBE_CONTEXT` | The context `eksctl` or `aws eks update-kubeconfig` made for `CLUSTER` in `CLUSTER_REGION` | Your kubeconfig names it differently |
| `HF_TOKEN` | Read from `~/.blackjack-demo/hf_token` | You keep the Hugging Face token elsewhere |
| `TM_CONTAINER` | `toolkit-manager` | Your Toolkit Manager container has another name |
| `TM_CHECKOUT` | `/work/toolkit-manager`, or `/work/enterprise-ai-solutions` from before the rename | Your checkout is elsewhere under `/work` |
| `USE_INSTANCE_ROLE` (`cluster.sh`) | Not set | Set to `1` on an AWS instance that signs in with its own IAM role |
| `DOMAIN` (`demo.sh`) | `blackjack.example.com` | You use another domain |
| `CA_FILE` (`demo.sh`) | The gateway CA in Toolkit Manager's `env/local/logs/` | It is somewhere else |

Another cluster name or region also goes in `cluster.yaml` (`metadata.name`, `metadata.region`); `create` stops if the name there differs from `CLUSTER`. Another domain also needs editing in `booth_settings.py`, `agent.yaml`, `platform.yaml`, `container/docker-compose.yml`, `scripts/connect_agent.sh`, `scripts/open_screens.sh`, and `scripts/platform_login.sh`.

## Stop and start

The cluster runs only for booth days. The day's routine, with the booth PC: [docs/booth-day.md](../../docs/booth-day.md).

```bash
deploy/eks/cluster.sh down     # stop the nodes, about 15 minutes to drain
deploy/eks/cluster.sh up       # start them again, about 30 minutes
deploy/eks/cluster.sh status   # nodes, and the services the booth needs
deploy/eks/cluster.sh connect  # print the booth PC's one-line connect
deploy/eks/cluster.sh install  # rerun the install, after a settings change, with the nodes running
deploy/eks/cluster.sh tidy     # remove duplicate models if any, restart the agent, warm the models and the agent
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
| `Missing on this machine: …` | Homebrew is not installed, or could not install them. Install the tools it names, then run the command again. |
| `Not signed in to AWS` | Sign in with `aws configure`, or `aws configure sso` and `aws sso login`, then run the command again. |
| `connect_agent.sh`: `the CA in the line is not a certificate` | Part of the line was lost when copying. Run `deploy/eks/cluster.sh connect` on the Mac and copy the whole line. |
| `deploy/eks/cluster.yaml names the cluster …, but CLUSTER is …` | Set `CLUSTER` to the name in `cluster.yaml`, or edit `cluster.yaml`. |
| `The cluster has no nodes: it is stopped` | The cluster exists and is stopped. Run `deploy/eks/cluster.sh up`. |
| `No kubectl context for cluster blackjack-booth in us-east-1` | Run `aws eks update-kubeconfig --name blackjack-booth --region us-east-1`, or set `KUBE_CONTEXT`. |
| `Expected 2 model nodes after 10 minutes` | The `xeon` node group is not at 2 nodes. (A third node for a few minutes after a start is normal: AWS replaces a node when a zone is out of capacity or rebalances zones, and the script waits for it.) Run `eksctl scale nodegroup --cluster blackjack-booth --name xeon --nodes 2`, then the same command again. |
| `<patch>: no version of this patch applies` | Toolkit Manager or Intel® Inference Toolkit changed where the patch edits it. Check whether it is fixed upstream; if not, add an updated version to `toolkit-manager-patches/` ([patches](reference.md#toolkit-manager-patches)), then run the command again. |
| `llama-3-1-8b` does not download | The Hugging Face token is missing or has no access to Llama 3.1 8B. Check `~/.blackjack-demo/hf_token`, then run the command again. |
| Langfuse or Loki logs `No writable volumes` | `seaweedfs-max-volumes.patch` was not applied ([patches](reference.md#toolkit-manager-patches)). Run `deploy/eks/cluster.sh install` again and check that it prints `applied seaweedfs-max-volumes.patch` or no patch error. |
| `status` shows `keycloak` `NOT READY` and logins fail | Run `deploy/eks/cluster.sh install`. It puts back Keycloak's pod security level ([Keycloak](reference.md#keycloaks-pod-security-level)). |
| `The gateway has no load balancer yet` | Run `deploy/eks/cluster.sh status`; once `istio-system` and the gateway are up, run `connect` again. |
| `connect_agent.sh`: `no answer from … on port 443` | The network blocks the load balancer, or the cluster is stopped. Use another network, or [run the booth from a Mac](#run-the-booth-from-a-mac). |
| `connect_agent.sh`: `the agent refused the token given` | The token changed. Run `deploy/eks/cluster.sh connect` on the Mac and use the line it prints. |
| **Model: not used** (`LLM unavailable: APITimeoutError`) on `/play` right after a start | The first calls with the agent's long prompt are slow. Run `deploy/eks/cluster.sh tidy`: it warms the models and plays two real turns through the agent. |

</details>

## Use the toolkit without the booth

The cluster is also a place to build and try other demos on Intel® Agent Toolkit. The booth keeps working, with or without the booth PC connected.

With a real domain, the platform's pages and API open from any browser. In Booth Ops, type `links`: it lists LiteLLM (models, keys, logs), Langfuse (traces), Keycloak, and the OpenAI-compatible API at `https://litellm.<domain>/v1`. Sign in as `platform-admin`. `deploy/eks/cluster.sh links` prints the same list.

### Use a real domain

The default domain, `blackjack.example.com`, is a made-up name with a self-signed certificate, so only the booth's browser window and `demo.sh` tunnels reach it. For a real domain:

1. Delegate it, or a subdomain, to a Route 53 hosted zone, and point `*.<domain>` and `<domain>` at the gateway's load balancer (alias A records).
2. On the machine that runs `cluster.sh` (the Booth Ops instance), write the domain to `~/.blackjack-demo/domain` and get the certificate: `deploy/eks/cluster.sh tls`. It uses certbot with the Route 53 DNS check and copies the certificate to `~/.blackjack-demo/tls/`.
3. Run `deploy/eks/cluster.sh install`. The gateway serves the certificate, the platform moves to the new names, and the agent's route and the cluster DNS rule follow.
4. Run `deploy/eks/cluster.sh connect` and paste its line on the booth PC once: the line now carries the domain and the certificate's root.

The certificate lasts 90 days. Booth Ops offers a **Renew** button when 30 days are left, or type `tls`.

On the made-up domain, `deploy/eks/demo.sh toolkit` on a Mac opens tunnels and a Chrome window with LiteLLM and Langfuse, and serves the API on `http://localhost:4000/v1`. `deploy/eks/demo.sh stop` closes the tunnels.

### Add a demo

Each demo gets its own namespace, so it cannot change the booth:

```bash
deploy/eks/cluster.sh new-demo my-demo                # every model
deploy/eks/cluster.sh new-demo my-demo qwen3-4b       # only the models named
```

It puts the namespace in the service mesh, lets it call LiteLLM, and creates Secret `my-demo-litellm` with the demo's own gateway key (`OPENAI_API_KEY`), `OPENAI_BASE_URL` and the toolkit's `REDIS_URL`. The namespace is kept in Toolkit Manager's settings, so later installs keep it. Rerunning the command keeps what exists.

Deploy the demo into its namespace with `envFrom: [{secretRef: {name: my-demo-litellm}}]` in its container spec. Code outside the cluster uses the same key on `https://litellm.<domain>/v1` (on the made-up domain, `http://localhost:4000/v1` while `demo.sh toolkit` runs). Booth Ops can read the key for you; the command:

```bash
kubectl get secret my-demo-litellm -n my-demo -o jsonpath='{.data.OPENAI_API_KEY}' | base64 -d
```

Its calls show in LiteLLM under the key `my-demo`. To remove the demo: `kubectl delete namespace my-demo`. Its key stays in LiteLLM until you delete it there.

Intel, the Intel logo and Xeon are trademarks of Intel Corporation or its subsidiaries.
