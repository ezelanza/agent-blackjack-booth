#!/bin/sh
# Start and stop the booth container.
#
#   ./booth.sh start     build if needed, and start (with the USB camera, if there is one)
#   ./booth.sh stop      stop
#   ./booth.sh restart   restart, e.g. after editing booth-data/config.yaml
#   ./booth.sh update    get the latest code, rebuild, and start
#   ./booth.sh logs      follow the log (Ctrl+C stops following, not the booth)
#   ./booth.sh status    is it running?
#   ./booth.sh run ...   run a command in the booth, e.g. ./booth.sh run python scripts/check_camera.py
#   ./booth.sh screens   open the game, LiteLLM, and Langfuse in one browser window (start does it)
#   ./booth.sh login     show the LiteLLM and Langfuse login (start and restart show it too)
#
# The camera: the first /dev/video* device. CAMERA_DEVICE=/dev/video2 picks another.
# The agent: scripts/connect_agent.sh writes AGENT_URL, AGENT_TOKEN, and AGENT_HOST_IP to .env.
set -e
cd "$(dirname "$0")"

compose() {
  files="-f docker-compose.yml"
  camera="${CAMERA_DEVICE:-$(ls /dev/video* 2>/dev/null | head -n 1)}"
  if [ -n "$camera" ]; then
    files="$files -f docker-compose.camera.yml"
    export CAMERA_DEVICE="$camera"
  fi
  if grep -q '^AGENT_HOST_IP=.' .env 2>/dev/null; then
    files="$files -f docker-compose.agent.yml"
  fi
  docker compose $files "$@"
}

# Once: a config.yaml from before 2026-11-19 starts on the simulated table. Start on the real one;
# the Simulation button on /play still switches. After this, a mode you set yourself is kept.
real_table_default() {
  cfg=booth-data/config.yaml
  [ -f "$cfg" ] && [ ! -f booth-data/.real-table-default ] || return 0
  sed -i.bak 's/^  mode: simulated /  mode: camera    /' "$cfg" && rm -f "$cfg.bak"
  touch booth-data/.real-table-default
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
  # On the booth's own screen (Linux with a desktop), open the game, LiteLLM, and Langfuse.
  if [ "$(uname)" = Linux ] && { [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; }; then
    scripts/open_screens.sh || true
  fi
  scripts/platform_login.sh || true
}

case "${1:-}" in
  start)   real_table_default; compose up -d --build; started ;;
  stop)    compose down ;;
  restart) real_table_default; compose down; compose up -d; started ;;
  update)  git pull; exec "$0" start ;;  # the new booth.sh does the rest
  logs)    compose logs -f booth ;;
  status)  compose ps ;;
  run)     shift; compose exec booth "$@" ;;
  screens) scripts/open_screens.sh ;;
  login)   scripts/platform_login.sh ;;
  *)       sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
