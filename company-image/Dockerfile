FROM python:3.12-slim

WORKDIR /app

COPY agentkernel /app/agentkernel
COPY company-image /app

RUN pip install --no-cache-dir /app/agentkernel && \
    pip install --no-cache-dir -e /app

# v2.2.125: Pillow, so a render can be re-encoded to the format the job
# DECLARED. The image provider returns JPEG -- measured live: 92 KB of
# JFIF bytes -- and a job that asked for "marigold-hero.png" was served
# a JPEG wearing a PNG's name, which the kernel's own reviewer refused
# ("the extension and the content disagree"). The kernel re-encodes the
# bytes when it can and names the file after the truth when it cannot;
# Pillow is what lets the first branch work.
#
# The CHECK side stays standard library only (agentkernel.imagecheck):
# reading a PNG's IHDR or a JPEG's SOF header needs no dependency, and
# the check must run anywhere.
RUN pip install --no-cache-dir "pillow>=10,<13"

# v0.8.19: explicitly copy the role_cards YAMLs into the installed
# package dir AFTER pip install. Setuptools' `packages.find` only
# includes `*.py` by default, so pip installed the package without
# the YAMLs in the production image (the catalog loader silently
# returned an empty worker roster, which is what broke every COO
# dispatch downstream — including the "stuck CFO / empty worker
# roster" failure cascade). This COPY must run AFTER pip install,
# otherwise pip overwrites the YAMLs.
ARG PKG_DIR=/usr/local/lib/python3.12/site-packages/agentkernel
RUN mkdir -p $PKG_DIR/role_cards && \
    cp /app/agentkernel/agentkernel/role_cards/*.yaml $PKG_DIR/role_cards/ && \
    ls -la $PKG_DIR/role_cards/ && \
    echo "v0.8.19 fix: role_cards YAMLs shipped"

EXPOSE 7000

# v2.1.5: bump the per-agent run budget from the 200k default to 500k.
# The CFO/Sales/CEO loops for non-trivial tasks (5+ subtasks, repeated
# revisions) blow past 200k and exit via stuck detection, which makes
# the CEO mark the task failed/delivered with no actual work. 500k is
# enough for ~5–8 LLM turns at the frontier reasoning model.
ENV AGENT_RUN_TOKEN_BUDGET=500000

CMD ["python", "-m", "app.main"]
