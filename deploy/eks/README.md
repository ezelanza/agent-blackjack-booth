# Run the agent on AWS EKS

Intel® Agent Toolkit and the booth's agent on an EKS cluster with Intel® Xeon® nodes, installed by [Toolkit Manager](https://github.com/intel/toolkit-manager) in bring-your-own-cluster mode (`existing_kubernetes`).

![Architecture](architecture.jpg)

| File | Purpose |
|---|---|
| `cluster.yaml` | eksctl: the cluster, its add-ons, and two node groups: `xeon` (2 × m8i.8xlarge, models) and `gateway` (1 × m8i.2xlarge, platform gateway) |
| `agent.yaml` | kubectl: the booth's agent service, served at `agent.blackjack.example.com` on the toolkit's gateway |
| `platform.yaml` | kubectl: the default EFS StorageClass, a gp3 StorageClass for databases, and the CoreDNS rule for the platform hostnames |
| `toolkit-manager.Dockerfile` | Ubuntu 24.04 image to run Toolkit Manager from a Mac. Toolkit Manager runs on Ubuntu and RHEL only. |
| `cluster.sh` | Start, stop, and check the cluster: `up`, `down`, `status`, `install`; build and deploy the agent: `agent`; stop serving a model: `undeploy <model>` |
| `demo.sh` | Run the demo from a Mac: tunnels to the cluster, the booth, and a browser window with the game, LiteLLM, and Langfuse |
| `litellm_calls.py` | The agent's recent calls through LiteLLM, for `demo.sh calls` |
| `toolkit-manager-patches/` | Two fixes to Toolkit Manager, until they are upstream: `node_selector` for models (required node labels), and the NRI role measuring every node instead of only the first probe pod to start. `cluster.sh` applies them before every Toolkit Manager command, once. Current Toolkit Manager already measures every node, so `cluster.sh` skips that patch there. |

The examples use account `902415107800`, region `us-east-1`, and the domain `blackjack.example.com`. Each command block says where it runs: **Mac** or **container**.

### Your own account and cluster

`cluster.sh` and `demo.sh` read these settings from the environment. Export the ones that differ from the defaults before you run them:

| Variable | Default | Set it when |
|---|---|---|
| `AWS_PROFILE` | `AWSAdministratorAccess-902415107800` | You sign in with another AWS profile |
| `CLUSTER_REGION` | `us-east-1` | Your cluster runs in another region |
| `CLUSTER` | `blackjack-booth` | You named the cluster differently in `cluster.yaml` |
| `KUBE_CONTEXT` | The context `eksctl` or `aws eks update-kubeconfig` made for `CLUSTER` in `CLUSTER_REGION` | Your kubeconfig names it differently |
| `HF_TOKEN` | Read from `~/.blackjack-demo/hf_token` | You keep the Hugging Face token elsewhere |
| `TM_CONTAINER` | `toolkit-manager` | Your Toolkit Manager container has another name |
| `TM_CHECKOUT` | `/work/toolkit-manager`, or `/work/enterprise-ai-solutions` from before the rename | Your checkout is elsewhere under `/work` |
| `DOMAIN` (`demo.sh`) | `blackjack.example.com` | You set another `base_domain_name` |
| `CA_FILE` (`demo.sh`) | The gateway CA in Toolkit Manager's `env/local/logs/` | It is somewhere else |

For example:

```bash
export AWS_PROFILE=my-profile CLUSTER_REGION=us-west-2
deploy/eks/cluster.sh status
```

## Prerequisites

- `aws` CLI v2, `eksctl`, `kubectl`, `helm`, and Docker on the Mac
- An AWS role that can create EKS clusters, IAM roles, EFS, and load balancers
- Signed in to AWS. With IAM Identity Center:

  ```bash
  aws sso login --profile AWSAdministratorAccess-902415107800
  export AWS_PROFILE=AWSAdministratorAccess-902415107800 AWS_REGION=us-east-1
  ```

## 1. Create the cluster

**Mac**, from the repository root. Takes 15-20 minutes.

```bash
eksctl create cluster -f deploy/eks/cluster.yaml
kubectl get nodes -L node.kubernetes.io/instance-type,topology.kubernetes.io/zone
```

Three nodes are `Ready`: two m8i.8xlarge and one m8i.2xlarge in us-east-1a.

## 2. Prepare the cluster

**Mac.** Install the AWS Load Balancer Controller. New load balancers are internet-facing, so the booth PC can reach the gateway:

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

Create the EFS file system, with a mount target in each node subnet:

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

Apply the cluster resources. The StorageClasses take effect at once; the CoreDNS rule starts answering once step 3 creates the gateway Service it points at:

```bash
sed "s/EFS_FILE_SYSTEM_ID/$EFS_ID/" deploy/eks/platform.yaml | kubectl apply -f -
kubectl rollout restart deployment/coredns -n kube-system
```

Label and taint the gateway node as the cluster's control plane. Toolkit Manager places the Envoy gateway there, keeps model pods off it, and leaves it out of NRI CPU pinning:

```bash
GW=$(kubectl get nodes -l workload-class=platform -o jsonpath='{.items[0].metadata.name}')
kubectl label node $GW node-role.kubernetes.io/control-plane=""
kubectl taint node $GW node-role.kubernetes.io/control-plane=:NoSchedule
```

## 3. Install Agent Toolkit

**Mac.** Build the Toolkit Manager image, save a kubeconfig for this cluster only, and start the container:

```bash
docker build -f deploy/eks/toolkit-manager.Dockerfile -t toolkit-manager deploy/eks
mkdir -p ~/toolkit-manager && kubectl config view --minify --flatten > ~/toolkit-manager/eks-kubeconfig
docker run -it --name toolkit-manager -v ~/.aws:/home/tm/.aws -v ~/toolkit-manager:/work \
  -e AWS_PROFILE -e AWS_REGION -e KUBECONFIG=/work/eks-kubeconfig toolkit-manager bash
```

**Container:**

```bash
git clone https://github.com/intel/toolkit-manager.git && cd toolkit-manager
./toolkit_manager.sh configure
./toolkit_manager.sh init agent-toolkit
```

Set these values in `env/local/` before installing. Leave everything else at its default.

| File | Setting | Why |
|---|---|---|
| `global_config.yaml` | `existing_kubernetes: "/work/eks-kubeconfig"` | Install onto EKS; skip building a cluster |
| `global_config.yaml` | `storage_backend: custom` and `storage_custom_storageclass: "efs-sc"` | Use the default EFS class |
| `global_config.yaml` | `postgresql_storage_class: "gp3"` | PostgreSQL must own its data directory |
| `global_config.yaml` | `seaweedfs_max_volumes: 10` | EFS reports 8 EiB free, so SeaweedFS's derived volume count comes out as 1, and Langfuse and Loki cannot store anything. 10 = 10Gi / 1024 MB. Needs a Toolkit Manager version with this setting. |
| `global_config.yaml` | `metallb_enabled: false` | The AWS Load Balancer Controller provides `LoadBalancer` Services |
| `global_config.yaml` | `base_domain_name: "blackjack.example.com"` | Hostname for the gateway |
| `config.inference.yaml` | `langfuse_pin_issuer_host: false` | The AWS gateway address is a DNS name, not an IP; CoreDNS resolves the platform hosts instead |
| `config.agent-toolkit.yaml` | `llm_services_autodeploy_models: ["qwen3-4b", "llama-3-1-8b"]` | One model per m8i.8xlarge. Llama 3.1 8B is a general chat model for the hard spots; it is gated (Hugging Face token). |
| `config.agent-toolkit.yaml` | `hybrid_router_tier_candidates: {SIMPLE: [qwen3-4b], COMPLEX: [llama-3-1-8b]}` | The hybrid router picks between the two |
| `config.inference.yaml` | `litellm_reconcile: true` | An install leaves a running LiteLLM release as it is by default, so changed settings, such as the router's models, never reach it. `true` upgrades it with the current settings. |
| `config.agent-toolkit.yaml` | `pgvector_storage_class: "gp3"` | pgvector is PostgreSQL |
| `models.yaml` | `cpu: 8` on `qwen3-4b`, `cpu: 16` on `llama-3-1-8b` | `cpu: auto` sizes every model to the smallest free node; explicit values place one model per node |
| `models.yaml` | `node_selector: { booth/model-slot: a }` on `qwen3-4b` and `qwen3guard`, `{ booth/model-slot: b }` on `llama-3-1-8b` | Fixed places, each model on whole physical cores: 8 + 8 on node a, all 16 on node b. Without it the scheduler may put the guardrail next to Llama, and Llama then runs on 9 physical cores, most of them twice through hyperthreads. `cluster.sh up` labels the nodes. Needs `toolkit-manager-patches/ai-inference-node-selector.patch`. |

Keep `kubernetes_cpu_policy: nri-balloons`. EKS nodes run containerd 2.x, which has NRI enabled.

```bash
./toolkit_manager.sh install agent-toolkit
```

The first install takes about an hour, most of it model downloads. If it stops, fix the cause and run the same command again; it resumes.

## 4. Check

**Mac:**

```bash
kubectl get pods -A | grep -v -E "Running|Completed"      # no output
kubectl get llminferenceservice -n llm-inference          # qwen3-4b, llama-3-1-8b, qwen3guard: READY True
kubectl port-forward -n litellm svc/litellm 4000:4000 &
MASTER_KEY=$(kubectl get secret litellm-master-key -n litellm -o jsonpath='{.data.master_key}' | base64 -d)
curl -s http://127.0.0.1:4000/v1/chat/completions -H "Authorization: Bearer $MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"hybrid-router","messages":[{"role":"user","content":"Say hello."}]}'
```

The response's `choices[0].message.content` holds the reply.

From a network that allows outbound HTTPS, the gateway is also reachable through the load balancer. Map the hostnames to its address in `/etc/hosts`, and trust `env/local/logs/toolkit-manager-ca.crt` (`ai-solutions-ca.crt` on installs from before the rename):

```bash
dig +short $(kubectl get svc -n envoy-gateway-system -l gateway.envoyproxy.io/owning-gateway-name=eg-gateway \
  -o jsonpath='{.items[0].status.loadBalancer.ingress[0].hostname}')
```

## 5. Deploy the agent

**Container.** LiteLLM accepts mesh traffic only from the namespaces in `litellm_allowed_namespaces`. Add the agent's namespace in `env/local/config.agent-toolkit.yaml`, then reinstall LiteLLM:

```yaml
litellm_allowed_namespaces:
  - "{{ gateway_namespace | default('envoy-gateway-system') }}"
  - "{{ litellm_namespace | default('litellm') }}"
  - "{{ agent_sandbox_namespace }}"
  - "{{ kuberay_namespace }}"
  - "blackjack-booth"
```

```bash
./toolkit_manager.sh install agent-toolkit
```

Reinstall the whole layer, not only `litellm`. `install litellm` also runs the PostgreSQL role, which sets the `restricted` pod security level on every database consumer's namespace, Keycloak's included. Keycloak's pods need `baseline`, the level its own role sets, and only a full install runs that role again. Without it, Keycloak does not start after the next restart, and every login fails. `cluster.sh up` checks for this.

**Mac**, from the repository root. Build the agent image for the x86 nodes and push it to ECR:

```bash
REG=$(aws sts get-caller-identity --query Account --output text).dkr.ecr.us-east-1.amazonaws.com
aws ecr create-repository --repository-name blackjack-agent --image-scanning-configuration scanOnPush=true
aws ecr get-login-password | docker login --username AWS --password-stdin $REG
docker build --platform linux/amd64 -f deploy/agent.Dockerfile -t $REG/blackjack-agent:0.2.2 .
docker push $REG/blackjack-agent:0.2.2
```

Create a gateway key for the agent, limited to `hybrid-router`:

```bash
kubectl port-forward -n litellm svc/litellm 4000:4000 &
MASTER_KEY=$(kubectl get secret litellm-master-key -n litellm -o jsonpath='{.data.master_key}' | base64 -d)
AGENT_GATEWAY_KEY=$(curl -s http://127.0.0.1:4000/key/generate -H "Authorization: Bearer $MASTER_KEY" \
  -H "Content-Type: application/json" -d '{"key_alias": "blackjack-booth-agent", "models": ["hybrid-router"]}' | jq -r .key)
```

Create the namespace in the mesh and the secret with the gateway key, the toolkit's Redis URL, and a token the booth uses to call the agent:

```bash
kubectl create namespace blackjack-booth
kubectl label namespace blackjack-booth istio.io/dataplane-mode=ambient
AGENT_TOKEN=$(openssl rand -hex 16)
kubectl create secret generic blackjack-agent -n blackjack-booth \
  --from-literal=OPENAI_API_KEY="$AGENT_GATEWAY_KEY" \
  --from-literal=REDIS_URL="$(kubectl get secret redis-stack-server-credentials -n redis -o jsonpath='{.data.REDIS_URL}' | base64 -d)" \
  --from-literal=AGENT_TOKEN="$AGENT_TOKEN"
echo "$AGENT_TOKEN"
```

Deploy the agent and check it. After a code change, `deploy/eks/cluster.sh agent` builds, pushes, and deploys the image named in `agent.yaml` in one step:

```bash
sed "s/ACCOUNT_ID/$(aws sts get-caller-identity --query Account --output text)/" deploy/eks/agent.yaml | kubectl apply -f -
kubectl rollout status deploy/blackjack-agent -n blackjack-booth
kubectl run bj-check -n blackjack-booth --rm -i --restart=Never --image=curlimages/curl -- curl -s http://blackjack-agent/healthz
```

The response is `{"status":"ok"}`. The agent is served at `https://agent.blackjack.example.com` on the gateway. The booth PC connects to it with `scripts/connect_agent.sh` (the repository's README, part 2). `gateway-ca.pem` in this folder is this cluster's root CA, from `env/local/logs/toolkit-manager-ca.crt` (`ai-solutions-ca.crt` on installs from before the rename). Replace it after a new install.

## Stop and start

**Mac**, from the repository root:

```bash
deploy/eks/cluster.sh down     # stop the nodes, about 15 minutes to drain
deploy/eks/cluster.sh up       # start them again, about 30 minutes
deploy/eks/cluster.sh status   # nodes, and the services the booth needs
deploy/eks/cluster.sh install  # rerun the install only, after a settings change, with the nodes running
deploy/eks/cluster.sh tidy     # after an install: remove duplicate models, restart the agent, warm the models
deploy/eks/cluster.sh undeploy qwen2-5-coder-14b   # stop serving a model, before replacing it
```

Llama models are gated: put a Hugging Face token with access to them in `~/.blackjack-demo/hf_token` (mode 600), or export `HF_TOKEN`. `cluster.sh` passes it to the install.

`down` stops the Toolkit Manager container and scales both node groups to 0. The control plane, load balancer, and storage stay, at about $3 per day.

`up` signs in to AWS if needed (the sign-in opens a browser), starts Docker Desktop if it is not running, then repeats every step a stop needs. Each step is safe to repeat, so if one fails, fix the cause and run `up` again. `status` then reports `ok` for `blackjack-booth`, `litellm`, `llm-inference`, `keycloak`, `langfuse`, and `istio-system`.

The steps `up` runs:

1. **Start the nodes.** The two node groups scale back to 1 gateway node and 2 model nodes.
2. **Label and taint the gateway node.** Nodes come back with new names. Envoy Gateway runs only on a node labeled `control-plane`. The taint keeps the models off the gateway node.
   It also labels the two model nodes `booth/model-slot=a` and `=b`, by name order, for the models' `node_selector`.
3. **Delete the NRI pod on the gateway node.** The NRI plugin starts there before the taint is set, and it crash-loops, because the node has 8 vCPUs and the default policy reserves 16. The taint does not evict running pods, and the DaemonSet does not schedule it there again.
4. **Renew the Istio certificates.** They last one hour, so they expire while the nodes are off. cert-manager, which renews them, runs in the mesh and cannot start until they are valid. `up` takes it out of the mesh, lets it renew the certificates, and restarts `istiod`.
5. **Clear the models.** Their objects survive the stop, so their pods come back on whichever node is free before the install, and the install then cannot put them on their slots. `up` undeploys `llama-3-1-8b`, `qwen3-4b`, and `qwen3guard`; the weights stay on the volume, so nothing is downloaded again.
6. **Rerun `install agent-toolkit`** in the Toolkit Manager container, with `--force`. It puts cert-manager back in the mesh and writes NRI CPU policies for the new node names. Until then the model nodes run on the `default` policy.
7. **Check Keycloak's pod security level.** If it is not `baseline`, `up` sets it and restarts Keycloak (see step 5 of the deployment).
8. **Remove duplicate models in LiteLLM.** Each install rerun registers the models again, so every model would show up twice.
9. **Restart the agent.** It keeps its connections to LiteLLM from before the stop, and its first calls fail, so the table shows "LLM unavailable".
10. **Warm up the models and the router.** The first call to each model, and the first few through `hybrid-router`, can take over a minute after a start, longer than the agent waits (20 s): the table would show stock lines for the first turns.
11. **Set the `platform-admin` password** from the agent's token (see "Run the demo from a Mac"), then print `status`.

Steps 8 to 10 are `cluster.sh tidy`, which `install` also runs.

**Delete everything.** First delete the EFS mount targets, the file system, and the `blackjack-booth-efs` security group, then:

```bash
eksctl delete cluster -f deploy/eks/cluster.yaml
```

## Run the demo from a Mac

The Intel network blocks the cluster's load balancer, so the Mac reaches the cluster through `kubectl` tunnels. **Mac**, from the repository root:

```bash
deploy/eks/demo.sh trust-ca   # once: trust the cluster's certificate in the macOS keychain
deploy/eks/demo.sh start
```

`start` signs in to AWS if needed and opens three tunnels. Each tunnel restarts on its own if it drops:

| Local port | Goes to | Used by |
|---|---|---|
| 18081 | The agent | The booth (`AGENT_URL=http://host.docker.internal:18081` in `.env`) |
| 8443 | The toolkit's gateway | The LiteLLM, Keycloak, and Langfuse web pages |
| 4000 | LiteLLM's API | `demo.sh calls` |

Then it starts the booth, checks that the booth reaches the agent, and opens a Chrome window with three tabs:

| Tab | What it shows |
|---|---|
| `http://localhost:8000/play` | The game |
| `https://litellm-ui.blackjack.example.com/ui/` | LiteLLM. **Logs** lists each of the agent's calls under the key `blackjack-booth-agent`. |
| `https://langfuse.blackjack.example.com/` | Langfuse traces |

The window uses its own Chrome profile with no proxy, and it sends `*.blackjack.example.com` to the gateway tunnel. No `/etc/hosts` entries or `sudo` are needed. Other browsers and windows do not reach these pages.

LiteLLM and Langfuse sign in through Keycloak as `platform-admin`. The password comes from the agent's token, so it is strong and nobody has to type or copy it. `deploy/eks/cluster.sh up` sets it in Keycloak, prints it, and saves it in `~/.blackjack-demo/platform-admin-password`. The booth PC works out the same password from its token and prints it at every start, or with `./booth.sh login`. To set it again without a full `up`:

```bash
deploy/eks/cluster.sh admin-password
```

A new agent token gives a new password; run `admin-password` after changing the token.

Other commands:

```bash
deploy/eks/demo.sh status    # tunnels, booth, and agent
deploy/eks/demo.sh calls     # the agent's recent calls in LiteLLM
deploy/eks/demo.sh browser   # reopen the browser window
deploy/eks/demo.sh stop      # close the tunnels; ./booth.sh stop stops the booth
```

After a reboot or a long sleep, run `deploy/eks/demo.sh start` again. The AWS sign-in lasts as long as the SSO session, usually 8 to 12 hours. `start` opens the sign-in page when it has expired.

## What differs from an on-premises install

| On-premises | EKS | Where it is handled |
|---|---|---|
| Kubespray builds the cluster | eksctl builds it | `existing_kubernetes` |
| MetalLB gives the gateway an IP | AWS gives it a load balancer hostname | `metallb_enabled: false`, `langfuse_pin_issuer_host: false`, CoreDNS rule in `platform.yaml` |
| Control-plane nodes run the gateway | No visible control plane | The `gateway` node group, labeled and tainted |
| NFS or Ceph storage | EFS (shared) and EBS gp3 (databases) | `platform.yaml`, `*_storage_class: gp3` |

## Cost

| Item | Running | Stopped |
|---|---|---|
| 2 × m8i.8xlarge + 1 × m8i.2xlarge | about $4.10/hour | $0 |
| EKS control plane | $0.10/hour | $0.10/hour |
| Network Load Balancer | about $0.03/hour | about $0.03/hour |
| EFS (model cache, about 40 GB) | about $0.30/GB-month | same |
