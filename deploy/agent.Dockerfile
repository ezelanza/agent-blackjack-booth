# Agent service image. Build from the repository root:
#   docker build -f deploy/agent.Dockerfile -t <registry>/blackjack-agent:<version> .
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY booth ./booth
RUN pip install --no-cache-dir ".[memory]"
USER 1000
EXPOSE 8080
CMD ["uvicorn", "booth.agent.service:app", "--host", "0.0.0.0", "--port", "8080"]
