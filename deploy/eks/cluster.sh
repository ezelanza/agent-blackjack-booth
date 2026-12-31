#!/usr/bin/env bash
# Start, stop, and check the booth's EKS cluster. Runs on macOS (Homebrew, Docker Desktop).
#
#   deploy/eks/cluster.sh create   a new cluster, from nothing to a deployed agent (about 1.5 hours); safe to rerun
#   deploy/eks/cluster.sh connect  print the command that connects the booth PC to the agent
#   deploy/eks/cluster.sh up       start the nodes, repair what a stop breaks, rerun the install, check
#   deploy/eks/cluster.sh down     stop the nodes; the control plane, storage, and load balancer stay
#   deploy/eks/cluster.sh status   nodes, and the services the booth needs
#   deploy/eks/cluster.sh install  rerun the install only, after a settings change, with the nodes running
#   deploy/eks/cluster.sh agent    build the agent image, push it to ECR, and deploy it (after a code change)
#   deploy/eks/cluster.sh undeploy <model>   stop serving a model, for example before replacing it
#   deploy/eks/cluster.sh admin-password     set the platform-admin password from the agent's token ("up" does it too)
#   deploy/eks/cluster.sh tidy     after an install: remove duplicate models if any, restart the agent, warm the models and the agent
#   deploy/eks/cluster.sh ecr-keep keep only the newest 5 agent images in ECR ("agent" does it after each push)
#   deploy/eks/cluster.sh links    the platform's web pages and API, at the domain below
#   deploy/eks/cluster.sh tls      renew the domain's certificate (certbot) and give the gateway the new one
#   deploy/eks/cluster.sh new-demo <name> [model...]   a namespace for a new demo, with its own LiteLLM key
#                                  (all models, or only those named) and the toolkit's Redis; the booth is untouched
#
# Gated models (Llama) need a Hugging Face token: HF_TOKEN, or the file ~/.blackjack-demo/hf_token.
# The platform's domain: ~/.blackjack-demo/domain (default blackjack.example.com, a made-up name with a
# self-signed certificate). A real domain needs its certificate in ~/.blackjack-demo/tls/{fullchain,privkey}.pem.
#
# "up" takes about 30 minutes, most of it the install rerun. Every step of "create" and "up" is safe
# to repeat, so if a step fails, fix the cause and run the same command again.
set -euo pipefail
cd "$(dirname "$0")/../.."
# The command-line tools. Missing ones are installed with Homebrew when it is there; otherwise named.
missing=$(for t in aws eksctl kubectl helm jq; do command -v "$t" >/dev/null || printf ' %s' "$t"; done)
if [ -n "$missing" ] && command -v brew >/dev/null; then
  printf '\n\033[1m== Install%s with Homebrew\033[0m\n' "$missing"
  brew install $(for t in $missing; do [ "$t" = aws ] && echo awscli || echo "$t"; done)
  missing=$(for t in aws eksctl kubectl helm jq; do command -v "$t" >/dev/null || printf ' %s' "$t"; done)
fi
[ -z "$missing" ] || { echo "Missing on this machine:$missing. Install them, then run again." >&2; exit 1; }
# AWS sign-in: AWS_PROFILE when set. Otherwise the owner's SSO profile when this machine has it, else
# the default credentials (aws configure). On the Booth Ops instance (USE_INSTANCE_ROLE=1): its IAM role.
OWNER_PROFILE=AWSAdministratorAccess-902415107800
if [ -n "${USE_INSTANCE_ROLE:-}" ]; then unset AWS_PROFILE
elif [ -z "${AWS_PROFILE:-}" ] && aws configure list-profiles 2>/dev/null | grep -qx "$OWNER_PROFILE"; then export AWS_PROFILE=$OWNER_PROFILE
fi
export AWS_REGION=${CLUSTER_REGION:-us-east-1}   # the cluster's region, whatever the shell sets
CLUSTER=${CLUSTER:-blackjack-booth}
# The kubectl context eksctl (or `aws eks update-kubeconfig`) made for this cluster; KUBE_CONTEXT overrides.
kube_context() {
  kubectl config get-contexts -o name 2>/dev/null \
    | grep -E "@${CLUSTER}\.${AWS_REGION}\.eksctl\.io\$|^arn:aws:eks:${AWS_REGION}:[0-9]+:cluster/${CLUSTER}\$" | head -1
}
# Looked up on first use, so "create" can make the cluster (and its context) first.
CTX=${KUBE_CONTEXT:-}
need_ctx() {
  [ -n "$CTX" ] && return
  CTX=$(kube_context || true)
  [ -n "$CTX" ] || { echo "No kubectl context for cluster $CLUSTER in $AWS_REGION. Run: aws eks update-kubeconfig --name $CLUSTER --region $AWS_REGION, or set KUBE_CONTEXT." >&2; exit 1; }
}
TM=${TM_CONTAINER:-toolkit-manager}
DOMAIN=${DOMAIN:-$(cat "$HOME/.blackjack-demo/domain" 2>/dev/null || echo blackjack.example.com)}
TLS_DIR=${TLS_DIR:-$HOME/.blackjack-demo/tls}
HF_TOKEN=${HF_TOKEN:-$(cat "$HOME/.blackjack-demo/hf_token" 2>/dev/null || true)}
export HF_TOKEN

k() { need_ctx; kubectl --context "$CTX" "$@"; }

DEDUPE_MODELS='
import os, json, urllib.request
H = {"Authorization": "Bearer " + os.environ["PROXY_MASTER_KEY"], "Content-Type": "application/json"}
def call(path, body=None):
    req = urllib.request.Request("http://localhost:4000" + path, headers=H,
                                 data=json.dumps(body).encode() if body else None)
    return json.load(urllib.request.urlopen(req))
seen = set()
for m in call("/model/info")["data"]:
    i = m.get("model_info", {})
    key = (m["model_name"], m["litellm_params"].get("api_base"))
    if not i.get("db_model"):
        continue
    if key in seen:
        call("/model/delete", {"id": i["id"]})
        print("  removed a second", m["model_name"])
    seen.add(key)
print("  models:", ", ".join(sorted({m["model_name"] for m in call("/model/info")["data"]})))
'
WARM_MODELS='
import os, json, time, urllib.request
H = {"Authorization": "Bearer " + os.environ["PROXY_MASTER_KEY"], "Content-Type": "application/json"}
names = sorted({m["model_name"] for m in json.load(urllib.request.urlopen(urllib.request.Request(
    "http://localhost:4000/model/info", headers=H)))["data"]} - {"hybrid-router"})
for name in names:
    t = time.time()
    body = {"model": name, "max_tokens": 5, "messages": [{"role": "user", "content": "Say ok. %d" % t}]}
    try:
        urllib.request.urlopen(urllib.request.Request("http://localhost:4000/v1/chat/completions",
                               headers=H, data=json.dumps(body).encode()), timeout=180).read()
        print("  %s answered in %.0f s" % (name, time.time() - t))
    except Exception as e:
        print("  %s did not answer: %s" % (name, e))
# The agent goes through hybrid-router, whose own first calls are slow too (4 x 20 s timeouts after
# a start, 2026-11-21). Call it until it answers fast, with a routine and a hard-spot style prompt.
for i in range(6):
    t = time.time()
    hard = i % 2
    msg = ("This is a hard spot. Think carefully: hard 16 against a dealer 10, true count +2. Say one line. %d" if hard
           else "Say ok. %d") % t
    body = {"model": "hybrid-router", "max_tokens": 20, "messages": [{"role": "user", "content": msg}]}
    try:
        urllib.request.urlopen(urllib.request.Request("http://localhost:4000/v1/chat/completions",
                               headers=H, data=json.dumps(body).encode()), timeout=180).read()
        dt = time.time() - t
        print("  hybrid-router (%s) answered in %.0f s" % ("hard" if hard else "routine", dt))
        if i >= 1 and dt < 8:
            break
    except Exception as e:
        print("  hybrid-router did not answer: %s" % e)
'

# The warm-up above uses short prompts. The agent's own prompt (persona, table, visitor notes) is much
# longer and also goes through the guardrail, so its first call can still pass the agent's 20 s limit
# ("LLM unavailable: APITimeoutError", 2026-11-26). Play two real turns through the agent itself.
WARM_AGENT='
import json, os, time, urllib.request
from booth.cards import parse_many
from booth.rules import Rules
from booth.table import Observation, Table
def state(ace, up):
    t = Table(["Warm-up"], "Ace", agent_seat=1, rules=Rules())
    o = lambda m: Observation({0: parse_many(["9s", "9d"]), 1: parse_many(ace)}, parse_many([up]), marker=m)
    t.observe(o(0)); t.observe(o(1))
    return t.public_state()
H = {"Content-Type": "application/json"}
if os.getenv("AGENT_TOKEN"):
    H["Authorization"] = "Bearer " + os.environ["AGENT_TOKEN"]
for i, (ace, up) in enumerate([(["Ts", "6d"], "Th"), (["Ts", "9d"], "5h"), (["Ts", "6d"], "Th")]):
    t = time.time()
    body = json.dumps({"state": state(ace, up)}).encode()
    try:
        d = json.load(urllib.request.urlopen(urllib.request.Request(
            "http://localhost:8080/sessions/warm-up/play", data=body, headers=H), timeout=180))
        dt = time.time() - t
        print("  agent (%s) answered in %.0f s: model %s%s" % ("hard spot" if d.get("hard_spot") else "routine", dt,
              d.get("model") or "none", ", " + d["note"] if d.get("note") else ""))
        if i >= 1 and d.get("model") and dt < 8:
            break
    except Exception as e:
        print("  agent did not answer: %s" % e)
        d = {}
raise SystemExit(0 if d.get("model") else 1)   # 1: no turn reached a model
'

# Toolkit Manager's checkout in the container: /work/toolkit-manager (a clone of intel/toolkit-manager)
# or /work/enterprise-ai-solutions (a clone from before the rename). TM_CHECKOUT overrides.
tm_checkout() {
  local d
  for d in ${TM_CHECKOUT:-} /work/toolkit-manager /work/enterprise-ai-solutions; do
    docker exec "$TM" test -d "$d/.git" && { echo "$d"; return; }
  done
  echo "No Toolkit Manager checkout under /work in the $TM container (set TM_CHECKOUT)" >&2
  return 1
}

# tm CMD...: run a command in the Toolkit Manager container, in its checkout
tm() {
  docker_up
  docker start "$TM" >/dev/null
  TM_DIR=${TM_DIR:-$(tm_checkout)}
  tm_patches
  docker exec $([ -t 0 ] && echo -it) -e KUBECONFIG=/work/eks-kubeconfig $([ -n "${AWS_PROFILE:-}" ] && printf '%s' "-e AWS_PROFILE") -e AWS_REGION -e HF_TOKEN \
    -w "$TM_DIR" "$TM" "$@"
}

# tm_installer ARGS...: Toolkit Manager's installer, toolkit_manager.sh, or es_auto_installer.sh
# in a checkout from before the rename.
tm_installer() {
  tm sh -c 'if [ -x ./toolkit_manager.sh ]; then exec ./toolkit_manager.sh "$@"; else exec ./es_auto_installer.sh "$@"; fi' tm "$@"
}
say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }

login() {
  aws sts get-caller-identity >/dev/null 2>&1 && return
  if [ -n "${AWS_PROFILE:-}" ] && { aws configure get sso_session >/dev/null 2>&1 || aws configure get sso_start_url >/dev/null 2>&1; }; then
    say "Sign in to AWS (a browser window opens)"
    aws sso login && return
  fi
  echo "Not signed in to AWS. Sign in first (aws configure, or aws configure sso), then run this again." >&2
  exit 1
}

# The Hugging Face token, for the gated Llama model. Asked once, saved in ~/.blackjack-demo/hf_token.
hf_token() {
  [ -n "$HF_TOKEN" ] && return
  [ -t 0 ] || { echo "No Hugging Face token: set HF_TOKEN or save it in ~/.blackjack-demo/hf_token." >&2; exit 1; }
  echo "A Hugging Face token with access to meta-llama/Llama-3.1-8B-Instruct is needed"
  echo "(request access on https://huggingface.co/meta-llama/Llama-3.1-8B-Instruct, token on https://huggingface.co/settings/tokens)."
  read -rsp "Hugging Face token: " HF_TOKEN; echo
  [ -n "$HF_TOKEN" ] || { echo "No token typed." >&2; exit 1; }
  mkdir -p "$HOME/.blackjack-demo"
  (umask 077; echo "$HF_TOKEN" > "$HOME/.blackjack-demo/hf_token")
  export HF_TOKEN
  echo "  saved in ~/.blackjack-demo/hf_token"
}

# The two model nodes get the labels booth/model-slot=a and =b, which the models require
# (node_selector in Toolkit Manager's env/local/models.yaml): qwen3-4b and qwen3guard on a,
# llama-3-1-8b on b (6 cores), each on whole physical cores. The platform pods land on either node, and
# when most of them share one, their pool takes some of its physical cores too. So slot a, which needs
# all 16, goes to the node with fewer CPU requests. While models run, the slots stay where they are.
# A start can briefly show a third node (AWS launches a stand-in when a zone is out of
# m8i.8xlarge capacity, then terminates the extra one), so this waits up to 10 minutes for 2.
label_model_slots() {
  say "Label the model nodes"
  local nodes slots running
  for i in $(seq 1 40); do
    nodes=$(k get nodes -l workload-class=inference -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}' | sort)
    [ "$(echo "$nodes" | grep -c .)" -eq 2 ] && break
    [ "$i" -eq 1 ] && echo "  $(echo "$nodes" | grep -c .) model nodes, waiting for 2 (a zone rebalance or a capacity retry settles in a few minutes)"
    [ "$i" -eq 40 ] && { echo "Expected 2 model nodes after 10 minutes, found: $(echo $nodes)" >&2; exit 1; }
    sleep 15
  done
  slots=$(k get nodes -l workload-class=inference -o json | jq -r '[.items[].metadata.labels["booth/model-slot"] // "-"] | sort | join("")')
  # Pods being deleted still say Running: `up` gets here right after it clears the models.
  running=$(k get pods -n llm-inference -o json | jq '[.items[] | select(.status.phase == "Running" and .metadata.deletionTimestamp == null)] | length')
  if [ "$slots" = ab ] && [ "$running" -gt 0 ]; then
    echo "  models are running: the slots stay as they are"
    return 0
  fi
  nodes=$(nodes_by_load "$nodes")
  k label node "$(echo "$nodes" | sed -n 1p)" booth/model-slot=a --overwrite
  k label node "$(echo "$nodes" | sed -n 2p)" booth/model-slot=b --overwrite
}

# The given nodes (one per line), the one with the fewest CPU requests first; by name when equal.
# The models' own pods don't count.
nodes_by_load() {
  k get pods -A --field-selector=status.phase!=Succeeded,status.phase!=Failed -o json | jq -r --arg nodes "$1" '
    def mcpu: if . == null then 0 else tostring | if endswith("m") then .[:-1] | tonumber else tonumber * 1000 end end;
    [.items[] | select(.metadata.namespace != "llm-inference")
      | {node: .spec.nodeName, cpu: ([.spec.containers[].resources.requests.cpu | mcpu] | add)}] as $pods
    | [$nodes | split("\n")[] | select(. != "") | . as $n
      | {node: $n, cpu: ([$pods[] | select(.node == $n) | .cpu] | add // 0)}]
    | sort_by(.cpu, .node)[].node'
}

# Fixes to Toolkit Manager the booth needs, kept in deploy/eks/toolkit-manager-patches until they
# are upstream. Each is applied once; an update of Toolkit Manager that drops one gets it back.
#   ai-inference-node-selector.patch   models.yaml node_selector: required node labels
#                                      (.v1: the same fix for Inference Toolkit checkouts before 2026-11)
#   seaweedfs-max-volumes.patch        seaweedfs_max_volumes, so SeaweedFS can store data on EFS
#   nri-probe-wait-every-node.patch    the NRI role measures every node, not only the first to start
#                                      (fixed upstream in toolkit-manager: skipped there)
# A patch may come in versions (name.patch, name.v1.patch): the first that fits the checkout is used.
# fixed_upstream PATCH DIR: the checkout already has the fix, in its own form.
fixed_upstream() {
  case "$(basename "$1")" in
    nri-probe-wait-every-node.patch)
      docker exec -w "$2" "$TM" grep -q updatedNumberScheduled roles/nri_cpu_balloons/tasks/generate_balloon_types.yaml ;;
    seaweedfs-max-volumes.patch)
      docker exec -w "$2" "$TM" grep -q seaweedfs_max_volumes roles/seaweedfs/tasks/install.yaml ;;
    *) return 1 ;;
  esac
}
tm_patches() {
  local p name base dir done=" " failed=" "
  for p in deploy/eks/toolkit-manager-patches/*.patch; do
    name=$(basename "$p"); base=${name%%.*}
    case "$done" in *" $base "*) continue ;; esac
    case "$name" in
      ai-inference-*) dir=$TM_DIR/ext/enterprise.ai-inference ;;
      *)              dir=$TM_DIR ;;
    esac
    docker exec "$TM" test -d "$dir" || continue   # not cloned yet: init clones it, the next command patches it
    docker cp "$p" "$TM:/tmp/$name" >/dev/null
    if docker exec -w "$dir" "$TM" git apply --reverse --check "/tmp/$name" 2>/dev/null || fixed_upstream "$p" "$dir"; then
      done="$done$base "
    elif docker exec -w "$dir" "$TM" git apply "/tmp/$name" 2>/dev/null; then
      echo "  applied $name"
      done="$done$base "
    else
      failed="$failed$base "
    fi
  done
  for base in $failed; do
    case "$done" in
      *" $base "*) ;;
      *) echo "  $base: no version of this patch applies; Toolkit Manager changed there. Check whether it is fixed upstream." >&2
         exit 1 ;;
    esac
  done
}

# The install runs in the Toolkit Manager container, so Docker Desktop must be running.
docker_up() {
  command -v docker >/dev/null || { echo "Docker is missing. Install Docker Desktop (https://www.docker.com/products/docker-desktop/), then run again." >&2; exit 1; }
  docker info >/dev/null 2>&1 && return
  say "Start Docker Desktop"
  if [ "$(uname)" = Darwin ]; then open -a Docker; else sudo systemctl start docker; fi
  for _ in $(seq 1 60); do docker info >/dev/null 2>&1 && return; sleep 5; done
  echo "Docker Desktop did not start in 5 minutes. Start it by hand, then run this again." >&2
  exit 1
}

wait_for_nodes() {
  for _ in $(seq 1 80); do  # up to 20 minutes
    local ready gw
    ready=$(k get nodes --no-headers 2>/dev/null | awk '$2 == "Ready"' | wc -l | tr -d ' ')
    gw=$(k get nodes -l workload-class=platform --no-headers 2>/dev/null | awk '$2 == "Ready"' | wc -l | tr -d ' ')
    echo "  $ready nodes ready (need 3, with the gateway node)"
    [ "$ready" -ge 3 ] && [ "$gw" -ge 1 ] && return
    sleep 15
  done
  echo "The nodes did not become ready in 20 minutes. Check the node groups in the EKS console." >&2
  exit 1
}

# New nodes have new names. Envoy Gateway runs only on a node labeled control-plane, and the
# taint keeps model pods and the NRI CPU policy off the small gateway node (deploy/eks/reference.md, "What up does").
gateway_node() {
  say "Label and taint the gateway node"
  local gw
  gw=$(k get nodes -l workload-class=platform -o jsonpath='{.items[0].metadata.name}')
  k label node "$gw" node-role.kubernetes.io/control-plane="" --overwrite
  k taint node "$gw" node-role.kubernetes.io/control-plane=:NoSchedule --overwrite
  k delete pod -n kube-system -l app.kubernetes.io/name=nri-resource-policy-balloons \
    --field-selector spec.nodeName="$gw" --ignore-not-found
}

# What this start brings: the demo's version, the agent's, and the commits since the last successful start.
# One line, because Booth Ops posts each "== " line to Slack.
LAST_UP="$HOME/.blackjack-demo/last-up"
whats_new() {
  local head last agent log n
  head=$(git rev-parse --short HEAD 2>/dev/null) || return 0
  agent=$(sed -n 's/^ *image: .*blackjack-agent:\([^ ]*\).*/\1/p' deploy/eks/agent.yaml)
  last=$(cat "$LAST_UP" 2>/dev/null || true)
  if [ -z "$last" ] || ! git merge-base --is-ancestor "$last" HEAD 2>/dev/null; then
    say "Demo version $head, agent $agent"
    return 0
  fi
  log=$(git log --no-merges --format=%s "$last..HEAD")
  if [ -z "$log" ]; then say "Demo version $head, agent $agent: nothing changed since the last start"; return 0; fi
  n=$(printf '%s\n' "$log" | wc -l | tr -d ' ')
  log=$(printf '%s\n' "$log" | awk 'NR <= 8 {printf "%s%s", (NR > 1 ? "; " : ""), $0} END {if (NR > 8) printf "; and %d more", NR - 8}')
  say "Demo version $head, agent $agent. New since the last start ($n): $log"
}

up() {
  login
  whats_new
  say "Start the nodes"
  eksctl scale nodegroup --cluster "$CLUSTER" --name gateway --nodes 1 --nodes-min 0
  eksctl scale nodegroup --cluster "$CLUSTER" --name xeon --nodes 2 --nodes-min 0
  wait_for_nodes

  gateway_node
  label_model_slots

  # Istio certificates last one hour, so they expire while the nodes are off. cert-manager renews
  # them but runs in the mesh, so take it out, let it renew, and restart istiod. The install puts it back.
  say "Renew the Istio certificates"
  k label namespace cert-manager istio.io/dataplane-mode- 2>/dev/null || true
  k delete pod -n cert-manager --all
  k wait --for=condition=Ready pod --all -n cert-manager --timeout=10m
  k rollout restart deployment/istiod -n istio-system
  k rollout status deployment/istiod -n istio-system --timeout=10m
  k rollout status daemonset/ztunnel -n istio-system --timeout=10m

  # The models' objects survive the stop, so their pods come back on whichever node is free, before
  # the install, and the install then cannot place them on their slots (the NRI pre-flight finds no
  # free cores). Remove them; the install deploys each one fresh on its slot. Weights stay on the PVC.
  say "Clear the models, so the install places each on its slot"
  for m in llama-3-1-8b qwen3-4b qwen3guard; do tm ./model-manager undeploy "$m" || true; done

  install
  mkdir -p "${LAST_UP%/*}"
  git rev-parse HEAD > "$LAST_UP" 2>/dev/null || true
  say "platform-admin password"
  admin_password
}

# What every start needs after the install: one copy of each model, fresh agent connections, warm models.
tidy() {
  login
  # An install rerun with the models still deployed (`install`, not `up`, which clears them first) can register
  # them in LiteLLM again, so each shows up twice. Checked every time; shown only when something was removed.
  local dupes
  dupes=$(k exec -n litellm deploy/litellm -c litellm -- python -c "$DEDUPE_MODELS")
  if [[ $dupes == *"removed a second"* ]]; then
    say "Remove duplicate models in LiteLLM"
    printf '%s\n' "$dupes"
  fi

  # The agent keeps its connections to LiteLLM from before the stop, and its first calls fail
  # ("LLM unavailable"). A restart gives it fresh ones.
  if k get deployment/blackjack-agent -n blackjack-booth >/dev/null 2>&1; then
    say "Restart the agent"
    k rollout restart deployment/blackjack-agent -n blackjack-booth
    k rollout status deployment/blackjack-agent -n blackjack-booth --timeout=10m
  fi

  # The first call to each model after a start is slow (up to 80 s): make it here, not at the table.
  say "Warm up the models"
  k exec -n litellm deploy/litellm -c litellm -- python -c "$WARM_MODELS"
  if k get deployment/blackjack-agent -n blackjack-booth >/dev/null 2>&1; then
    say "Warm up the agent (two real turns)"
    # After a start, the agent restarted above while the models were still cold can keep failing
    # every turn (2026-11-28: three timeouts; a restart with warm models fixed it). Restart once more.
    if ! k exec -n blackjack-booth deploy/blackjack-agent -- python -c "$WARM_AGENT"; then
      echo "  no turn reached a model: restarting the agent, with the models warm now"
      k rollout restart deployment/blackjack-agent -n blackjack-booth
      k rollout status deployment/blackjack-agent -n blackjack-booth --timeout=10m
      k exec -n blackjack-booth deploy/blackjack-agent -- python -c "$WARM_AGENT" \
        || echo "  the agent still gets no model answer: check LiteLLM and the agent's logs" >&2
    fi
  fi
}

# The whole layer, never one component: a component alone can leave other namespaces wrong
# (see "Keycloak" below). The rerun also writes NRI CPU policies for the new node names.
# First install: the Toolkit Manager container, its checkout, configure and init. Every run: the
# booth's settings in env/local (booth_settings.py). Each part is skipped when it is already there.
# The booth's settings into env/local, with the domain and, for a real domain, its certificate (copied
# into the container, readable only by its user). Extra arguments go to booth_settings.py.
booth_settings() {
  local tls=()
  if [ -f "$TLS_DIR/fullchain.pem" ] && [ -f "$TLS_DIR/privkey.pem" ]; then
    docker exec "$TM" sh -c 'mkdir -p /work/certs && chmod 700 /work/certs'
    docker exec -i "$TM" sh -c 'cat > /work/certs/fullchain.pem' < "$TLS_DIR/fullchain.pem"
    docker exec -i "$TM" sh -c 'umask 077; cat > /work/certs/privkey.pem' < "$TLS_DIR/privkey.pem"
    tls=(--tls-cert /work/certs/fullchain.pem --tls-key /work/certs/privkey.pem)
  elif [ "$DOMAIN" != blackjack.example.com ]; then
    echo "The domain is $DOMAIN, but $TLS_DIR has no fullchain.pem and privkey.pem. Get the certificate (deploy/eks/cluster.sh tls) or copy it there." >&2
    exit 1
  fi
  docker cp deploy/eks/booth_settings.py "$TM:/tmp/booth_settings.py"
  tm python3 /tmp/booth_settings.py env/local --domain "$DOMAIN" "${tls[@]}" "$@"
}

tm_bootstrap() {
  docker_up
  if ! docker container inspect "$TM" >/dev/null 2>&1; then
    say "Create the Toolkit Manager container"
    docker build -f deploy/eks/toolkit-manager.Dockerfile -t toolkit-manager deploy/eks
    mkdir -p "$HOME/toolkit-manager"
    k config view --minify --flatten > "$HOME/toolkit-manager/eks-kubeconfig"
    docker run -d --name "$TM" -v "$HOME/.aws:/home/tm/.aws" -v "$HOME/toolkit-manager:/work" \
      -e AWS_PROFILE -e AWS_REGION -e KUBECONFIG=/work/eks-kubeconfig toolkit-manager sleep infinity >/dev/null
  fi
  docker start "$TM" >/dev/null
  if ! tm_checkout >/dev/null 2>&1; then
    say "Clone Toolkit Manager"
    docker exec "$TM" git clone -q https://github.com/intel/toolkit-manager.git /work/toolkit-manager
  fi
  TM_DIR=$(tm_checkout)
  tm test -d .venv || { say "Configure Toolkit Manager (once)"; tm_installer configure; }
  tm test -f env/local/global_config.yaml || { say "Seed env/local"; tm_installer init agent-toolkit; }
  say "Write the booth's settings into env/local"
  booth_settings
}

keycloak_level() {
  say "Keycloak"
  if [ "$(k get ns keycloak -o jsonpath='{.metadata.labels.pod-security\.kubernetes\.io/enforce}')" != baseline ]; then
    k label namespace keycloak pod-security.kubernetes.io/enforce=baseline --overwrite
    k rollout restart deployment/keycloak-operator -n keycloak
    k rollout restart statefulset/keycloak -n keycloak
  fi
  k rollout status statefulset/keycloak -n keycloak --timeout=10m
}

install() {
  login
  tm_bootstrap
  label_model_slots
  say "Install Agent Toolkit (about 20 minutes; the first install about an hour)"
  tm_installer install agent-toolkit --force

  # The postgresql role labels every database consumer's namespace "restricted", but Keycloak's pods
  # need "baseline", the level the keycloak role sets. When the keycloak role does not run after it,
  # Keycloak cannot start, and every login fails. Put back the keycloak role's level if needed.
  keycloak_level
  domain_names

  agent_if_changed
  tidy
  status
}

# The names under the domain, after a domain change: the cluster DNS rule (platform.yaml, with the EFS
# file system already in use) and the agent's route.
domain_names() {
  local fs
  fs=$(k get storageclass efs-sc -o jsonpath='{.parameters.fileSystemId}' 2>/dev/null || true)
  [ -n "$fs" ] && platform_yaml "$fs" | k apply -f - >/dev/null
  if k get httproute blackjack-agent -n blackjack-booth >/dev/null 2>&1; then
    k patch httproute blackjack-agent -n blackjack-booth --type merge \
      -p "{\"spec\":{\"hostnames\":[\"agent.$DOMAIN\"]}}" >/dev/null
  fi
  if [ -n "$fs" ] && ! k get configmap coredns -n kube-system -o jsonpath='{.data.Corefile}' \
       | grep -qF "$(printf '%s' "$DOMAIN" | sed 's/\./\\./g')"; then
    echo "  the cluster DNS rule does not name $DOMAIN" >&2
  fi
  k rollout restart deployment/coredns -n kube-system >/dev/null
}

# The platform's pages and API, from its routes.
links() {
  login
  local hosts
  hosts=$(k get httproute -A -o jsonpath='{range .items[*]}{.spec.hostnames[*]}{"\n"}{end}' | tr ' ' '\n' | grep -v '^$' | sort -u)
  if [ -n "$hosts" ] && ! printf '%s\n' "$hosts" | grep -q "\.$DOMAIN\$"; then
    echo "The domain is set to $DOMAIN, but the platform still serves the names below: an install moves them"
    echo "(deploy/eks/cluster.sh install, or one already running). Until then these pages need the booth window or demo.sh."
  fi
  echo "Platform at $DOMAIN (sign in as platform-admin; password: type \"password\" in Booth Ops)"
  for h in $hosts; do
    case "$h" in
      litellm-ui.*) echo "  https://$h/ui/        LiteLLM: models, keys, logs" ;;
      litellm.*)    echo "  https://$h/v1         LiteLLM API (OpenAI-compatible; a demo's key from new-demo)" ;;
      langfuse.*)   echo "  https://$h/           Langfuse: traces" ;;
      keycloak.*)   echo "  https://$h/realms/platform/account/   your platform-admin account (Keycloak's /admin/ is a separate admin login)" ;;
      grafana.*)    echo "  https://$h/           Grafana: dashboards" ;;
      agent.*)      echo "  https://$h/healthz    the booth's agent" ;;
      *)            echo "  https://$h/" ;;
    esac
  done
}

# The domain's certificate: renew it with certbot (Route 53 DNS check) when it is near its end, and give
# the gateway the current one. Run where certbot keeps it (the Booth Ops instance).
tls() {
  local d=$HOME/letsencrypt
  command -v certbot >/dev/null || { echo "certbot is not installed here; the certificate lives on the Booth Ops instance." >&2; exit 1; }
  say "Renew the certificate for $DOMAIN if it is due"
  certbot certonly -n --agree-tos --register-unsafely-without-email --dns-route53 --keep-until-expiring \
    --config-dir "$d/config" --work-dir "$d/work" --logs-dir "$d/logs" -d "$DOMAIN" -d "*.$DOMAIN"
  mkdir -p "$TLS_DIR"
  cp -L "$d/config/live/$DOMAIN/fullchain.pem" "$TLS_DIR/fullchain.pem"
  (umask 077; cp -L "$d/config/live/$DOMAIN/privkey.pem" "$TLS_DIR/privkey.pem")
  openssl x509 -in "$TLS_DIR/fullchain.pem" -noout -enddate
  if [ "$(k get nodes --no-headers 2>/dev/null | wc -l | tr -d ' ')" != 0 ]; then
    say "Give the gateway the certificate"
    login; tm_bootstrap
    tm_installer install gateway --only
  else
    echo "  The nodes are stopped; the next up or install gives the gateway this certificate."
  fi
}

# The agent: build for the x86 nodes, push to ECR, apply deploy/eks/agent.yaml (its image tag).
# Every install (so every `up`): deploy the agent when agent.yaml names another version than the one in the
# cluster. Before tidy, which restarts the agent and warms it up. The first deploy is `create` or `agent`.
agent_if_changed() {
  local want have
  want=$(sed -n 's/^ *image: ACCOUNT_ID\.dkr\.ecr\.[^/]*\///p' deploy/eks/agent.yaml)
  have=$(k get deployment/blackjack-agent -n blackjack-booth --ignore-not-found \
    -o jsonpath='{.spec.template.spec.containers[0].image}')
  have=${have##*/}
  if [ -z "$have" ] || [ "$have" = "$want" ]; then return 0; fi
  say "New agent version: $have -> $want"
  agent
}

agent() {
  login
  docker_up   # the image is built here; Docker Desktop may be closed (2026-11-28)
  local account reg image
  account=$(aws sts get-caller-identity --query Account --output text)
  reg="$account.dkr.ecr.$AWS_REGION.amazonaws.com"
  image=$(sed -n 's/^ *image: ACCOUNT_ID\.dkr\.ecr\.[^/]*\///p' deploy/eks/agent.yaml)
  aws ecr describe-repositories --repository-names "${image%%:*}" >/dev/null 2>&1 || {
    say "Create the image repository ${image%%:*}"
    aws ecr create-repository --repository-name "${image%%:*}" --image-scanning-configuration scanOnPush=true >/dev/null
  }
  say "Build and push $image"
  aws ecr get-login-password | docker login --username AWS --password-stdin "$reg"
  # One image per version: no provenance or SBOM attestation, which would push an index plus two untagged parts
  docker build --platform linux/amd64 --provenance=false --sbom=false -f deploy/agent.Dockerfile -t "$reg/$image" .
  docker push "$reg/$image"
  say "Deploy"
  sed -e "s/ACCOUNT_ID/$account/" -e "s/agent\.blackjack\.example\.com/agent.$DOMAIN/" deploy/eks/agent.yaml | k apply -f -
  k rollout status deployment/blackjack-agent -n blackjack-booth --timeout=10m
  k get pods -n blackjack-booth -o wide
  ecr_keep
}

# ECR keeps the newest KEEP_IMAGES (5) versions of the agent image. A lifecycle rule expires older tags, and
# this removes them now, with every untagged part no kept version uses (the images pushed before
# 2026-11-28 are an index with two untagged parts each: a rule for untagged images would break them).
ecr_keep() {
  local repo keep=${KEEP_IMAGES:-5} all kept=() old=() d part i
  repo=$(sed -n 's/^ *image: ACCOUNT_ID\.dkr\.ecr\.[^/]*\/\([^:]*\):.*/\1/p' deploy/eks/agent.yaml)
  say "Keep the newest $keep agent images in ECR ($repo)"
  aws ecr put-lifecycle-policy --repository-name "$repo" --lifecycle-policy-text "$(jq -cn --argjson n "$keep" \
    '{rules: [{rulePriority: 1, description: "keep the newest \($n) versions",
               selection: {tagStatus: "tagged", tagPatternList: ["*"], countType: "imageCountMoreThan", countNumber: $n},
               action: {type: "expire"}}]}')" >/dev/null
  all=$(aws ecr describe-images --repository-name "$repo" --query 'imageDetails[]' --output json)
  while read -r d; do
    kept+=("$d")
    # an index (older pushes): its parts stay with it
    while read -r part; do [ -n "$part" ] && kept+=("$part"); done < <(aws ecr batch-get-image --repository-name "$repo" \
      --image-ids imageDigest="$d" --accepted-media-types application/vnd.oci.image.index.v1+json \
      application/vnd.docker.distribution.manifest.list.v2+json application/vnd.oci.image.manifest.v1+json \
      application/vnd.docker.distribution.manifest.v2+json --query 'images[0].imageManifest' --output text \
      | jq -r '.manifests[]?.digest')
  done < <(jq -r --argjson n "$keep" '[.[] | select(.imageTags)] | sort_by(.imagePushedAt) | reverse | .[:$n][].imageDigest' <<<"$all")
  while read -r d; do
    printf '%s\n' "${kept[@]}" | grep -qx "$d" || old+=("imageDigest=$d")
  done < <(jq -r '.[].imageDigest' <<<"$all")
  echo "  kept: $(jq -r --argjson n "$keep" '[.[] | select(.imageTags)] | sort_by(.imagePushedAt) | reverse | .[:$n] | map(.imageTags[0]) | join(", ")' <<<"$all")"
  if [ ${#old[@]} -eq 0 ]; then echo "  nothing to remove"; return; fi
  for ((i = 0; i < ${#old[@]}; i += 100)); do
    aws ecr batch-delete-image --repository-name "$repo" --image-ids "${old[@]:i:100}" \
      --query 'length(imageIds)' --output text | sed 's/^/  removed: /;s/$/ entries/'
  done
}

down() {
  login
  say "Stop the nodes (they drain for about 15 minutes)"
  docker stop "$TM" >/dev/null 2>&1 || true
  for ng in xeon gateway; do
    eksctl scale nodegroup --cluster "$CLUSTER" --name "$ng" --nodes 0 --nodes-min 0
  done
  echo "Billing for the nodes stops once they are gone. The control plane, EFS, and the load balancer keep running."
}

status() {
  login
  say "Nodes"
  k get nodes -L workload-class,topology.kubernetes.io/zone
  say "Services the booth needs"
  for ns in blackjack-booth litellm llm-inference keycloak langfuse istio-system; do
    # pods that are neither running and ready nor finished
    bad=$(k get pods -n "$ns" --no-headers 2>/dev/null | awk '{split($2, r, "/"); if (!($3 == "Completed" || ($3 == "Running" && r[1] == r[2]))) print "    " $1 " " $2 " " $3}')
    total=$(k get pods -n "$ns" --no-headers 2>/dev/null | wc -l | tr -d ' ')
    if [ "$total" = 0 ]; then printf '  %-16s no pods\n' "$ns"
    elif [ -z "$bad" ]; then printf '  %-16s ok (%s pods)\n' "$ns" "$total"
    else printf '  %-16s NOT READY\n%s\n' "$ns" "$bad"; fi
  done
}

# The platform-admin password (LiteLLM and Langfuse sign-in) comes from the agent's token, so the
# booth PC, which has the token, works out the same password with nothing to type or copy.
# scripts/open_screens.sh uses the same formula. A new token gives a new password.
admin_password() {
  login
  local user pass new token
  token=$(sed -n 's/^AGENT_TOKEN=//p' "$HOME/.blackjack-agent-token" | tr -d '[:space:]')
  [ -n "$token" ] || { echo "No agent token in ~/.blackjack-agent-token." >&2; exit 1; }
  new=$(printf 'platform-admin:%s' "$token" | openssl dgst -sha256 -binary | openssl base64 | tr -dc 'A-Za-z0-9' | cut -c1-24)
  user=$(k get secret -n keycloak keycloak-admin-secret -o jsonpath='{.data.username}' | base64 -d)
  pass=$(k get secret -n keycloak keycloak-admin-secret -o jsonpath='{.data.password}' | base64 -d)
  printf '%s\n%s\n%s\n' "$user" "$pass" "$new" | k exec -i -n keycloak keycloak-0 -- sh -c '
    read -r U; read -r P; read -r N; kc=/opt/keycloak/bin/kcadm.sh
    $kc config credentials --config /tmp/kcadm.config --server http://localhost:8080 --realm master --user "$U" --password "$P" >/dev/null &&
    $kc set-password --config /tmp/kcadm.config -r platform --username platform-admin --new-password "$N"; rc=$?
    rm -f /tmp/kcadm.config; exit $rc'
  mkdir -p "$HOME/.blackjack-demo"
  (umask 077; echo "$new" > "$HOME/.blackjack-demo/platform-admin-password")
  echo "platform-admin password: $new"
  echo "The booth PC works it out from its agent token: ./booth.sh login there shows it."
}

# ---- create: a new cluster, from nothing to a deployed agent ----------------------------------
# Each part checks what is already there, so "create" is safe to rerun after a failure.

vpc_id() { aws eks describe-cluster --name "$CLUSTER" --query cluster.resourcesVpcConfig.vpcId --output text; }

# The gateway gets an internet-facing load balancer, which the booth PC reaches.
lb_controller() {
  need_ctx
  helm --kube-context "$CTX" status aws-load-balancer-controller -n kube-system >/dev/null 2>&1 && return
  say "Install the AWS Load Balancer Controller"
  k get serviceaccount aws-load-balancer-controller -n kube-system >/dev/null 2>&1 \
    || eksctl create podidentityassociation --cluster "$CLUSTER" --region "$AWS_REGION" --namespace kube-system \
         --service-account-name aws-load-balancer-controller --create-service-account \
         --well-known-policies awsLoadBalancerController
  helm repo add eks https://aws.github.io/eks-charts >/dev/null 2>&1 || true
  helm repo update eks >/dev/null
  helm install aws-load-balancer-controller eks/aws-load-balancer-controller -n kube-system --kube-context "$CTX" \
    --set clusterName="$CLUSTER" --set region="$AWS_REGION" --set vpcId="$(vpc_id)" \
    --set serviceAccount.create=false --set serviceAccount.name=aws-load-balancer-controller \
    --set defaultLoadBalancerScheme=internet-facing
}

# EFS, the shared model cache: a security group for NFS, the file system, a mount target in each
# node subnet. Then the storage classes and the DNS rule for the platform hostnames (platform.yaml).
# platform.yaml with the file system and the domain filled in.
platform_yaml() {
  local re  # the domain as the CoreDNS regex writes it (dots escaped), escaped once more for sed
  re=$(printf '%s' "$DOMAIN" | sed 's/\./\\\\./g')
  sed -e "s/EFS_FILE_SYSTEM_ID/$1/" -e "s/blackjack\\\\\\.example\\\\\\.com/$re/" deploy/eks/platform.yaml
}

efs() {
  say "EFS storage for the model cache"
  local vpc cidr sg fs have s
  vpc=$(vpc_id)
  sg=$(aws ec2 describe-security-groups --filters Name=vpc-id,Values="$vpc" Name=group-name,Values="$CLUSTER-efs" \
    --query 'SecurityGroups[0].GroupId' --output text)
  if [ -z "$sg" ] || [ "$sg" = None ]; then
    cidr=$(aws ec2 describe-vpcs --vpc-ids "$vpc" --query 'Vpcs[0].CidrBlock' --output text)
    sg=$(aws ec2 create-security-group --group-name "$CLUSTER-efs" --description "NFS from the $CLUSTER cluster" \
      --vpc-id "$vpc" --query GroupId --output text)
    aws ec2 authorize-security-group-ingress --group-id "$sg" --protocol tcp --port 2049 --cidr "$cidr" >/dev/null
  fi
  fs=$(aws efs describe-file-systems --query "FileSystems[?Name=='$CLUSTER'] | [0].FileSystemId" --output text)
  if [ -z "$fs" ] || [ "$fs" = None ]; then
    fs=$(aws efs create-file-system --encrypted --throughput-mode elastic --tags Key=Name,Value="$CLUSTER" \
      --query FileSystemId --output text)
  fi
  for _ in $(seq 1 30); do
    [ "$(aws efs describe-file-systems --file-system-id "$fs" --query 'FileSystems[0].LifeCycleState' --output text)" = available ] && break
    sleep 5
  done
  have=" $(aws efs describe-mount-targets --file-system-id "$fs" --query 'MountTargets[].SubnetId' --output text | tr '\t' ' ') "
  for s in $(aws ec2 describe-instances --filters Name=tag:eks:cluster-name,Values="$CLUSTER" Name=instance-state-name,Values=running \
      --query 'Reservations[].Instances[].SubnetId' --output text | tr '\t' '\n' | sort -u); do
    case "$have" in *" $s "*) continue ;; esac
    aws efs create-mount-target --file-system-id "$fs" --subnet-id "$s" --security-groups "$sg" >/dev/null
    echo "  mount target in $s"
  done
  echo "  file system: $fs"
  say "Storage classes and the platform's DNS rule"
  platform_yaml "$fs" | k apply -f -
  k rollout restart deployment/coredns -n kube-system
}

# python -c "$NEW_GATEWAY_KEY" [ALIAS [MODEL...]]: a LiteLLM key; an alias with no models means every model.
NEW_GATEWAY_KEY='
import os, sys, json, urllib.request
alias = sys.argv[1] if len(sys.argv) > 1 else "blackjack-booth-agent"
models = sys.argv[2:] if len(sys.argv) > 1 else ["hybrid-router"]
req = urllib.request.Request("http://localhost:4000/key/generate", data=json.dumps(
    dict({"key_alias": alias}, **({"models": models} if models else {}))).encode(),
    headers={"Authorization": "Bearer " + os.environ["PROXY_MASTER_KEY"], "Content-Type": "application/json"})
print(json.load(urllib.request.urlopen(req))["key"])
'

# The agent's namespace in the mesh, its token (~/.blackjack-agent-token, kept if it exists), and its
# secret: a gateway key limited to hybrid-router, the toolkit's Redis URL, and the token.
agent_secret() {
  k get secret blackjack-agent -n blackjack-booth >/dev/null 2>&1 && return
  say "The agent's namespace, token, and gateway key"
  local token key redis
  k create namespace blackjack-booth --dry-run=client -o yaml | k apply -f -
  k label namespace blackjack-booth istio.io/dataplane-mode=ambient --overwrite
  token=$(sed -n 's/^AGENT_TOKEN=//p' "$HOME/.blackjack-agent-token" 2>/dev/null | tr -d '[:space:]')
  if [ -z "$token" ]; then
    token=$(openssl rand -hex 16)
    (umask 077; echo "AGENT_TOKEN=$token" > "$HOME/.blackjack-agent-token")
  fi
  key=$(k exec -n litellm deploy/litellm -c litellm -- python -c "$NEW_GATEWAY_KEY")
  redis=$(k get secret redis-stack-server-credentials -n redis -o jsonpath='{.data.REDIS_URL}' | base64 -d)
  k create secret generic blackjack-agent -n blackjack-booth \
    --from-literal=OPENAI_API_KEY="$key" --from-literal=REDIS_URL="$redis" --from-literal=AGENT_TOKEN="$token"
}

# A new demo, next to the booth and isolated from it: its own namespace in the mesh, LiteLLM admitting
# that namespace (kept in env/local, so every later install keeps it), and Secret <name>-litellm with
# its own gateway key, the LiteLLM URL, and the toolkit's Redis URL. Safe to rerun: what exists is kept.
new_demo() {
  local name=${1:-} key redis
  shift || true
  [[ "$name" =~ ^[a-z0-9]([a-z0-9-]{0,40}[a-z0-9])?$ ]] \
    || { echo "Usage: deploy/eks/cluster.sh new-demo <name> [model...]  (name: lowercase letters, digits, -)" >&2; exit 1; }
  case "$name" in blackjack-booth|litellm|redis|pgvector|langfuse|keycloak|llm-inference|istio-system|kube-system|envoy-gateway-system|default)
    echo "$name is already used by the platform or the booth; pick another name." >&2; exit 1 ;;
  esac
  login
  say "Namespace $name, in the mesh"
  k create namespace "$name" --dry-run=client -o yaml | k apply -f - >/dev/null
  k label namespace "$name" istio.io/dataplane-mode=ambient app.kubernetes.io/part-of=demo --overwrite >/dev/null
  say "Let $name call LiteLLM"
  tm_bootstrap
  if booth_settings --allow-namespace "$name" | grep -q "agent-toolkit.yaml: updated" \
     || ! k get authorizationpolicy litellm-ingress -n litellm -o jsonpath='{.spec.rules[*].from[*].source.namespaces}' | grep -qw "$name"; then
    tm_installer install litellm --only
    keycloak_level   # a partial install can leave Keycloak's namespace at the wrong level (see install)
  fi
  say "Its gateway key and Redis, in Secret $name-litellm"
  if k get secret "$name-litellm" -n "$name" >/dev/null 2>&1; then
    echo "  already there; kept"
  else
    key=$(k exec -n litellm deploy/litellm -c litellm -- python -c "$NEW_GATEWAY_KEY" "$name" "$@")
    redis=$(k get secret redis-stack-server-credentials -n redis -o jsonpath='{.data.REDIS_URL}' | base64 -d)
    k create secret generic "$name-litellm" -n "$name" --from-literal=OPENAI_API_KEY="$key" \
      --from-literal=OPENAI_BASE_URL=http://litellm.litellm.svc.cluster.local:4000/v1 --from-literal=REDIS_URL="$redis" >/dev/null
    echo "  created (models: ${*:-all})"
  fi
  cat <<EOF

  Deploy the demo into namespace $name, with this in its container spec:
      envFrom: [{secretRef: {name: $name-litellm}}]   # OPENAI_API_KEY, OPENAI_BASE_URL, REDIS_URL
  From the Mac, with deploy/eks/demo.sh toolkit running, the same key works on http://localhost:4000/v1:
      kubectl get secret $name-litellm -n $name -o jsonpath='{.data.OPENAI_API_KEY}' | base64 -d
  Its calls show in LiteLLM (Logs, key $name) and in Langfuse. To remove it: kubectl delete namespace $name
EOF
}

create() {
  login
  hf_token
  local name
  name=$(sed -n 's/^  name: //p' deploy/eks/cluster.yaml | head -1)
  [ "$name" = "$CLUSTER" ] || { echo "deploy/eks/cluster.yaml names the cluster $name, but CLUSTER is $CLUSTER. Make them match." >&2; exit 1; }
  if ! eksctl get cluster --name "$CLUSTER" --region "$AWS_REGION" >/dev/null 2>&1; then
    say "Create the cluster (15 to 20 minutes)"
    eksctl create cluster -f deploy/eks/cluster.yaml
  fi
  kube_context >/dev/null || aws eks update-kubeconfig --name "$CLUSTER" --region "$AWS_REGION"
  if [ "$(k get nodes --no-headers 2>/dev/null | wc -l | tr -d ' ')" = 0 ]; then
    echo "The cluster has no nodes: it is stopped. Run deploy/eks/cluster.sh up instead." >&2; exit 1
  fi
  wait_for_nodes
  lb_controller
  efs
  gateway_node
  install
  agent_secret
  agent
  tidy
  admin_password
  connect
}

# What the booth PC needs: the load balancer, the agent's token, and the cluster's root CA. The CA is
# in the repository (deploy/eks/gateway-ca.pem), so a new cluster's CA is copied there to commit.
connect() {
  local lb token ca_new
  lb=$(k get svc -n envoy-gateway-system -l gateway.envoyproxy.io/owning-gateway-name=eg-gateway \
    -o jsonpath='{.items[0].status.loadBalancer.ingress[0].hostname}')
  [ -n "$lb" ] || { echo "The gateway has no load balancer yet. Check: deploy/eks/cluster.sh status" >&2; exit 1; }
  token=$(sed -n 's/^AGENT_TOKEN=//p' "$HOME/.blackjack-agent-token" 2>/dev/null | tr -d '[:space:]')
  [ -n "$token" ] || { echo "No agent token in ~/.blackjack-agent-token. Run deploy/eks/cluster.sh create." >&2; exit 1; }
  ca_new=$(mktemp)
  if [ -f "$TLS_DIR/fullchain.pem" ]; then
    # A public certificate: the booth trusts its chain's root, fetched from the address the last
    # certificate in the chain names for its issuer.
    local url
    awk '/BEGIN CERT/{n++} n{print > "'"$ca_new"'.part" n}' "$TLS_DIR/fullchain.pem"
    url=$(openssl x509 -in "$(ls "$ca_new".part* | tail -1)" -noout -ext authorityInfoAccess 2>/dev/null \
          | sed -n 's/.*CA Issuers - URI:\(http[^ ]*\).*/\1/p' | head -1)
    rm -f "$ca_new".part*
    [ -n "$url" ] && curl -sfL "$url" | openssl x509 -inform DER -out "$ca_new" 2>/dev/null
    grep -q 'BEGIN CERTIFICATE' "$ca_new" || { echo "Could not fetch the root of $TLS_DIR/fullchain.pem (from ${url:-no issuer address})." >&2; exit 1; }
  else
    docker_up
    docker start "$TM" >/dev/null
    TM_DIR=${TM_DIR:-$(tm_checkout)}
    docker exec -w "$TM_DIR" "$TM" sh -c 'cat env/local/logs/toolkit-manager-ca.crt 2>/dev/null || cat env/local/logs/ai-solutions-ca.crt' > "$ca_new"
  fi
  # The CA goes in the line itself (gzip + base64, one word), so nothing is copied or committed.
  local ca repo dir
  ca=$(gzip -9c "$ca_new" | base64 | tr -d '\n')
  cp "$ca_new" deploy/eks/gateway-ca.pem; rm -f "$ca_new"   # the Mac's copy, for demo.sh
  repo=$(git remote get-url origin 2>/dev/null | sed 's#^git@github.com:#https://github.com/#')
  dir=$(basename "${repo%.git}")
  say "On the booth PC (Ubuntu with Docker and git), paste this one line"
  echo
  echo "[ -d $dir ] || git clone $repo; cd $dir && git pull && scripts/connect_agent.sh $lb $token $ca $DOMAIN"
  echo
  echo "It gets the code, starts the booth (the first build takes a few minutes), and connects it to the agent."
}

case "${1:-}" in
  create) create ;;
  connect) connect ;;
  up) up ;;
  admin-password) admin_password ;;
  tidy) tidy ;;
  install) install ;;
  agent) agent ;;
  ecr-keep) ecr_keep ;;
  new-demo) shift; new_demo "$@" ;;
  links) links ;;
  tls) tls ;;
  undeploy) login; tm ./model-manager undeploy "${2:?model name}" ;;
  down) down ;;
  status) status ;;
  *) sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
