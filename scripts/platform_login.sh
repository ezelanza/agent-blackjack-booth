#!/bin/sh
# Print the platform-admin login for LiteLLM and Langfuse, and check it with Keycloak.
# ./booth.sh start and restart run it; ./booth.sh login shows it any time.
#
# The password comes from the agent's token in .env: the Mac's deploy/eks/cluster.sh up sets the
# same password in Keycloak. Nothing to type or remember; a new token gives a new password.
cd "$(dirname "$0")/.."

# The domain and CA that scripts/connect_agent.sh saved (AGENT_HOST in .env, booth-data/gateway.pem).
HOST=$(sed -n 's/^AGENT_HOST=//p' .env 2>/dev/null | tail -n 1)
DOMAIN=${HOST#agent.}
DOMAIN=${DOMAIN:-blackjack.example.com}
CA=deploy/eks/gateway-ca.pem
[ -f booth-data/gateway.pem ] && CA=booth-data/gateway.pem
TOKEN=$(sed -n 's/^AGENT_TOKEN=//p' .env 2>/dev/null | tail -n 1 | tr -d '[:space:]')
IP=$(sed -n 's/^AGENT_HOST_IP=//p' .env 2>/dev/null | tail -n 1)
if [ -z "$TOKEN" ] || [ -z "$IP" ]; then
  echo "LiteLLM and Langfuse login: connect the agent first (scripts/connect_agent.sh)."
  exit 0
fi

PASS=$(printf 'platform-admin:%s' "$TOKEN" | openssl dgst -sha256 -binary | openssl base64 | tr -dc 'A-Za-z0-9' | cut -c1-24)
echo "LiteLLM and Langfuse login:  user platform-admin   password $PASS"

code=$(printf '%s' "$PASS" | curl -s -o /dev/null -w '%{http_code}' --max-time 10 --cacert "$CA" \
      --resolve "keycloak.$DOMAIN:443:$IP" \
      -d client_id=admin-cli -d grant_type=password -d username=platform-admin \
      --data-urlencode password@- \
      "https://keycloak.$DOMAIN/realms/platform/protocol/openid-connect/token" 2>/dev/null)
case "$code" in
  200) ;;
  400|401) echo "  Keycloak refuses it. On the Mac: deploy/eks/cluster.sh admin-password" ;;
  *) echo "  (could not reach Keycloak to check it)" ;;
esac

if grep -q '^PLATFORM_ADMIN_PASSWORD=' .env 2>/dev/null; then  # from older versions; no longer used
  grep -v '^PLATFORM_ADMIN_PASSWORD=' .env > .env.tmp && mv .env.tmp .env && chmod 600 .env
fi
