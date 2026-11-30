# The booth: table state, screens, camera, detection, and the simulated table.
# The agent is not in this image. Point the booth at it with AGENT_URL.
#
#   ./booth.sh start                 (builds it with container/docker-compose.yml)
#
# Everything the booth reads or writes is in /data: config.yaml, zones.yaml,
# models/, datasets/. Mount a host folder there so it survives the container.
FROM python:3.12-slim

# OpenCV needs these system libraries, even without a screen.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# CPU build of PyTorch, which Ultralytics needs. The default build would add
# several GB of GPU libraries that the booth does not use: detection runs on OpenVINO.
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu

COPY pyproject.toml README.md ./
COPY container/config.example.yaml ./container/
COPY booth ./booth
COPY scripts ./scripts
RUN pip install --no-cache-dir ".[vision,memory]"
COPY container/entrypoint.sh /usr/local/bin/booth-entrypoint

# The card detector, from Hugging Face (pinned and checksummed). Copied into
# /data/models on the first start, where /train can replace it.
RUN python scripts/download_card_model.py /app/models

ENV BOOTH_HOME=/data \
    PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/state', timeout=4)"

ENTRYPOINT ["booth-entrypoint"]
CMD ["uvicorn", "booth.server.app:app", "--host", "0.0.0.0", "--port", "8000"]
