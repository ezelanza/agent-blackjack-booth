#!/bin/sh
# Open the booth's screens in one browser window on this Linux computer:
# the game (/play), LiteLLM, and Langfuse. ./booth.sh start and restart run it.
#
#   scripts/open_screens.sh
#
# LiteLLM and Langfuse are on the agent's cluster, at *.<domain> (blackjack.example.com unless the
# connect line named another). The window
# sends those names to the cluster's load balancer (AGENT_HOST_IP in .env, written by
# scripts/connect_agent.sh) and trusts the cluster's certificate. Without AGENT_HOST_IP,
# only the game opens. The window has its own profile, so the platform logins are kept.
# If the window is already open, it is closed and opened again with every page.
cd "$(dirname "$0")/.."

# From an SSH session there is no DISPLAY: use the desktop logged in on the booth's screen.
if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ] && [ -S /tmp/.X11-unix/X0 ]; then
  export DISPLAY=:0
  auth=$(ls /run/user/"$(id -u)"/.mutter-Xwaylandauth.* 2>/dev/null | head -n 1)
  [ -n "$auth" ] && export XAUTHORITY="$auth"
fi
if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
  echo "Screens: no desktop found, so no browser opened. Log in on the booth's screen, then ./booth.sh screens"
  exit 0
fi

# The domain and CA that scripts/connect_agent.sh saved (AGENT_HOST in .env, booth-data/gateway.pem).
HOST=$(sed -n 's/^AGENT_HOST=//p' .env 2>/dev/null | tail -n 1)
DOMAIN=${HOST#agent.}
DOMAIN=${DOMAIN:-blackjack.example.com}
CA=deploy/eks/gateway-ca.pem
[ -f booth-data/gateway.pem ] && CA=booth-data/gateway.pem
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
# A window left from an earlier start may lack LiteLLM and Langfuse, or the settings that reach
# them (Chrome keeps the settings of its first launch). Close it and open a fresh one; the profile
# keeps the logins.
if pgrep -f "user-data-dir=$PROFILE" >/dev/null 2>&1; then
  pkill -f "user-data-dir=$PROFILE"
  for _ in $(seq 1 20); do pgrep -f "user-data-dir=$PROFILE" >/dev/null 2>&1 || break; sleep 0.5; done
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
    # Named after the CA itself, so a new CA (another domain or certificate) is added too.
    NICK=blackjack-booth-ca-$(openssl x509 -in "$CA" -noout -fingerprint -sha256 2>/dev/null | sed 's/.*=//' | tr -d ':' | cut -c1-12)
    certutil -d "sql:$NSSDB" -L -n "$NICK" >/dev/null 2>&1 \
      || certutil -d "sql:$NSSDB" -A -t "C,," -n "$NICK" -i "$CA"
  else
    echo "Screens: LiteLLM and Langfuse will show a certificate warning. Fix: sudo apt install libnss3-tools, then ./booth.sh restart"
  fi
  OPENED="the game, LiteLLM, and Langfuse"
  set -- "$GAME" "https://litellm-ui.$DOMAIN/ui/" "https://langfuse.$DOMAIN/" \
         --host-resolver-rules="MAP *.$DOMAIN $IP"
fi

mkdir -p "$PROFILE"
# --test-type hides Chrome's "unsupported command-line flag" bar, which --host-resolver-rules shows on
# the booth's screen. It only affects this window's own profile, not the computer's normal Chrome.
nohup "$BROWSER" --user-data-dir="$PROFILE" --no-first-run --test-type --new-window "$@" >/dev/null 2>&1 &
echo "Screens: opened $OPENED."
