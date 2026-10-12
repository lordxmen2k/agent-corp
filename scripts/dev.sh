#!/usr/bin/env bash
# dev.sh — local dev runner that boots the whole stack without Docker.
# Control plane + company containers run as subprocesses on the host.

set -euo pipefail

cd "$(dirname "$0")/.."

export AGENT_CORP_DATA="${AGENT_CORP_DATA:-$PWD/data}"
mkdir -p "$AGENT_CORP_DATA/companies"

# Install everything once
echo "→ Installing agentkernel, control-plane, company-image"
(cd agentkernel && pip install -e . >/dev/null)
(cd company-image && pip install -e . >/dev/null)
(cd control-plane && pip install -e . >/dev/null)

# Start the control plane
echo "→ Starting control plane on http://localhost:8080"
echo "  Data dir: $AGENT_CORP_DATA"
echo "  Open the dashboard at: http://localhost:8080"
echo

cd control-plane
exec python -m app.main
