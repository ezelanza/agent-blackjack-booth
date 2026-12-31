# EKS reference

What `cluster.sh`, `demo.sh`, and `connect_agent.sh` do on the booth's EKS cluster, and why each setting is there. Read it to change the setup or to fix a step by hand. The steps to follow are in [README.md](README.md).

## What create does

`deploy/eks/cluster.sh create`, in order. Each step checks what is already there and skips it, so `create` is safe to rerun after a failure.

1. Installs any missing command-line tool with Homebrew. Signs in to AWS if needed: `aws sso login` for an SSO profile, otherwise it asks you to sign in. Asks for the Hugging Face token if there is none, and saves it in `~/.blackjack-demo/hf_token`.
2. Checks that `cluster.yaml` names the cluster `CLUSTER`, and stops if not.
3. Creates the cluster with `eksctl create cluster -f deploy/eks/cluster.yaml` if it does not exist, in 15 to 20 minutes: two `m8i.8xlarge` nodes labeled `workload-class=inference` and one `m8i.2xlarge` labeled `platform`. Adds the kubectl context with `aws eks update-kubeconfig` if there is none. Stops if the cluster has no nodes: a stopped cluster starts with `up`.
4. Waits up to 20 minutes for three nodes `Ready`, the gateway node among them.
5. Installs the AWS Load Balancer Controller, so the gateway gets an internet-facing load balancer the booth PC can reach: a pod identity association for its service account (`awsLoadBalancerController` policy), then the `eks/aws-load-balancer-controller` Helm chart with `defaultLoadBalancerScheme=internet-facing`. Skipped when the Helm release exists.
6. Creates EFS, the shared storage for the model cache: a security group `<CLUSTER>-efs` that allows NFS (TCP 2049) from the VPC's CIDR, an encrypted file system named `<CLUSTER>` with elastic throughput, and a mount target in each running node's subnet.
7. Applies `platform.yaml` with the file system's ID (the storage classes and the DNS rule for the platform's hostnames) and restarts CoreDNS. The DNS rule answers once the install creates the gateway.
8. Labels and taints the gateway node as a control-plane node (`node-role.kubernetes.io/control-plane`, `NoSchedule`) and deletes its NRI pod. Toolkit Manager runs the gateway on control-plane nodes and keeps models off them; EKS has no visible control plane, so this node stands in for one.
9. Runs [`install`](#what-install-does).
10. Creates the agent's namespace `blackjack-booth` in the ambient mesh (`istio.io/dataplane-mode=ambient`), its token in `~/.blackjack-agent-token` (kept if the file exists, else `openssl rand -hex 16`), a LiteLLM key with the alias `blackjack-booth-agent` limited to `hybrid-router`, and the secret `blackjack-agent` with `OPENAI_API_KEY` (the key), `REDIS_URL` (from the toolkit's `redis-stack-server-credentials`), and `AGENT_TOKEN`. Skipped when the secret exists.
11. Runs [`agent`](#what-agent-does).
12. Runs `tidy`, now that the agent is deployed.
13. Runs `admin-password`: prints `platform-admin password: …`.
14. Runs [`connect`](#what-connect-does).

To check the preparation by hand: `kubectl get deployment aws-load-balancer-controller -n kube-system` (all replicas ready), `kubectl get storageclass efs-sc gp3` (`efs-sc (default)` and `gp3`), `kubectl get nodes -l node-role.kubernetes.io/control-plane` (one node). To check the agent from inside the cluster: `kubectl run bj-check -n blackjack-booth --rm -i --restart=Never --image=curlimages/curl -- curl -s http://blackjack-agent/healthz` prints `{"status":"ok"}`.

## What install does

Each part is skipped when it is already done, so `install` is safe to rerun, for example after a settings change, with the nodes running.

1. Starts Docker Desktop if it is not running, and signs in to AWS if needed.
2. Creates the Toolkit Manager container if it does not exist: builds `toolkit-manager.Dockerfile` (Ubuntu 24.04; Toolkit Manager runs on Ubuntu and RHEL), saves a kubeconfig for this cluster only in `~/toolkit-manager/eks-kubeconfig`, and starts it with `~/toolkit-manager` mounted at `/work`.
3. Clones https://github.com/intel/toolkit-manager.git into `/work/toolkit-manager` if there is no checkout, then runs `./toolkit_manager.sh configure` and `./toolkit_manager.sh init agent-toolkit` once.
4. Writes the booth's settings into `env/local` with `booth_settings.py` ([below](#what-install-sets-and-why)).
5. Labels the two model nodes `booth/model-slot=a` and `=b`: `a` is the node with fewer CPU requests. While models run, the labels stay as they are.
6. Applies the [patches](#toolkit-manager-patches) and runs `./toolkit_manager.sh install agent-toolkit --force` (`--force` skips the confirmation prompt). About 20 minutes; the first install about an hour, most of it model downloads, which stay on EFS for the next starts.
7. Puts back [Keycloak's pod security level](#keycloaks-pod-security-level) if needed.
8. Deploys the agent if `agent.yaml` names another version than the one running (builds and pushes its image first). Runs `tidy`: removes duplicate models in LiteLLM if there are any (it says so only when it removes one), restarts the agent if it is deployed, warms the models, and plays two real turns through the agent. If neither turn gets a model answer, it restarts the agent once more and plays them again. Then prints `status`.

## What install sets, and why

`booth_settings.py` writes these values into `env/local` before every install. It changes only these lines, marks them `# booth`, and keeps every comment and other setting. Everything else stays at Toolkit Manager's default.

| File | Setting | Why |
|---|---|---|
| `global_config.yaml` | `existing_kubernetes: "/work/eks-kubeconfig"` | Install onto the EKS cluster; skip building one |
| `global_config.yaml` | `storage_backend: custom`, `storage_custom_storageclass: "efs-sc"` | Use the default EFS class |
| `global_config.yaml` | `postgresql_storage_class: "gp3"` | PostgreSQL must own its data directory, and EFS maps every file to one user |
| `global_config.yaml` | `seaweedfs_max_volumes: 10` | EFS reports 8 EiB free, so SeaweedFS's derived volume count comes out as 1, and Langfuse and Loki cannot store anything. 10 = 10Gi / 1024 MB. Needs a Toolkit Manager version that reads this setting; https://github.com/intel/toolkit-manager main does not yet. |
| `global_config.yaml` | `metallb_enabled: false` | The AWS Load Balancer Controller gives `LoadBalancer` Services their address |
| `global_config.yaml` | `base_domain_name: "blackjack.example.com"` | Hostnames for the gateway |
| `global_config.yaml` | `kubernetes_cpu_policy: "nri-balloons"` | Pins each model to its own cores. EKS nodes run containerd 2.x, which has NRI enabled. |
| `config.inference.yaml` | `langfuse_pin_issuer_host: false` | The AWS gateway address is a DNS name, not an IP; the CoreDNS rule resolves the platform hosts instead |
| `config.inference.yaml` | `litellm_reconcile: true` | Upgrades a running LiteLLM with the current settings, such as the router's models. By default an install leaves it as it is. |
| `config.agent-toolkit.yaml` | `llm_services_autodeploy_models: ["qwen3-4b", "llama-3-1-8b"]` | One model per m8i.8xlarge. Llama 3.1 8B plays the hard spots. |
| `config.agent-toolkit.yaml` | `hybrid_router_tier_candidates: {SIMPLE: [qwen3-4b], COMPLEX: [llama-3-1-8b]}` | The hybrid router picks between the two |
| `config.agent-toolkit.yaml` | `pgvector_storage_class: "gp3"` | pgvector is PostgreSQL |
| `config.agent-toolkit.yaml` | `"blackjack-booth"` added to `litellm_allowed_namespaces` | LiteLLM accepts mesh traffic only from the namespaces listed; the agent runs in `blackjack-booth` |
| `models.yaml` | `cpu: 8` on `qwen3-4b` and `qwen3guard`, `cpu: 6` on `llama-3-1-8b` | `cpu: auto` sizes every model to the smallest free node; fixed values place one model per node. Llama gets 6, not all 16, because node b is the one with more platform pods, which can take up to 9 of its physical cores. |
| `models.yaml` | `node_selector: { booth/model-slot: a }` on `qwen3-4b` and `qwen3guard`, `{ booth/model-slot: b }` on `llama-3-1-8b` | Each model on whole physical cores: 8 + 8 on node a, 6 on node b (the platform pods share the rest). Without it the guardrail can land next to Llama, which then shares cores through hyperthreads. Needs the node-selector patch. |

## Toolkit Manager patches

Fixes in `toolkit-manager-patches/`, until they are upstream. `cluster.sh` applies each one before every Toolkit Manager command, and skips a patch that is already applied or already fixed upstream. A patch with a `.v1` version has one for older checkouts; `cluster.sh` uses the one that fits.

| Patch | Fix |
|---|---|
| `ai-inference-node-selector.patch` (`.v1` for checkouts before 2026-11) | `node_selector` for models in `models.yaml` (required node labels), in the Intel® Inference Toolkit checkout, `ext/enterprise.ai-inference` |
| `seaweedfs-max-volumes.patch` | The `seaweedfs_max_volumes` setting. EFS reports 8 EiB free, so the derived volume count is 1 and Langfuse and Loki cannot store anything. |
| `nri-probe-wait-every-node.patch` | The NRI role measures every node, not only the first probe pod to start. Current Toolkit Manager already does this, so `cluster.sh` skips it there. |

## What agent does

`deploy/eks/cluster.sh agent` creates the ECR repository `blackjack-agent` if it is missing (scan on push), builds the image named in `agent.yaml` for `linux/amd64` from `deploy/agent.Dockerfile`, pushes it, applies `agent.yaml` with the account ID, and waits for the `blackjack-agent` pod. It ends with `kept: <tags>`.

It builds one image per version (no provenance or SBOM attestation) and keeps the newest 5 in ECR: it sets a lifecycle rule that expires older tags, and removes them right away with their untagged parts. `KEEP_IMAGES=10 deploy/eks/cluster.sh ecr-keep` keeps more.

## What connect does

`deploy/eks/cluster.sh connect` reads three things the booth PC needs:

- The load balancer: the hostname of the `eg-gateway` Service in `envoy-gateway-system`.
- The agent's token, from `~/.blackjack-agent-token`.
- The cluster's root CA, from Toolkit Manager's `env/local/logs/toolkit-manager-ca.crt` (`ai-solutions-ca.crt` in installs from before the rename). It copies it to `deploy/eks/gateway-ca.pem` on the Mac, for `demo.sh`.

It then prints one line for the booth PC: clone the repository if it is not there, `git pull`, and `scripts/connect_agent.sh <load-balancer> <token> <ca>`, with the CA compressed into the line (gzip, base64), so nothing is copied or committed.

## What connect_agent.sh writes

`scripts/connect_agent.sh [load-balancer] [token] [ca] [domain]` resolves the load balancer, checks the agent's `/healthz` and the token, writes the settings below, starts the booth (or restarts it, when it runs), and tests the link. Without a token it asks for one, after trying the one in `.env`. Without a load balancer it uses the example cluster's (`AGENT_LB` also sets it); without a CA it uses `deploy/eks/gateway-ca.pem` in the repository, the example cluster's; without a domain, `lab.eze-lanza-ai.com`. A booth PC that still has the old address, `agent.blackjack.example.com`, gets the current one the next time `./booth.sh start`, `restart`, or `update` runs with the cluster up; it keeps its token.

| Setting | Value | Why |
|---|---|---|
| `AGENT_URL` in `.env` | `https://agent.lab.eze-lanza-ai.com` | The agent's route on the gateway |
| `AGENT_TOKEN` in `.env` | The agent's token | The agent refuses requests without it |
| `AGENT_HOST`, `AGENT_HOST_IP` in `.env` | `agent.lab.eze-lanza-ai.com`, the load balancer's IP | `container/docker-compose.yml` maps that name to that IP inside the container (`extra_hosts`). A container does not read the computer's `/etc/hosts`. |
| `agent.ca_bundle` in `booth-data/config.yaml` | `gateway.pem`, the CA from the line (or `deploy/eks/gateway-ca.pem`) | The booth trusts the gateway's certificate through it: Let's Encrypt's root for a real domain, the cluster's own root CA for the made-up one |

## What up does

`deploy/eks/cluster.sh up` signs in to AWS (a browser opens), starts Docker Desktop if needed, and then:

| `up` step | Why |
|---|---|
| Says what is new: the demo's version, the agent's, and the commits since the last successful start | So the terminal, or Slack through Booth Ops, shows what this start changes. The last start's commit is in `~/.blackjack-demo/last-up`. |
| Scale the node groups to 1 gateway node and 2 model nodes | The nodes were stopped |
| Label and taint the gateway node, delete its NRI pod, label the model slots | Nodes come back with new names. The NRI pod starts on the gateway node before the taint and crash-loops: the node has 8 vCPUs and the default policy reserves 16. |
| Take cert-manager out of the mesh, renew the Istio certificates, restart `istiod` | The certificates last one hour, so they expire while the nodes are off, and cert-manager cannot start in the mesh until they are valid |
| Undeploy `llama-3-1-8b`, `qwen3-4b`, and `qwen3guard` | Their pods would come back on whichever node is free, and the install could not place them on their slots. The weights stay on the volume. |
| `install`, which includes `tidy` | Puts cert-manager back in the mesh, writes NRI CPU policies for the new node names, and fixes Keycloak. `tidy` removes the second copy of each model, gives the agent fresh connections to LiteLLM, warms the models, and plays two real turns through the agent, so the first visitor's turn stays under the agent's 20-second limit. |
| `admin-password` | Sets the `platform-admin` password ([below](#the-platform-admin-login)) |

## The platform-admin login

LiteLLM and Langfuse sign in through Keycloak as `platform-admin`. The password comes from the agent's token, so nobody types or copies it: `cluster.sh admin-password` (and `up`) sets it, prints it, and saves it in `~/.blackjack-demo/platform-admin-password`, and the booth PC prints the same password at every start, or with `./booth.sh login`. A new agent token gives a new password; run `admin-password` again after changing it.

## Run the booth from a Mac: tunnels and browser

`deploy/eks/demo.sh start` opens three tunnels, each restarting on its own if it drops:

| Local port | Goes to | Used by |
|---|---|---|
| 18081 | The agent | The booth (`AGENT_URL`) |
| 8443 | The toolkit's gateway | The LiteLLM, Keycloak, and Langfuse web pages |
| 4000 | LiteLLM's API | `demo.sh calls`, and code on the Mac |

`deploy/eks/demo.sh toolkit` opens only the last two and a window with LiteLLM and Langfuse, without the booth, for working on other demos ([Use the toolkit without the booth](README.md#use-the-toolkit-without-the-booth)).

The Chrome window has its own profile with no proxy, and sends `*.blackjack.example.com` to the gateway tunnel, so it needs no `/etc/hosts` entries or `sudo`. Other browser windows do not reach these pages.

## Keycloak's pod security level

Toolkit Manager's PostgreSQL role labels every database consumer's namespace `restricted`, Keycloak's included, but Keycloak's pods need `baseline`, the level its own role sets. A partial install such as `install litellm` leaves `restricted`, and Keycloak then does not start after the next restart, so every login fails. `cluster.sh install` always installs the whole layer, and checks and restores `baseline`; `cluster.sh new-demo`, which reinstalls only LiteLLM, checks it too.

## What differs from an on-premises install

| On-premises | EKS | Where it is handled |
|---|---|---|
| Kubespray builds the cluster | eksctl builds it | `existing_kubernetes` |
| MetalLB gives the gateway an IP | AWS gives it a load balancer hostname | `metallb_enabled: false`, `langfuse_pin_issuer_host: false`, the CoreDNS rule in `platform.yaml` |
| Control-plane nodes run the gateway | No visible control plane | The `gateway` node group, labeled and tainted |
| NFS or Ceph storage | EFS (shared) and EBS gp3 (databases) | `platform.yaml`, `*_storage_class: gp3` |

## Cost

| Item | Running | Stopped |
|---|---|---|
| 2 × m8i.8xlarge + 1 × m8i.2xlarge | about $4.10/hour | $0 |
| EKS control plane | $0.10/hour | $0.10/hour |
| Network Load Balancer | about $0.03/hour | about $0.03/hour |
| EFS (model cache, about 40 GB) | about $0.30/GB-month | same |
| ECR (the newest 5 agent images, about 80 MB each) | about $0.04/month | same |

## Delete everything

Delete the EFS mount targets, the file system, and the `blackjack-booth-efs` security group, then run `eksctl delete cluster -f deploy/eks/cluster.yaml`.

## Files in this folder

| File | Purpose |
|---|---|
| `cluster.yaml` | eksctl: the cluster, its add-ons, and two node groups: `xeon` (2 × m8i.8xlarge, models) and `gateway` (1 × m8i.2xlarge, platform gateway) |
| `platform.yaml` | kubectl: the default EFS StorageClass, a gp3 StorageClass for databases, and the CoreDNS rule for the platform hostnames |
| `cluster.sh` | Create, install, start, stop, and check the cluster; build and deploy the agent; print the booth PC's connect line |
| `booth_settings.py` | The booth's Toolkit Manager settings, written into `env/local` by `cluster.sh install`; `--allow-namespace` adds a demo's namespace for `cluster.sh new-demo` |
| `toolkit-manager.Dockerfile` | The Ubuntu 24.04 image that runs Toolkit Manager from a Mac |
| `toolkit-manager-patches/` | Fixes to Toolkit Manager until they are upstream |
| `agent.yaml` | kubectl: the agent's namespace, Deployment, Service, and route at `agent.blackjack.example.com` on the gateway |
| `gateway-ca.pem` | The root CA the booth trusts for the agent's address: ISRG Root X1 (Let's Encrypt) for `lab.eze-lanza-ai.com` |
| `demo.sh` | Run the booth from a Mac: tunnels, the booth, and the browser window; `toolkit` for the toolkit alone |
| `litellm_calls.py` | The agent's recent calls through LiteLLM, for `demo.sh calls` |
| `architecture.jpg`, `architecture.html` | The architecture picture in [README.md](README.md), and its source |

Intel, the Intel logo and Xeon are trademarks of Intel Corporation or its subsidiaries.
