#!/bin/sh
# First start: put a config.yaml in /data to edit, from the example.
set -e
mkdir -p "$BOOTH_HOME/models" "$BOOTH_HOME/datasets"
if [ ! -f "$BOOTH_HOME/config.yaml" ]; then
  cp /app/config.example.yaml "$BOOTH_HOME/config.yaml"
  echo "Created $BOOTH_HOME/config.yaml from the example. Edit it on the host and restart the container."
fi
exec "$@"
