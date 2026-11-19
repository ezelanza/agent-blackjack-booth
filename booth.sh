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

started() {
  camera="${CAMERA_DEVICE:-$(ls /dev/video* 2>/dev/null | head -n 1)}"
  echo
  echo "The booth is starting. Open http://localhost:8000 (or http://<this-computer's-ip>:8000): every page is linked there."
  if [ -n "$camera" ]; then
    echo "Camera: $camera"
  else
    echo "Camera: none found. The simulated table works; for a real table, plug in the USB camera and run ./booth.sh restart."
  fi
}

case "${1:-}" in
  start)   compose up -d --build; started ;;
  stop)    compose down ;;
  restart) compose down; compose up -d; started ;;
  update)  git pull; compose up -d --build; started ;;
  logs)    compose logs -f booth ;;
  status)  compose ps ;;
  run)     shift; compose exec booth "$@" ;;
  *)       sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
