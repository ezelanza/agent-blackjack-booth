#!/bin/sh
# Open the booth's screens in one browser window on this Linux computer:
# the game (/play), LiteLLM, and Langfuse. ./booth.sh start and restart run it.
#
#   scripts/open_screens.sh
#
# LiteLLM and Langfuse are on the agent's cluster, at *.blackjack.example.com. The window
# sends those names to the cluster's load balancer (AGENT_HOST_IP in .env, written by
# scripts/connect_agent.sh) and trusts the cluster's certificate. Without AGENT_HOST_IP,
# only the game opens. The window has its own profile, so the platform logins are kept.
# If the window is already open, this does nothing: the game reconnects on its own.
cd "$(dirname "$0")/.."

DOMAIN=blackjack.example.com
CA=deploy/eks/gateway-ca.pem
GAME=http://localhost:8000/play

# Wait for the booth, so the game does not open on an error page.
for _ in $(seq 1 60); do
  curl -s -o /dev/null --max-time 2 "$GAME" && break
  sleep 2
done

BROWSER=$(command -v google-chrome || command -v google-chrome-stable || command -v chromium \
          || command -v chromium-browser || true)
if [ -z "$BROWSER" ]; then  # Ubuntu comes with Firefox only; it cannot send the platform's names to the cluster
  echo "Screens: the game only, in Firefox. For LiteLLM and Langfuse too, install Chrome or Chromium (sudo snap install chromium)."
  command -v firefox >/dev/null 2>&1 && nohup firefox --new-window "$GAME" >/dev/null 2>&1 &
  exit 0
fi
case "$(readlink -f "$BROWSER")" in
  /snap/*) PROFILE=$HOME/snap/chromium/common/booth-screens  # a snap cannot use hidden folders
           NSSDB=$HOME/snap/chromium/current/.pki/nssdb ;;
  *)       PROFILE=$HOME/.booth-screens
           NSSDB=$HOME/.pki/nssdb ;;
esac
if pgrep -f "user-data-dir=$PROFILE" >/dev/null 2>&1; then
  exit 0
fi

IP=$(sed -n 's/^AGENT_HOST_IP=//p' .env 2>/dev/null | tail -n 1)
if [ -z "$IP" ]; then
  echo "Screens: the game only. For LiteLLM and Langfuse, connect the agent first: scripts/connect_agent.sh"
  OPENED="the game"
  set -- "$GAME"
else
  # Trust the cluster's certificate in the browser, once.
  if ! command -v certutil >/dev/null 2>&1 && [ -t 0 ]; then
    echo "Screens: installing certutil, to trust the cluster's certificate in the browser (once)."
    sudo apt-get install -y libnss3-tools >/dev/null
  fi
  if command -v certutil >/dev/null 2>&1; then
    mkdir -p "$NSSDB"
    [ -f "$NSSDB/cert9.db" ] || certutil -d "sql:$NSSDB" -N --empty-password
    certutil -d "sql:$NSSDB" -L -n blackjack-booth-ca >/dev/null 2>&1 \
      || certutil -d "sql:$NSSDB" -A -t "C,," -n blackjack-booth-ca -i "$CA"
  else
    echo "Screens: LiteLLM and Langfuse will show a certificate warning. Fix: sudo apt install libnss3-tools, then ./booth.sh restart"
  fi
  # The platform-admin login for LiteLLM and Langfuse comes from the agent's token: the Mac's
  # deploy/eks/cluster.sh up sets the same password in Keycloak. Nothing to type or remember.
  TOKEN=$(sed -n 's/^AGENT_TOKEN=//p' .env | tail -n 1 | tr -d '[:space:]')
  PASS=
  if [ -n "$TOKEN" ]; then
    PASS=$(printf 'platform-admin:%s' "$TOKEN" | openssl dgst -sha256 -binary | openssl base64 | tr -dc 'A-Za-z0-9' | cut -c1-24)
    code=$(printf '%s' "$PASS" | curl -s -o /dev/null -w '%{http_code}' --max-time 10 --cacert "$CA" \
          --resolve "keycloak.$DOMAIN:443:$IP" \
          -d client_id=admin-cli -d grant_type=password -d username=platform-admin \
          --data-urlencode password@- \
          "https://keycloak.$DOMAIN/realms/platform/protocol/openid-connect/token" 2>/dev/null)
    case "$code" in
      400|401) echo "Screens: Keycloak refuses the platform-admin password. On the Mac: deploy/eks/cluster.sh admin-password" ;;
    esac
  fi
  if grep -q '^PLATFORM_ADMIN_PASSWORD=' .env 2>/dev/null; then  # from older versions; no longer used
    grep -v '^PLATFORM_ADMIN_PASSWORD=' .env > .env.tmp && mv .env.tmp .env && chmod 600 .env
  fi
  OPENED="the game, LiteLLM, and Langfuse"
  set -- "$GAME" "https://litellm-ui.$DOMAIN/ui/" "https://langfuse.$DOMAIN/" \
         --host-resolver-rules="MAP *.$DOMAIN $IP"
fi

mkdir -p "$PROFILE"
nohup "$BROWSER" --user-data-dir="$PROFILE" --no-first-run --new-window "$@" >/dev/null 2>&1 &
echo "Screens: opened $OPENED."
if [ -n "${PASS:-}" ]; then
  echo "LiteLLM and Langfuse login:  user platform-admin   password $PASS"
fi
