FROM python:3.12-slim

WORKDIR /app

# Install the agentkernel + the control plane
COPY agentkernel /app/agentkernel
COPY control-plane /app

RUN pip install --no-cache-dir /app/agentkernel && \
    pip install --no-cache-dir -e /app

# We need the docker CLI to spawn company containers
RUN apt-get update && \
    apt-get install -y --no-install-recommends docker.io && \
    rm -rf /var/lib/apt/lists/*

ENV AGENT_CORP_DATA=/data
ENV AGENT_CORP_PORT=8080
EXPOSE 8080

CMD ["python", "-m", "app.main"]
