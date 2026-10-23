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

# The eval rubric has to be in the image. The score endpoint loads it
# from /app/evals/rubric.py (the control plane is at /app/app), and
# without this copy the rubric is not there: every live job answers
# "unscored" and the quality panel can never measure anything.
COPY evals /app/evals

# Symlink so docker_ops.py's path resolution works.
# It looks for parents[2]/company-image/app/main.py. With this
# Dockerfile, parents[2] of /app/app/docker_ops.py is /, so the
# path becomes /company-image/app/main.py. We need that to resolve
# to /app-company-image/app/main.py.
RUN ln -s /app-company-image /company-image

RUN pip install --no-cache-dir /app/agentkernel && \
    pip install --no-cache-dir -e /app && \
    pip install --no-cache-dir docker httpx fastapi uvicorn pydantic croniter

# v2.2.127: Pillow, HERE and not only in the company image.
#
# The kernel runs in THIS container: the companies are SUBPROCESSES of
# the control plane (USE_DOCKER is false), so `from PIL import Image`
# inside the kernel resolves against THIS image's site-packages. With
# Pillow only in the company image, the render could not be re-encoded
# to the format the job declared, and the live Marigold cover was
# saved as "marigold-hero.jpg" -- a JPEG under the name the customer
# asked to be a PNG. The fallback (name the file after the truth) is
# the right last resort, but the customer asked for a PNG.
RUN pip install --no-cache-dir "pillow>=10,<13"

# v0.8.19: copy the role_cards YAMLs into the installed package
# AFTER pip install. Setuptools' `packages.find` only ships `*.py`
# by default and the catalog loader silently returns an empty worker
# roster when YAMLs are missing — every COO dispatch then fails with
# "empty ROSTER in my instructions". This RUN must come AFTER
# `pip install /app/agentkernel` or pip wipes the YAMLs.
RUN mkdir -p /usr/local/lib/python3.12/site-packages/agentkernel/role_cards && \
    cp /app/agentkernel/agentkernel/role_cards/*.yaml \
       /usr/local/lib/python3.12/site-packages/agentkernel/role_cards/ && \
    ls -la /usr/local/lib/python3.12/site-packages/agentkernel/role_cards/ && \
    echo "v0.8.19 fix: role_cards YAMLs shipped in control-plane image"

# We need the docker CLI to spawn company containers
RUN apt-get update && \
    apt-get install -y --no-install-recommends docker.io && \
    rm -rf /var/lib/apt/lists/*

ENV AGENT_CORP_DATA=/data
ENV AGENT_CORP_PORT=8080
EXPOSE 8080

CMD ["python", "-m", "app.main"]
