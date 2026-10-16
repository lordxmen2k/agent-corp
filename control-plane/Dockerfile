FROM python:3.12-slim

WORKDIR /app

# Install the agentkernel + the control plane + the company-image.
# The control plane can spawn company containers either via Docker
# (when /var/run/docker.sock is mounted from the host) OR as a
# subprocess of itself. For subprocess mode it needs the
# company-image source to be on disk in the same image.
COPY agentkernel /app/agentkernel
COPY control-plane /app
COPY company-image /app-company-image

# Symlink so docker_ops.py's path resolution works.
# It looks for parents[2]/company-image/app/main.py. With this
# Dockerfile, parents[2] of /app/app/docker_ops.py is /, so the
# path becomes /company-image/app/main.py. We need that to resolve
# to /app-company-image/app/main.py.
RUN ln -s /app-company-image /company-image

RUN pip install --no-cache-dir /app/agentkernel && \
    pip install --no-cache-dir -e /app && \
    pip install --no-cache-dir docker httpx fastapi uvicorn pydantic

# We need the docker CLI to spawn company containers
RUN apt-get update && \
    apt-get install -y --no-install-recommends docker.io && \
    rm -rf /var/lib/apt/lists/*

ENV AGENT_CORP_DATA=/data
ENV AGENT_CORP_PORT=8080
EXPOSE 8080

CMD ["python", "-m", "app.main"]
