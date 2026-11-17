# Run the agent on AWS EKS

Intel® Agent Toolkit and the booth's agent on an EKS cluster with Intel® Xeon® nodes, installed by [Toolkit Manager](https://github.com/intel/enterprise-ai-solutions) in bring-your-own-cluster mode (`existing_kubernetes`).

![Architecture](architecture.jpg)

| File | Purpose |
|---|---|
| `cluster.yaml` | eksctl: the cluster, its add-ons, and two node groups: `xeon` (2 × m8i.8xlarge, models) and `gateway` (1 × m8i.2xlarge, platform gateway) |
| `agent.yaml` | kubectl: the booth's agent service, served at `agent.blackjack.example.com` on the toolkit's gateway |
| `platform.yaml` | kubectl: the default EFS StorageClass, a gp3 StorageClass for databases, and the CoreDNS rule for the platform hostnames |
| `toolkit-manager.Dockerfile` | Ubuntu 24.04 image to run Toolkit Manager from a Mac. Toolkit Manager supports Ubuntu and RHEL only. |

The examples use account `902415107800`, region `us-east-1`, and the domain `blackjack.example.com`. Each command block says where it runs: **Mac** or **container**.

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
git clone https://github.com/intel/enterprise-ai-solutions.git && cd enterprise-ai-solutions
./es_auto_installer.sh configure
./es_auto_installer.sh init agent-toolkit
```

Set these values in `env/local/` before installing. Leave everything else at its default.

| File | Setting | Why |
|---|---|---|
| `global_config.yaml` | `existing_kubernetes: "/work/eks-kubeconfig"` | Install onto EKS; skip building a cluster |
| `global_config.yaml` | `storage_backend: custom` and `storage_custom_storageclass: "efs-sc"` | Use the default EFS class |
| `global_config.yaml` | `postgresql_storage_class: "gp3"` | PostgreSQL must own its data directory |
| `global_config.yaml` | `metallb_enabled: false` | The AWS Load Balancer Controller provides `LoadBalancer` Services |
| `global_config.yaml` | `base_domain_name: "blackjack.example.com"` | Hostname for the gateway |
| `config.inference.yaml` | `langfuse_pin_issuer_host: false` | The AWS gateway address is a DNS name, not an IP; CoreDNS resolves the platform hosts instead |
| `config.agent-toolkit.yaml` | `llm_services_autodeploy_models: ["qwen3-4b", "qwen2-5-coder-14b"]` | One model per m8i.8xlarge |
| `config.agent-toolkit.yaml` | `hybrid_router_tier_candidates: {SIMPLE: [qwen3-4b], COMPLEX: [qwen2-5-coder-14b]}` | The hybrid router picks between the two |
| `config.agent-toolkit.yaml` | `pgvector_storage_class: "gp3"` | pgvector is PostgreSQL |
| `models.yaml` | `cpu: 8` on `qwen3-4b`, `cpu: 16` on `qwen2-5-coder-14b` | `cpu: auto` sizes every model to the smallest free node; explicit values place one model per node |

Keep `kubernetes_cpu_policy: nri-balloons`. EKS nodes run containerd 2.x, which has NRI enabled.

```bash
./es_auto_installer.sh install agent-toolkit
```

The first install takes about an hour, most of it model downloads. If it stops, fix the cause and run the same command again; it resumes.

## 4. Check

**Mac:**

```bash
kubectl get pods -A | grep -v -E "Running|Completed"      # no output
kubectl get llminferenceservice -n llm-inference          # qwen3-4b, qwen2-5-coder-14b, qwen3guard: READY True
kubectl port-forward -n litellm svc/litellm 4000:4000 &
MASTER_KEY=$(kubectl get secret litellm-master-key -n litellm -o jsonpath='{.data.master_key}' | base64 -d)
curl -s http://127.0.0.1:4000/v1/chat/completions -H "Authorization: Bearer $MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"hybrid-router","messages":[{"role":"user","content":"Say hello."}]}'
```

The response's `choices[0].message.content` holds the reply.

From a network that allows outbound HTTPS, the gateway is also reachable through the load balancer. Map the hostnames to its address in `/etc/hosts`, and trust `env/local/logs/ai-solutions-ca.crt`:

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
./es_auto_installer.sh install litellm
```

**Mac**, from the repository root. Build the agent image for the x86 nodes and push it to ECR:

```bash
REG=$(aws sts get-caller-identity --query Account --output text).dkr.ecr.us-east-1.amazonaws.com
aws ecr create-repository --repository-name blackjack-agent --image-scanning-configuration scanOnPush=true
aws ecr get-login-password | docker login --username AWS --password-stdin $REG
docker build --platform linux/amd64 -f deploy/agent.Dockerfile -t $REG/blackjack-agent:0.1.2 .
docker push $REG/blackjack-agent:0.1.2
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

Deploy the agent and check it:

```bash
sed "s/ACCOUNT_ID/$(aws sts get-caller-identity --query Account --output text)/" deploy/eks/agent.yaml | kubectl apply -f -
kubectl rollout status deploy/blackjack-agent -n blackjack-booth
kubectl run bj-check -n blackjack-booth --rm -i --restart=Never --image=curlimages/curl -- curl -s http://blackjack-agent/healthz
```

The response is `{"status":"ok"}`. The agent is served at `https://agent.blackjack.example.com` on the gateway.

## Stop and start

**Stop** (about 15 minutes to drain). The control plane, load balancer, and storage stay, at about $3 per day:

```bash
docker stop toolkit-manager
for ng in xeon gateway; do eksctl scale nodegroup --cluster blackjack-booth --name $ng --nodes 0 --nodes-min 0; done
```

**Start.** Nodes come back with new names, so label and taint the gateway node again:

```bash
eksctl scale nodegroup --cluster blackjack-booth --name gateway --nodes 1
eksctl scale nodegroup --cluster blackjack-booth --name xeon --nodes 2
GW=$(kubectl get nodes -l workload-class=platform -o jsonpath='{.items[0].metadata.name}')
kubectl label node $GW node-role.kubernetes.io/control-plane="" && kubectl taint node $GW node-role.kubernetes.io/control-plane=:NoSchedule
```

The NRI plugin starts on the gateway node before the taint is set, and it crash-loops there, because the node has 8 vCPUs and the default policy reserves 16. The taint does not evict running pods, so delete it once. The DaemonSet does not schedule it there again:

```bash
kubectl delete pod -n kube-system -l app.kubernetes.io/name=nri-resource-policy-balloons --field-selector spec.nodeName=$GW
```

Istio certificates last one hour, so after a stop longer than that they have expired. cert-manager, which renews them, runs in the mesh and cannot start until they are valid. Take it out of the mesh, let it renew the certificates, and restart `istiod`. The next install puts the label back.

```bash
kubectl label namespace cert-manager istio.io/dataplane-mode-
kubectl delete pod -n cert-manager --all
kubectl wait --for=condition=Ready pod --all -n cert-manager --timeout=5m
kubectl rollout restart deployment/istiod -n istio-system
kubectl get pods -n istio-system              # ztunnel 1/1 on every node
```

Then rerun `./es_auto_installer.sh install agent-toolkit` in the container (`docker start -ai toolkit-manager`). The rerun also writes NRI CPU policies for the new node names; until then the model nodes run on the `default` policy.

**Delete everything.** First delete the EFS mount targets, the file system, and the `blackjack-booth-efs` security group, then:

```bash
eksctl delete cluster -f deploy/eks/cluster.yaml
```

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
