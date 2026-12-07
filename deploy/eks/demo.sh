#!/usr/bin/env bash
# Run the demo from this Mac against the agent on EKS.
#
#   deploy/eks/demo.sh start      sign in to AWS if needed, open the tunnels, start the booth, open the browser
#   deploy/eks/demo.sh toolkit    only the toolkit, no booth: tunnels, LiteLLM and Langfuse in the browser,
#                                 and LiteLLM's API on http://localhost:4000/v1 for code on this Mac
#   deploy/eks/demo.sh stop       close the tunnels (the booth keeps running; ./booth.sh stop stops it)
#   deploy/eks/demo.sh status     tunnels, booth, and agent
#   deploy/eks/demo.sh calls      the agent's recent calls in LiteLLM
#   deploy/eks/demo.sh trust-ca   trust the cluster's certificate in the macOS keychain (once)
#
# The tunnels go through kubectl, so they work on the Intel network, where the cluster's load
# balancer is blocked. Each one restarts on its own if it drops. The browser window sends
# *.blackjack.example.com to the gateway tunnel, so no /etc/hosts entries or sudo are needed.
set -euo pipefail
cd "$(dirname "$0")/../.."
export AWS_PROFILE=${AWS_PROFILE:-AWSAdministratorAccess-902415107800}
export AWS_REGION=${CLUSTER_REGION:-us-east-1}   # the cluster's region, whatever the shell sets
CLUSTER=${CLUSTER:-blackjack-booth}
# The kubectl context eksctl (or `aws eks update-kubeconfig`) made for this cluster; KUBE_CONTEXT overrides.
CTX=${KUBE_CONTEXT:-$(kubectl config get-contexts -o name 2>/dev/null \
  | grep -E "@${CLUSTER}\.${AWS_REGION}\.eksctl\.io\$|^arn:aws:eks:${AWS_REGION}:[0-9]+:cluster/${CLUSTER}\$" | head -1 || true)}
[ -n "$CTX" ] || { echo "No kubectl context for cluster $CLUSTER in $AWS_REGION. Run: aws eks update-kubeconfig --name $CLUSTER --region $AWS_REGION, or set KUBE_CONTEXT." >&2; exit 1; }
DOMAIN=${DOMAIN:-blackjack.example.com}
# The gateway's root CA, from Toolkit Manager's logs: toolkit-manager-ca.crt, or ai-solutions-ca.crt
# from an install before the rename. CA_FILE overrides.
CA=${CA_FILE:-}
if [ -z "$CA" ]; then
  for CA in "$HOME"/toolkit-manager/{toolkit-manager,enterprise-ai-solutions}/env/local/logs/{toolkit-manager-ca,ai-solutions-ca}.crt; do
    [ -f "$CA" ] && break
  done
fi
STATE=$HOME/.blackjack-demo
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
mkdir -p "$STATE"

k() { kubectl --context "$CTX" "$@"; }
say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
up() { curl -s --noproxy '*' -o /dev/null -m 3 "$1"; }  # does a local address answer?

login() {
  aws sts get-caller-identity >/dev/null 2>&1 && return
  say "Sign in to AWS (a browser window opens)"
  aws sso login
}

# tunnel NAME NAMESPACE SERVICE LOCAL:REMOTE: keep one kubectl port-forward running in the background.
tunnel() {
  local name=$1 ns=$2 svc=$3 ports=$4
  nohup bash -c "while :; do
      kubectl --context '$CTX' port-forward -n '$ns' 'svc/$svc' '$ports' >>'$STATE/$name.log' 2>&1
      sleep 5
    done" >/dev/null 2>&1 &
  echo $! >"$STATE/$name.pid"
}

close_tunnels() {
  for f in "$STATE"/*.pid; do
    [ -e "$f" ] || continue
    pid=$(cat "$f")
    pkill -P "$pid" 2>/dev/null || true  # the kubectl inside the loop
    kill "$pid" 2>/dev/null || true
    rm -f "$f"
  done
}

nodes_running() {
  login
  if [ "$(k get nodes --no-headers 2>/dev/null | awk '$2 == "Ready"' | wc -l | tr -d ' ')" -lt 3 ]; then
    echo "The cluster's nodes are not running. Start them first: deploy/eks/cluster.sh up (or up in Booth Ops)" >&2
    exit 1
  fi
}

toolkit_tunnels() {
  GW=$(k get svc -n envoy-gateway-system -l gateway.envoyproxy.io/owning-gateway-name=eg-gateway \
         -o jsonpath='{.items[0].metadata.name}')
  tunnel gateway envoy-gateway-system "$GW" 8443:443     # LiteLLM, Keycloak, and Langfuse web pages
  tunnel litellm litellm litellm 4000:4000               # LiteLLM's API: "demo.sh calls", and code on this Mac
  for _ in $(seq 1 20); do up http://localhost:4000/health/liveliness && break; sleep 1; done
  up http://localhost:4000/health/liveliness && echo "  LiteLLM: ok" || echo "  LiteLLM: not answering yet; see $STATE/litellm.log"
}

# The toolkit alone, for building and trying demos from this Mac. The booth and the NUC are not needed.
toolkit() {
  nodes_running
  say "Tunnels to the cluster"
  close_tunnels
  toolkit_tunnels
  say "Browser"
  "$CHROME" --user-data-dir="$STATE/chrome" --no-first-run --no-proxy-server \
    --host-resolver-rules="MAP *.$DOMAIN 127.0.0.1:8443" \
    "https://litellm-ui.$DOMAIN/ui/" "https://langfuse.$DOMAIN/" >/dev/null 2>&1 &
  cat <<EOF
  A Chrome window opens with LiteLLM (models, keys, logs) and Langfuse (traces).
  Sign in as platform-admin, password in ~/.blackjack-demo/platform-admin-password.

  Code on this Mac: OpenAI-compatible API at http://localhost:4000/v1, with a demo's own key
  (deploy/eks/cluster.sh new-demo <name> makes one). The tunnels stay up until demo.sh stop.
EOF
}

start() {
  nodes_running
  say "Tunnels to the cluster"
  close_tunnels
  tunnel agent blackjack-booth blackjack-agent 18081:80   # the booth reaches the agent here (AGENT_URL in .env)
  toolkit_tunnels
  for _ in $(seq 1 20); do up http://localhost:18081/healthz && break; sleep 1; done
  up http://localhost:18081/healthz && echo "  agent: ok" || echo "  agent: not answering yet; see $STATE/agent.log"

  say "Booth"
  grep -q '^AGENT_URL=http://host.docker.internal:18081' .env 2>/dev/null \
    || echo "  .env should have AGENT_URL=http://host.docker.internal:18081 and AGENT_TOKEN=<token>; without them Ace plays local math"
  ./booth.sh start >/dev/null
  for _ in $(seq 1 60); do up http://localhost:8000/api/state && break; sleep 2; done
  curl -s --noproxy '*' -X POST -m 30 http://localhost:8000/api/agent/check | python3 -c \
    'import json,sys; h=json.load(sys.stdin); print("  booth to agent:", "ok, %d ms" % h["latency_ms"] if h["ok"] else h["error"])'

  say "Browser"
  open_browser
  cat <<EOF
  A Chrome window opens with three tabs:
    http://localhost:8000/play            the game
    https://litellm-ui.$DOMAIN/ui/   LiteLLM (Logs: key blackjack-booth-agent)
    https://langfuse.$DOMAIN/        Langfuse (traces)
  Sign in to LiteLLM and Langfuse as platform-admin.
EOF
}

open_browser() {
  # A separate profile: no Intel proxy, and the platform's names go to the gateway tunnel.
  "$CHROME" --user-data-dir="$STATE/chrome" --no-first-run --no-proxy-server \
    --host-resolver-rules="MAP *.$DOMAIN 127.0.0.1:8443" \
    http://localhost:8000/play "https://litellm-ui.$DOMAIN/ui/" "https://langfuse.$DOMAIN/" >/dev/null 2>&1 &
}

status() {
  say "Tunnels"
  for name in agent gateway litellm; do
    pid=$(cat "$STATE/$name.pid" 2>/dev/null || true)
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then echo "  $name: running"
    elif [ "$name" = agent ]; then echo "  agent: not open (only demo.sh start opens it)"
    else echo "  $name: stopped"; fi
  done
  say "Booth"
  if up http://localhost:8000/api/state; then
    curl -s --noproxy '*' -X POST -m 30 http://localhost:8000/api/agent/check | python3 -c \
      'import json,sys; h=json.load(sys.stdin); print("  booth: running; agent:", "ok, %d ms" % h["latency_ms"] if h["ok"] else h["error"])'
  else
    echo "  booth: not running (./booth.sh start)"
  fi
}

calls() {
  login
  up http://localhost:4000/health/liveliness || { echo "No tunnel to LiteLLM. Run: deploy/eks/demo.sh toolkit (or start)" >&2; exit 1; }
  LITELLM_KEY=$(k get secret -n litellm litellm-master-key -o jsonpath='{.data}' \
    | python3 -c 'import json,sys,base64; print(base64.b64decode(next(iter(json.load(sys.stdin).values()))).decode())') \
    python3 deploy/eks/litellm_calls.py
}

trust_ca() {
  [ -f "$CA" ] || { echo "No certificate at $CA (set CA_FILE)" >&2; exit 1; }
  echo "Adding the cluster's certificate authority to your login keychain. macOS asks for your password."
  security add-trusted-cert -r trustRoot -k "$HOME/Library/Keychains/login.keychain-db" "$CA"
  echo "Done. Restart the demo browser window to use it."
}

case "${1:-}" in
  start) start ;;
  toolkit) toolkit ;;
  stop) close_tunnels; echo "Tunnels closed. The booth is still running; ./booth.sh stop stops it." ;;
  status) status ;;
  calls) calls ;;
  trust-ca) trust_ca ;;
  browser) open_browser ;;
  *) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
