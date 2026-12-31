#!/bin/sh
# Start and stop the booth container.
#
#   ./booth.sh start     build if needed, and start (with the USB camera, if there is one)
#   ./booth.sh stop      stop
#   ./booth.sh restart   restart, e.g. after editing booth-data/config.yaml
#   ./booth.sh update    get the latest code, rebuild, and start
#   ./booth.sh logs      follow the log (Ctrl+C stops following, not the booth)
#   ./booth.sh status    is it running?
#   ./booth.sh check     is the booth ready for visitors: running, camera, card model, agent
#   ./booth.sh run ...   run a command in the booth, e.g. ./booth.sh run python scripts/check_camera.py
#   ./booth.sh screens   open the game, LiteLLM, and Langfuse in one browser window (start does it)
#   ./booth.sh login     show the LiteLLM and Langfuse login (start and restart show it too)
#
# The camera: the first /dev/video* device. CAMERA_DEVICE=/dev/video2 picks another.
# The agent: scripts/connect_agent.sh writes AGENT_URL, AGENT_TOKEN, and AGENT_HOST_IP to .env.
set -e
cd "$(dirname "$0")"

# The container is defined in container/ (Dockerfile, docker-compose.yml). The project directory stays
# the repository root, so .env and booth-data/ are found here. The camera goes in through CAMERA_DEVICE.
compose() {
  camera="${CAMERA_DEVICE:-$(ls /dev/video* 2>/dev/null | head -n 1)}"
  if [ -n "$camera" ]; then export CAMERA_DEVICE="$camera"; fi
  docker compose -f container/docker-compose.yml --project-directory . "$@"
}

# Once: a config.yaml from before 2026-11-19 starts on the simulated table. Start on the real one;
# the Simulation button on /play still switches. After this, a mode you set yourself is kept.
real_table_default() {
  cfg=booth-data/config.yaml
  [ -f "$cfg" ] && [ ! -f booth-data/.real-table-default ] || return 0
  sed -i.bak 's/^  mode: simulated /  mode: camera    /' "$cfg" && rm -f "$cfg.bak"
  touch booth-data/.real-table-default
}

# The agent moved from agent.blackjack.example.com to a real domain on 2026-12-07. A .env from before that
# can't reach it: save the current address and certificate, and keep the token. If the agent doesn't
# answer (the cluster is down), the booth starts anyway and this runs again on the next start.
current_agent_address() {
  grep -q '^AGENT_HOST=agent\.blackjack\.example\.com' .env 2>/dev/null || return 0
  echo "The agent has a new address. Saving it."
  SAVE_ONLY=1 scripts/connect_agent.sh || echo "Not saved: the booth plays the math until the agent answers. Then run ./booth.sh restart."
}

started() {
  camera="${CAMERA_DEVICE:-$(ls /dev/video* 2>/dev/null | head -n 1)}"
  echo
  echo "The booth is starting. Open http://localhost:8000 (or http://<this-computer's-ip>:8000): every page is linked there."
  if [ -n "$camera" ]; then
    echo "Camera: $camera"
  else
    echo "Camera: none found. The simulated table works; for a real table, plug in the USB camera and run ./booth.sh restart."
  fi
  # On the booth's own screen (Linux), open the game, LiteLLM, and Langfuse.
  if [ "$(uname)" = Linux ]; then
    scripts/open_screens.sh || true
  fi
  scripts/platform_login.sh || true
}

# Ready for visitors? Everything the booth can check itself, then the one thing it can't.
check() {
  problems=0
  ok()   { printf '  \033[32mok\033[0m    %s\n' "$*"; }
  warn() { printf '  \033[31mcheck\033[0m %s\n' "$*"; problems=$((problems + 1)); }
  echo "Is the booth ready?"
  health=$(compose ps --format '{{.Status}}' booth 2>/dev/null | head -n 1)
  case "$health" in
    *healthy*) case "$health" in *unhealthy*) warn "booth: $health. Read ./booth.sh logs" ;; *) ok "booth: $health" ;; esac ;;
    "") warn "booth: not running. Run ./booth.sh start"; echo; return 1 ;;
    *)  warn "booth: $health (it shows healthy about 30 seconds after a start; run check again)" ;;
  esac
  camera="${CAMERA_DEVICE:-$(ls /dev/video* 2>/dev/null | head -n 1)}"
  if [ -n "$camera" ]; then ok "camera: $camera"; else warn "camera: none found. Plug in the USB camera, then ./booth.sh restart"; fi
  # The rest, asked of the booth itself, so this needs nothing on the computer but Docker.
  compose exec -T booth python - <<'PY' || problems=$((problems + 1))
import json, sys, urllib.request
def get(path, post=False):
    req = urllib.request.Request("http://localhost:8000" + path, method="POST" if post else "GET")
    return json.load(urllib.request.urlopen(req, timeout=30))
bad = 0
def line(good, text):
    global bad
    bad += not good
    print("  \033[%sm%s\033[0m %s" % ("32" if good else "31", "ok   " if good else "check", text))
s = get("/api/state")
if s.get("camera_error"):
    line(False, "real table: " + s["camera_error"])
else:
    line(True, "real table: the camera gives a picture and the card model is loaded")
line(s.get("mode") == "camera", "playing on: " + ("the real table" if s.get("mode") == "camera"
     else "the simulated table. Simulation on /play switches to the real table"))
a = get("/api/agent/check", post=True)
if a.get("ok") and not a.get("host"):
    line(False, "agent: not connected, so the booth plays the math itself. On the Mac: deploy/eks/cluster.sh connect")
elif a.get("ok"):
    line(True, "agent: up at %s, answered in %s ms" % (a["host"], a.get("latency_ms")))
else:
    line(False, "agent: no answer (%s). On the Mac: deploy/eks/cluster.sh status" % a.get("error"))
sys.exit(1 if bad else 0)
PY
  echo
  if [ "$problems" = 0 ]; then
    echo "Ready. Last check by eye: open http://localhost:8000/train?tab=test, deal 3 overlapped cards in a seat,"
    echo "and see that all 3 are read. Then put the marker on Ace's spot and see it show on Ace's seat."
  else
    echo "Not ready yet: fix the lines marked check, then run ./booth.sh check again."
    return 1
  fi
}

case "${1:-}" in
  start)   real_table_default; current_agent_address; compose up -d --build; started ;;
  stop)    compose down ;;
  restart) real_table_default; current_agent_address; compose down; compose up -d; started ;;
  update)  git pull; exec "$0" start ;;  # the new booth.sh does the rest
  logs)    compose logs -f booth ;;
  status)  compose ps ;;
  check)   check ;;
  run)     shift; compose exec booth "$@" ;;
  screens) scripts/open_screens.sh ;;
  login)   scripts/platform_login.sh ;;
  *)       sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
