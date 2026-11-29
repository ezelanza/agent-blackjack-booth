# Run the agent on AWS EKS

Five steps give you Intel® Agent Toolkit on an AWS EKS cluster with Intel® Xeon® processor nodes, the booth's agent on it, and the booth connected to the agent. [Toolkit Manager](https://github.com/intel/toolkit-manager) installs the toolkit onto the cluster you create in step 1.

![The booth PC, the load balancer, and the agent with Intel® Agent Toolkit on the EKS cluster](architecture.jpg)

## Prerequisites

- On the Mac: `aws` CLI v2, `eksctl`, `kubectl`, `helm`, `jq`, and Docker Desktop. `cluster.sh` checks the command-line tools before any step and names the missing ones (`brew install …`); it starts Docker Desktop itself when it needs it.
- An AWS role that can create EKS clusters, IAM roles, EFS file systems, and load balancers.
- A Hugging Face token with access to [meta-llama/Llama-3.1-8B-Instruct](https://huggingface.co/meta-llama/Llama-3.1-8B-Instruct), saved where `cluster.sh` reads it:

  ```bash
  mkdir -p ~/.blackjack-demo && (umask 077; echo "<your-hugging-face-token>" > ~/.blackjack-demo/hf_token)
  ```

- Signed in to AWS. With IAM Identity Center:

  ```bash
  aws sso login --profile AWSAdministratorAccess-902415107800
  export AWS_PROFILE=AWSAdministratorAccess-902415107800 AWS_REGION=us-east-1
  ```

- For step 5: the booth running on the booth PC ([README.md](../../README.md#1-run-the-booth), part 1), on a network that allows outbound HTTPS to the cluster's load balancer.

Steps 1 to 4 run on the Mac, from the repository root. Step 5 runs on the booth PC.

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
| `DOMAIN` (`demo.sh`) | `blackjack.example.com` | You use another domain |
| `CA_FILE` (`demo.sh`) | The gateway CA in Toolkit Manager's `env/local/logs/` | It is somewhere else |

The commands in steps 1 and 2 name the cluster and region directly: replace `blackjack-booth` and `us-east-1` there too, and in `cluster.yaml`. Another domain also needs editing in `booth_settings.py`, `agent.yaml`, `platform.yaml`, `scripts/connect_agent.sh`, and `scripts/open_screens.sh`.

## 1. Create the cluster

```bash
eksctl create cluster -f deploy/eks/cluster.yaml
kubectl get nodes -L node.kubernetes.io/instance-type,workload-class
```

Expected, after 15 to 20 minutes: three nodes `Ready`, two `m8i.8xlarge` with `inference` and one `m8i.2xlarge` with `platform`.

## 2. Prepare the cluster

Run these four blocks in one terminal: later blocks use `VPC` and `EFS_ID`.

The AWS Load Balancer Controller, so the gateway gets an internet-facing load balancer the booth PC can reach:

```bash
eksctl create podidentityassociation --cluster blackjack-booth --namespace kube-system \
  --service-account-name aws-load-balancer-controller --create-service-account \
  --well-known-policies awsLoadBalancerController
VPC=$(aws eks describe-cluster --name blackjack-booth --query cluster.resourcesVpcConfig.vpcId --output text)
helm repo add eks https://aws.github.io/eks-charts && helm repo update eks
helm install aws-load-balancer-controller eks/aws-load-balancer-controller -n kube-system \
  --set clusterName=blackjack-booth --set region=us-east-1 --set vpcId=$VPC \
  --set serviceAccount.create=false --set serviceAccount.name=aws-load-balancer-controller \
  --set defaultLoadBalancerScheme=internet-facing
```

An EFS file system, the shared storage for the model cache, with a mount target in each node subnet:

```bash
CIDR=$(aws ec2 describe-vpcs --vpc-ids $VPC --query 'Vpcs[0].CidrBlock' --output text)
SG=$(aws ec2 create-security-group --group-name blackjack-booth-efs \
  --description "NFS from the blackjack-booth cluster" --vpc-id $VPC --query GroupId --output text)
aws ec2 authorize-security-group-ingress --group-id $SG --protocol tcp --port 2049 --cidr $CIDR
EFS_ID=$(aws efs create-file-system --encrypted --throughput-mode elastic \
  --tags Key=Name,Value=blackjack-booth --query FileSystemId --output text)
for s in $(aws ec2 describe-instances --filters Name=tag:eks:cluster-name,Values=blackjack-booth \
    --query 'Reservations[].Instances[].SubnetId' --output text | tr '\t' '\n' | sort -u); do
  aws efs create-mount-target --file-system-id $EFS_ID --subnet-id $s --security-groups $SG
done
```

The storage classes and the DNS rule for the platform's hostnames (`platform.yaml`). The DNS rule answers once step 3 creates the gateway:

```bash
sed "s/EFS_FILE_SYSTEM_ID/$EFS_ID/" deploy/eks/platform.yaml | kubectl apply -f -
kubectl rollout restart deployment/coredns -n kube-system
```

The gateway node, labeled and tainted as a control-plane node. Toolkit Manager runs the gateway on control-plane nodes and keeps models off them; EKS has no visible control plane, so this node stands in for one:

```bash
GW=$(kubectl get nodes -l workload-class=platform -o jsonpath='{.items[0].metadata.name}')
kubectl label node $GW node-role.kubernetes.io/control-plane=""
kubectl taint node $GW node-role.kubernetes.io/control-plane=:NoSchedule
```

Check it:

```bash
kubectl get deployment aws-load-balancer-controller -n kube-system
kubectl get storageclass efs-sc gp3
kubectl get nodes -l node-role.kubernetes.io/control-plane
```

Expected: the controller shows all replicas ready under `READY`, `efs-sc (default)` and `gp3` are listed, and one node is listed.

## 3. Install Agent Toolkit

```bash
deploy/eks/cluster.sh install
deploy/eks/cluster.sh status
```

`install` sets up Toolkit Manager in a container, writes the booth's settings, and installs the toolkit ([what it does](#what-clustersh-install-does)). The first install takes about an hour, most of it model downloads. If it stops, fix the cause and run it again; every part is safe to repeat.

Expected from `status`: `ok` for `litellm`, `llm-inference`, `keycloak`, `langfuse`, and `istio-system`, and `no pods` for `blackjack-booth` until step 4.

## 4. Deploy the agent

Create the image repository, once:

```bash
aws ecr create-repository --repository-name blackjack-agent --image-scanning-configuration scanOnPush=true
```

Create the agent's gateway key, limited to `hybrid-router`:

```bash
kubectl port-forward -n litellm svc/litellm 4000:4000 >/dev/null & PF=$!; sleep 3
MASTER_KEY=$(kubectl get secret litellm-master-key -n litellm -o jsonpath='{.data.master_key}' | base64 -d)
AGENT_GATEWAY_KEY=$(curl -s http://127.0.0.1:4000/key/generate -H "Authorization: Bearer $MASTER_KEY" \
  -H "Content-Type: application/json" -d '{"key_alias": "blackjack-booth-agent", "models": ["hybrid-router"]}' | jq -r .key)
kill $PF
echo "$AGENT_GATEWAY_KEY"
```

Expected: a key that starts with `sk-`.

Create the agent's namespace in the mesh, its token, and its secret with the gateway key, the toolkit's Redis URL, and the token. The token is saved in `~/.blackjack-agent-token`, where `cluster.sh` and step 5 read it:

```bash
kubectl create namespace blackjack-booth
kubectl label namespace blackjack-booth istio.io/dataplane-mode=ambient
AGENT_TOKEN=$(openssl rand -hex 16)
(umask 077; echo "AGENT_TOKEN=$AGENT_TOKEN" > ~/.blackjack-agent-token)
kubectl create secret generic blackjack-agent -n blackjack-booth \
  --from-literal=OPENAI_API_KEY="$AGENT_GATEWAY_KEY" \
  --from-literal=REDIS_URL="$(kubectl get secret redis-stack-server-credentials -n redis -o jsonpath='{.data.REDIS_URL}' | base64 -d)" \
  --from-literal=AGENT_TOKEN="$AGENT_TOKEN"
```

Build, push, and deploy the agent, then finish the install's last steps (one copy of each model in LiteLLM, warm models) and set the `platform-admin` password for LiteLLM and Langfuse:

```bash
deploy/eks/cluster.sh agent
deploy/eks/cluster.sh tidy
deploy/eks/cluster.sh admin-password
kubectl run bj-check -n blackjack-booth --rm -i --restart=Never --image=curlimages/curl -- curl -s http://blackjack-agent/healthz
```

Expected: `agent` ends with a `blackjack-agent` pod `Running` and `kept: <tag>`, `admin-password` prints `platform-admin password: …`, and the last command prints `{"status":"ok"}`.

`agent` builds one image per version (no provenance or SBOM attestation) and keeps the newest 5 in ECR: it sets a lifecycle rule that expires older tags, and removes them right away with their untagged parts. `KEEP_IMAGES=10 deploy/eks/cluster.sh ecr-keep` keeps more.

## 5. Connect the booth

**Mac.** Copy the cluster's root CA into the repository and print the load balancer's name:

```bash
cp ~/toolkit-manager/toolkit-manager/env/local/logs/toolkit-manager-ca.crt deploy/eks/gateway-ca.pem
kubectl get svc -n envoy-gateway-system -l gateway.envoyproxy.io/owning-gateway-name=eg-gateway \
  -o jsonpath='{.items[0].status.loadBalancer.ingress[0].hostname}{"\n"}'
```

Copy `deploy/eks/gateway-ca.pem` to the same path in the booth PC's checkout.

**Booth PC**, from the repository root, with the load balancer name from the Mac:

```bash
scripts/connect_agent.sh <load-balancer-name>
```

When it asks for the token, type the 32 characters after `AGENT_TOKEN=` in `~/.blackjack-agent-token` on the Mac.

Expected: `Connected.` Then open <http://localhost:8000/play>. After Ace's next turn, **Agent platform** shows a green dot and **Move chosen by: the model**, the agent's pod, and the model that answered.

On Ubuntu with Chrome or Chromium, `./booth.sh start` and `restart` now also open LiteLLM and Langfuse next to the game, and print the `platform-admin` login.

<details><summary><b>Something went wrong?</b></summary>

| Problem | Fix |
|---|---|
| `No kubectl context for cluster blackjack-booth in us-east-1` | Run `aws eks update-kubeconfig --name blackjack-booth --region us-east-1`, or set `KUBE_CONTEXT`. |
| `Expected 2 model nodes` | The `xeon` node group is not at 2 nodes. Run `eksctl scale nodegroup --cluster blackjack-booth --name xeon --nodes 2`, then `install` again. |
| `<patch>: no version of this patch applies` | Toolkit Manager or the Inference Toolkit changed where the patch edits it. Check whether it is fixed upstream; if not, add an updated version to `toolkit-manager-patches/`, then run `install` again. |
| `llama-3-1-8b` does not download | The Hugging Face token is missing or has no access to Llama 3.1 8B. Check `~/.blackjack-demo/hf_token`, then run `install` again. |
| Langfuse or Loki logs `No writable volumes` | `seaweedfs-max-volumes.patch` was not applied ([patches](#toolkit-manager-patches)). Run `deploy/eks/cluster.sh install` again and check that it prints `applied seaweedfs-max-volumes.patch` or no patch error. |
| `status` shows `keycloak` `NOT READY` and logins fail | Run `deploy/eks/cluster.sh install`. It puts back Keycloak's pod security level ([Keycloak](#keycloaks-pod-security-level)). |
| `connect_agent.sh`: `no answer from … on port 443` | The network blocks the load balancer, or the cluster is stopped. Use another network, or run the demo from the Mac ([below](#run-the-demo-from-a-mac)). |
| `connect_agent.sh`: `The agent refused it` | Type the token from `~/.blackjack-agent-token` on the Mac, without `AGENT_TOKEN=`. |
| **Model: not used** (`LLM unavailable: APITimeoutError`) on `/play` right after a start | The first calls with the agent's long prompt are slow. Run `deploy/eks/cluster.sh tidy`: it warms the models and plays two real turns through the agent. |

</details>

---

## Reference

### What cluster.sh install does

Each part is skipped when it is already done, so `install` is safe to rerun, for example after a settings change, with the nodes running.

1. Starts Docker Desktop if it is not running, and signs in to AWS if needed.
2. Creates the Toolkit Manager container if it does not exist: builds `toolkit-manager.Dockerfile` (Ubuntu 24.04; Toolkit Manager runs on Ubuntu and RHEL), saves a kubeconfig for this cluster only in `~/toolkit-manager/eks-kubeconfig`, and starts it with `~/toolkit-manager` mounted at `/work`.
3. Clones https://github.com/intel/toolkit-manager.git into `/work/toolkit-manager` if there is no checkout, then runs `./toolkit_manager.sh configure` and `./toolkit_manager.sh init agent-toolkit` once.
4. Writes the booth's settings into `env/local` with `booth_settings.py` ([below](#what-clustersh-install-sets-and-why)).
5. Labels the two model nodes `booth/model-slot=a` and `=b`, by name order.
6. Applies the [patches](#toolkit-manager-patches) and runs `./toolkit_manager.sh install agent-toolkit --force` (`--force` skips the confirmation prompt).
7. Puts back Keycloak's pod security level if needed.
8. Runs `tidy`: removes duplicate models in LiteLLM, restarts the agent if it is deployed, warms the models, and plays two real turns through the agent. If neither turn gets a model answer, it restarts the agent once more and plays them again. Then prints `status`.

### What cluster.sh install sets, and why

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
| `models.yaml` | `cpu: 8` on `qwen3-4b` and `qwen3guard`, `cpu: 16` on `llama-3-1-8b` | `cpu: auto` sizes every model to the smallest free node; fixed values place one model per node |
| `models.yaml` | `node_selector: { booth/model-slot: a }` on `qwen3-4b` and `qwen3guard`, `{ booth/model-slot: b }` on `llama-3-1-8b` | Each model on whole physical cores: 8 + 8 on node a, all 16 on node b. Without it the guardrail can land next to Llama, which then shares cores through hyperthreads. Needs the node-selector patch. |

### Toolkit Manager patches

Fixes in `toolkit-manager-patches/`, until they are upstream. `cluster.sh` applies each one before every Toolkit Manager command, and skips a patch that is already applied or already fixed upstream. A patch with a `.v1` version has one for older checkouts; `cluster.sh` uses the one that fits.

| Patch | Fix |
|---|---|
| `ai-inference-node-selector.patch` (`.v1` for checkouts before 2026-11) | `node_selector` for models in `models.yaml` (required node labels), in the Intel® Inference Toolkit checkout, `ext/enterprise.ai-inference` |
| `seaweedfs-max-volumes.patch` | The `seaweedfs_max_volumes` setting. EFS reports 8 EiB free, so the derived volume count is 1 and Langfuse and Loki cannot store anything. |
| `nri-probe-wait-every-node.patch` | The NRI role measures every node, not only the first probe pod to start. Current Toolkit Manager already does this, so `cluster.sh` skips it there. |

### Stop and start

```bash
deploy/eks/cluster.sh down     # stop the nodes, about 15 minutes to drain
deploy/eks/cluster.sh up       # start them again, about 30 minutes
deploy/eks/cluster.sh status   # nodes, and the services the booth needs
deploy/eks/cluster.sh install  # rerun the install, after a settings change, with the nodes running
deploy/eks/cluster.sh tidy     # remove duplicate models, restart the agent, warm the models and the agent
deploy/eks/cluster.sh agent    # after a code change: build, push, and deploy the image named in agent.yaml
deploy/eks/cluster.sh ecr-keep # keep only the newest 5 agent images in ECR (agent does it after each push)
deploy/eks/cluster.sh undeploy qwen2-5-coder-14b   # stop serving a model, before replacing it
```

`down` stops the Toolkit Manager container and scales both node groups to 0. The control plane, load balancer, and storage stay, at about $3 per day.

`up` signs in to AWS (a browser opens), starts Docker Desktop, and repairs what a stop breaks. Every step is safe to repeat: if one fails, fix the cause and run `up` again. When it ends, `status` reports `ok` for `blackjack-booth`, `litellm`, `llm-inference`, `keycloak`, `langfuse`, and `istio-system`.

| `up` step | Why |
|---|---|
| Scale the node groups to 1 gateway node and 2 model nodes | The nodes were stopped |
| Label and taint the gateway node, delete its NRI pod, label the model slots | Nodes come back with new names. The NRI pod starts on the gateway node before the taint and crash-loops: the node has 8 vCPUs and the default policy reserves 16. |
| Take cert-manager out of the mesh, renew the Istio certificates, restart `istiod` | The certificates last one hour, so they expire while the nodes are off, and cert-manager cannot start in the mesh until they are valid |
| Undeploy `llama-3-1-8b`, `qwen3-4b`, and `qwen3guard` | Their pods would come back on whichever node is free, and the install could not place them on their slots. The weights stay on the volume. |
| `install`, which includes `tidy` | Puts cert-manager back in the mesh, writes NRI CPU policies for the new node names, and fixes Keycloak. `tidy` removes the second copy of each model, gives the agent fresh connections to LiteLLM, warms the models, and plays two real turns through the agent, so the first visitor's turn stays under the agent's 20-second limit. |
| `admin-password` | Sets the `platform-admin` password ([below](#run-the-demo-from-a-mac)) |

**Delete everything.** Delete the EFS mount targets, the file system, and the `blackjack-booth-efs` security group, then:

```bash
eksctl delete cluster -f deploy/eks/cluster.yaml
```

### Run the demo from a Mac

The Intel network blocks the cluster's load balancer, so the Mac reaches the cluster through `kubectl` tunnels. `.env` in the repository needs these two lines, with the token from `~/.blackjack-agent-token`:

```text
AGENT_URL=http://host.docker.internal:18081
AGENT_TOKEN=<token>
```

Then:

```bash
deploy/eks/demo.sh trust-ca   # once: trust the cluster's certificate in the macOS keychain
deploy/eks/demo.sh start
```

`start` signs in to AWS if needed and opens three tunnels, each restarting on its own if it drops:

| Local port | Goes to | Used by |
|---|---|---|
| 18081 | The agent | The booth (`AGENT_URL`) |
| 8443 | The toolkit's gateway | The LiteLLM, Keycloak, and Langfuse web pages |
| 4000 | LiteLLM's API | `demo.sh calls` |

It then starts the booth, checks that the booth reaches the agent, and opens a Chrome window with three tabs:

| Tab | What it shows |
|---|---|
| `http://localhost:8000/play` | The game |
| `https://litellm-ui.blackjack.example.com/ui/` | LiteLLM. **Logs** lists each of the agent's calls under the key `blackjack-booth-agent`. |
| `https://langfuse.blackjack.example.com/` | Langfuse traces |

The window has its own Chrome profile with no proxy, and sends `*.blackjack.example.com` to the gateway tunnel, so it needs no `/etc/hosts` entries or `sudo`. Other browser windows do not reach these pages.

LiteLLM and Langfuse sign in through Keycloak as `platform-admin`. The password comes from the agent's token, so nobody types or copies it: `cluster.sh admin-password` (and `up`) sets it, prints it, and saves it in `~/.blackjack-demo/platform-admin-password`, and the booth PC prints the same password at every start, or with `./booth.sh login`. A new agent token gives a new password; run `admin-password` again after changing it.

```bash
deploy/eks/demo.sh status    # tunnels, booth, and agent
deploy/eks/demo.sh calls     # the agent's recent calls in LiteLLM
deploy/eks/demo.sh browser   # reopen the browser window
deploy/eks/demo.sh stop      # close the tunnels; ./booth.sh stop stops the booth
```

After a reboot or a long sleep, run `deploy/eks/demo.sh start` again. It opens the AWS sign-in page when the SSO session (usually 8 to 12 hours) has expired.

### What connect_agent.sh writes

| Setting | Value | Why |
|---|---|---|
| `AGENT_URL` in `.env` | `https://agent.blackjack.example.com` | The agent's route on the gateway |
| `AGENT_TOKEN` in `.env` | The agent's token | The agent refuses requests without it |
| `AGENT_HOST_IP` in `.env` | The load balancer's IP | `booth.sh` then adds `docker-compose.agent.yml`, which maps the agent's name inside the container. A container does not read the computer's `/etc/hosts`. |
| `agent.ca_bundle` in `booth-data/config.yaml` | `gateway.pem`, a copy of `deploy/eks/gateway-ca.pem` | The gateway's certificate is signed by the cluster's own root CA |

Without an argument, `connect_agent.sh` uses the example cluster's load balancer, and `deploy/eks/gateway-ca.pem` in the repository is the example cluster's CA. Installs from before the rename name the CA `env/local/logs/ai-solutions-ca.crt`.

### Keycloak's pod security level

Toolkit Manager's PostgreSQL role labels every database consumer's namespace `restricted`, Keycloak's included, but Keycloak's pods need `baseline`, the level its own role sets. A partial install such as `install litellm` leaves `restricted`, and Keycloak then does not start after the next restart, so every login fails. `cluster.sh install` always installs the whole layer, and checks and restores `baseline`.

### What differs from an on-premises install

| On-premises | EKS | Where it is handled |
|---|---|---|
| Kubespray builds the cluster | eksctl builds it | `existing_kubernetes` |
| MetalLB gives the gateway an IP | AWS gives it a load balancer hostname | `metallb_enabled: false`, `langfuse_pin_issuer_host: false`, the CoreDNS rule in `platform.yaml` |
| Control-plane nodes run the gateway | No visible control plane | The `gateway` node group, labeled and tainted |
| NFS or Ceph storage | EFS (shared) and EBS gp3 (databases) | `platform.yaml`, `*_storage_class: gp3` |

### Cost

| Item | Running | Stopped |
|---|---|---|
| 2 × m8i.8xlarge + 1 × m8i.2xlarge | about $4.10/hour | $0 |
| EKS control plane | $0.10/hour | $0.10/hour |
| Network Load Balancer | about $0.03/hour | about $0.03/hour |
| EFS (model cache, about 40 GB) | about $0.30/GB-month | same |
| ECR (the newest 5 agent images, about 80 MB each) | about $0.04/month | same |

### Files in this folder

| File | Purpose |
|---|---|
| `cluster.yaml` | eksctl: the cluster, its add-ons, and two node groups: `xeon` (2 × m8i.8xlarge, models) and `gateway` (1 × m8i.2xlarge, platform gateway) |
| `platform.yaml` | kubectl: the default EFS StorageClass, a gp3 StorageClass for databases, and the CoreDNS rule for the platform hostnames |
| `cluster.sh` | Install, start, stop, and check the cluster; build and deploy the agent |
| `booth_settings.py` | The booth's Toolkit Manager settings, written into `env/local` by `cluster.sh install` |
| `toolkit-manager.Dockerfile` | The Ubuntu 24.04 image that runs Toolkit Manager from a Mac |
| `toolkit-manager-patches/` | Fixes to Toolkit Manager until they are upstream |
| `agent.yaml` | kubectl: the agent's namespace, Deployment, Service, and route at `agent.blackjack.example.com` on the gateway |
| `gateway-ca.pem` | The cluster's root CA, for the booth |
| `demo.sh` | Run the demo from a Mac: tunnels, the booth, and the browser window |
| `litellm_calls.py` | The agent's recent calls through LiteLLM, for `demo.sh calls` |

Intel, the Intel logo and Xeon are trademarks of Intel Corporation or its subsidiaries.
