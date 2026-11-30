#!/bin/sh
# First start: put a config.yaml in /data to edit, from the example, and the
# card model that came with the image. Files already in /data are kept.
set -e
mkdir -p "$BOOTH_HOME/models" "$BOOTH_HOME/datasets"
for item in cards.pt cards_openvino_model; do
  if [ ! -e "$BOOTH_HOME/models/$item" ]; then
    cp -r "/app/models/$item" "$BOOTH_HOME/models/"
    echo "Added the card model: $BOOTH_HOME/models/$item"
  fi
done
if [ ! -f "$BOOTH_HOME/config.yaml" ]; then
  cp /app/container/config.example.yaml "$BOOTH_HOME/config.yaml"
  echo "Created $BOOTH_HOME/config.yaml from the example. Edit it on the host and restart the container."
fi
exec "$@"
