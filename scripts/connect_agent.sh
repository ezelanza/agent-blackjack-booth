#!/bin/sh
# Connect the booth on this computer to the agent on the EKS cluster, then test it.
#
#   scripts/connect_agent.sh [load-balancer] [token] [ca] [domain]
#
# deploy/eks/cluster.sh connect, on the Mac, prints this command with both filled in.
# Run it from the repository on the booth PC, on a network that allows outbound
# HTTPS (not the Intel network). Without a token it asks for it once. It checks it,
# writes .env and booth-data/config.yaml, restarts the booth, and tests the link.
# Run it again any time; it keeps a token that still works.
#
# load-balancer  the gateway's load balancer, a DNS name or an IP. Default: the
#                example cluster's. AGENT_LB also sets it.
# token          the agent's token, from ~/.blackjack-agent-token on the Mac.
# ca             the cluster's root CA, gzip + base64, as cluster.sh connect prints it.
#                Default: deploy/eks/gateway-ca.pem in the repository.
# domain         the platform's domain, the agent is agent.<domain>. Default: lab.eze-lanza-ai.com.
#
# SAVE_ONLY=1 stops after saving the settings, without starting the booth (booth.sh uses it).
set -e
cd "$(dirname "$0")/.."

DOMAIN=${4:-lab.eze-lanza-ai.com}
HOST=agent.$DOMAIN
LB=${1:-${AGENT_LB:-k8s-envoygat-envoyenv-a704bcf08d-5161e836280d3cd6.elb.us-east-1.amazonaws.com}}
CA=deploy/eks/gateway-ca.pem
if [ -n "${3:-}" ]; then
  CA=$(mktemp)
  printf '%s' "$3" | base64 -d 2>/dev/null | gunzip > "$CA" 2>/dev/null && grep -q 'BEGIN CERTIFICATE' "$CA" \
    || { printf '\n\033[31mStopped: the CA in the line is not a certificate. Copy the whole line cluster.sh connect prints.\033[0m\n'; exit 1; }
fi
say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
fail() { printf '\n\033[31mStopped: %s\033[0m\n' "$*"; exit 1; }

say "1/6 Find the load balancer"
case "$LB" in
  *[!0-9.]*) IP=$(getent ahostsv4 "$LB" 2>/dev/null | awk 'NR == 1 {print $1}') ;;
  *)         IP=$LB ;;
esac
[ -n "$IP" ] || fail "cannot resolve $LB. Check the internet connection, or pass the load balancer's IP."
echo "$HOST -> $IP"

# Every request goes to $IP with the agent's name, and trusts the cluster's root CA.
agent_curl() { curl -s --max-time 15 --cacert "$CA" --resolve "$HOST:443:$IP" "$@"; }

say "2/6 Reach the agent"
answer=$(agent_curl "https://$HOST/healthz") || fail "no answer from $IP on port 443. This network blocks the load balancer, or the cluster is down (deploy/eks/cluster.sh status on the Mac)."
case "$answer" in
  *'"ok"'*) echo "The agent is up: $answer" ;;
  *Jwt*)    fail "the gateway asks for a Keycloak login on the agent's route. Apply the agent's SecurityPolicy in deploy/eks/agent.yaml (deploy/eks/cluster.sh agent on the Mac)." ;;
  *)        fail "unexpected answer from the agent: $answer" ;;
esac

# 422: the token works (the empty state is not the agent's turn). 401: it does not.
token_works() {
  code=$(agent_curl -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' \
    -H "Authorization: Bearer $1" -d '{"state":{}}' "https://$HOST/sessions/connect-check/play")
  [ "$code" = 422 ]
}

say "3/6 The agent's token"
TOKEN=$(printf '%s' "${2:-}" | tr -d '[:space:]' | sed 's/^AGENT_TOKEN=//')
if [ -n "$TOKEN" ] && token_works "$TOKEN"; then
  echo "The token given works."
elif [ -n "$TOKEN" ]; then
  fail "the agent refused the token given (${#TOKEN} characters). Run deploy/eks/cluster.sh connect on the Mac for the current one."
elif TOKEN=$(sed -n 's/^AGENT_TOKEN=//p' .env 2>/dev/null | tail -n 1) && [ -n "$TOKEN" ] && token_works "$TOKEN"; then
  echo "The token in .env works."
else
  echo "On the Mac, show it with: cat ~/.blackjack-agent-token (the 32 characters after AGENT_TOKEN=)"
  while :; do
    printf 'Type the token: '
    read -r TOKEN
    TOKEN=$(printf '%s' "$TOKEN" | tr -d '[:space:]' | sed 's/^AGENT_TOKEN=//')
    token_works "$TOKEN" && break
    echo "The agent refused it (${#TOKEN} characters typed). Try again, or Ctrl+C to stop."
  done
  echo "The token works."
fi

say "4/6 Write .env"
touch .env
grep -v -e '^AGENT_URL=' -e '^AGENT_TOKEN=' -e '^AGENT_HOST=' -e '^AGENT_HOST_IP=' .env > .env.new || true
cat >> .env.new <<EOF
AGENT_URL=https://$HOST
AGENT_TOKEN=$TOKEN
AGENT_HOST=$HOST
AGENT_HOST_IP=$IP
EOF
mv .env.new .env
chmod 600 .env
echo "AGENT_URL=https://$HOST, AGENT_HOST_IP=$IP, and the token"

say "5/6 Trust the cluster's certificate"
# On Linux the container creates booth-data as root, so writing there may need sudo.
mkdir -p booth-data 2>/dev/null || sudo mkdir -p booth-data
SUDO=
if ! [ -w booth-data ] || { [ -e booth-data/config.yaml ] && ! [ -w booth-data/config.yaml ]; }; then
  echo "booth-data belongs to root (the container created it), so this step uses sudo."
  SUDO=sudo
fi
$SUDO cp "$CA" booth-data/gateway.pem
[ -f booth-data/config.yaml ] || $SUDO cp container/config.example.yaml booth-data/config.yaml
sed -e 's/^\(  ca_bundle:\) *[^#]*/\1 gateway.pem            /' booth-data/config.yaml | $SUDO tee booth-data/config.yaml.new >/dev/null
$SUDO mv booth-data/config.yaml.new booth-data/config.yaml
grep -n '^  ca_bundle:' booth-data/config.yaml

[ -z "${SAVE_ONLY:-}" ] || exit 0

say "6/6 Start the booth and test the link"
if docker compose -f container/docker-compose.yml --project-directory . ps -q booth 2>/dev/null | grep -q .; then
  ./booth.sh restart
else
  ./booth.sh start   # the first start builds the container: a few minutes
fi
printf 'Waiting for the booth'
for _ in $(seq 1 60); do
  curl -s -o /dev/null http://localhost:8000/api/state && break
  printf .; sleep 2
done
echo
check=$(curl -s -X POST http://localhost:8000/api/agent/check) || fail "the booth did not start. Read ./booth.sh logs."
case "$check" in
  *'"ok":true'*'"host":null'*) fail "the booth is playing the math itself, so it did not read AGENT_URL. Check .env, then ./booth.sh restart." ;;
  *'"ok":true'*) printf '\n\033[32mConnected.\033[0m %s\n' "$check"
                 echo "Open http://localhost:8000/play. After Ace's next turn, Agent platform shows a green dot."
                 echo "The first model call after a cluster restart can take about 80 seconds." ;;
  *) fail "the booth cannot reach the agent: $check" ;;
esac
