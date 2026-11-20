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
  # The platform-admin login for LiteLLM and Langfuse: kept in .env, checked with Keycloak,
  # asked again when it is missing or wrong, and printed every time.
  PASS=$(sed -n 's/^PLATFORM_ADMIN_PASSWORD=//p' .env | tail -n 1)
  # check_pass PW: 0 = Keycloak accepts it, 1 = wrong, 2 = could not ask Keycloak
  check_pass() {
    code=$(printf '%s' "$1" | curl -s -o /dev/null -w '%{http_code}' --max-time 10 --cacert "$CA" \
          --resolve "keycloak.$DOMAIN:443:$IP" \
          -d client_id=admin-cli -d grant_type=password -d username=platform-admin \
          --data-urlencode password@- \
          "https://keycloak.$DOMAIN/realms/platform/protocol/openid-connect/token" 2>/dev/null)
    case "$code" in 200) return 0 ;; 400|401) return 1 ;; *) return 2 ;; esac
  }
  if [ -n "$PASS" ]; then
    check_pass "$PASS"
    if [ $? -eq 1 ]; then
      echo "Screens: Keycloak no longer accepts the saved platform-admin password."
      PASS=
    fi
  fi
  if [ -z "$PASS" ] && [ -t 0 ]; then
    echo "Screens: LiteLLM and Langfuse need the platform-admin password. To set a new one, run"
    echo "deploy/eks/cluster.sh admin-password on the Mac. Enter to skip."
    printf 'platform-admin password: '
    read -r PASS
    if [ -n "$PASS" ]; then
      check_pass "$PASS"
      [ $? -eq 1 ] && echo "Screens: Keycloak does not accept that password either; saved anyway."
      { grep -v '^PLATFORM_ADMIN_PASSWORD=' .env; echo "PLATFORM_ADMIN_PASSWORD=$PASS"; } > .env.tmp
      mv .env.tmp .env
      chmod 600 .env
    fi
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
