#!/usr/bin/env bash
# Agent Corp — no-make-required wrapper.
#
# If you don't have `make` installed on your MINGW64 / Linux / Mac,
# run this directly:    ./bin/agent-corp.sh verify
#
# Same targets as the Makefile, just plain bash. Use this for the
# first time you're setting up the stack. After you install `make`
# you can use the Makefile targets directly.

set -e

DOCKER_COMPOSE="docker compose"
GIT_SSL_NO_VERIFY="${GIT_SSL_NO_VERIFY:-1}"
export GIT_SSL_NO_VERIFY

# Python interpreter. On MINGW64 the system Python is `python`
# (not `python3`); on Linux/Mac it's usually `python3`. Pick
# whichever exists. Used by the verify / recreate wrappers that
# need to parse JSON.
if command -v python3 >/dev/null 2>&1; then
    PYTHON=python3
elif command -v python >/dev/null 2>&1; then
    PYTHON=python
else
    echo "ERROR: no python on PATH. Install Python 3 or use WSL." >&2
    exit 1
fi
export PYTHON

# Load .env if present (so MINIMAX_API_KEY etc. are available)
if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    . ./.env
    set +a
fi

cmd="${1:-help}"
shift || true

case "$cmd" in
    build)
        echo "Building all images (this takes a few minutes the first time)..."
        $DOCKER_COMPOSE build --no-cache control-plane dashboard company-image
        ;;
    up)
        echo "Building images from current source (--no-cache so v0.8.5 code is baked in)..."
        $DOCKER_COMPOSE build --no-cache control-plane dashboard company-image
        echo "Starting control-plane + dashboard..."
        $DOCKER_COMPOSE up -d control-plane dashboard
        echo "Stack is starting. Wait ~5s then run:  ./bin/agent-corp.sh verify"
        echo "(If a 500 mentions 'no such column: company.base_url', the image"
        echo " wasn't rebuilt — run './bin/agent-corp.sh up' again and check"
        echo " 'docker compose logs control-plane | grep v0.8' for the migration line.)"
        ;;
    down)
        $DOCKER_COMPOSE down
        ;;
    down-v)
        $DOCKER_COMPOSE down -v
        ;;
    restart)
        $DOCKER_COMPOSE down
        echo "Building images from current source (--no-cache)..."
        $DOCKER_COMPOSE build --no-cache control-plane dashboard company-image
        $DOCKER_COMPOSE up -d control-plane dashboard
        echo "Stack is restarting. Wait ~5s then run:  ./bin/agent-corp.sh verify"
        ;;
    logs)
        $DOCKER_COMPOSE logs -f control-plane
        ;;
    logs-all)
        $DOCKER_COMPOSE logs -f
        ;;
    status)
        $DOCKER_COMPOSE ps
        echo "---"
        echo "Control plane env (API keys should appear below):"
        $DOCKER_COMPOSE exec -T control-plane env 2>/dev/null | grep -E "API_KEY|AGENT_CORP_" || echo "  (control plane not running)"
        ;;
    verify)
        echo "1. /api/health"
        curl -sS http://localhost:8080/api/health || echo "  FAILED"
        echo
        echo "2. /api/companies (was 500 in v0.8.1)"
        curl -sS http://localhost:8080/api/companies || echo "  FAILED"
        echo
        echo "3. /api/catalog/quickstart"
        curl -sS http://localhost:8080/api/catalog/quickstart | head -c 300 || echo "  FAILED"
        echo
        echo "4. v0.8.5/v0.8.7/v0.8.8 migration status (look for base_url backfill + replaced_by column)"
        $DOCKER_COMPOSE logs --no-color control-plane 2>/dev/null | grep -E "v0\.8\.[578]" | tail -5 || echo "  (no migration line found — control plane may not be running)"
        echo
        echo "5. legacy_pre_v084 + superseded companies (use /recreate on these)"
        curl -sS http://localhost:8080/api/companies 2>/dev/null | $PYTHON -c "
import json,sys
data=json.loads(sys.stdin.read())
for c in data.get('companies', []):
    if c.get('legacy_pre_v084') or c.get('status') == 'superseded':
        print(f\"  {c['id']:>14}  {c['name']:<30}  status={c['status']}  base_url={c.get('base_url','(empty)')[:50]}  replaced_by={c.get('replaced_by') or '-'}\")
" 2>/dev/null || echo "  (none)"
        echo
        ;;
    v084-test)
        CID="$($DOCKER_COMPOSE ps --filter "name=agent-corp-company-" -q | head -1 || true)"
        if [ -z "$CID" ]; then
            echo "  (none — create a company in the dashboard first)"
            exit 1
        fi
        echo "Company container: $CID"
        echo "Env (looking for *_API_KEY):"
        docker exec "$CID" env 2>/dev/null | grep -E "API_KEY|COMPANY_ID|COMPANY_PORT" || echo "  (no API keys found)"
        ;;
    v084-proxy-test)
        echo "Creating test company via Quick Start..."
        RESP=$(curl -sS -X POST http://localhost:8080/api/companies \
            -H "Content-Type: application/json" \
            -d '{"name":"agent-corp-sh-test","quickstart":true}')
        CID=$(echo "$RESP" | $PYTHON -c "import json,sys; print(json.loads(sys.stdin.read())['id'])")
        echo "  company id: $CID"
        echo "  base_url:   $(echo "$RESP" | $PYTHON -c "import json,sys; print(json.loads(sys.stdin.read())['base_url'])")"
        echo
        for ep in agents tasks pings; do
            printf "  /api/companies/%s/%-7s -> " "$CID" "$ep"
            curl -sS -o /dev/null -w "HTTP %{http_code}\n" "http://localhost:8080/api/companies/$CID/$ep"
        done
        echo
        echo "Cleaning up..."
        curl -sS -X DELETE "http://localhost:8080/api/companies/$CID" > /dev/null
        echo "  done"
        ;;
    v088-recreate-test)
        # Pick the first legacy_pre_v084 company and try to recreate it.
        LEGACY=$(curl -sS http://localhost:8080/api/companies 2>/dev/null | \
            $PYTHON -c "import json,sys; d=json.loads(sys.stdin.read()); c=[x for x in d.get('companies',[]) if x.get('legacy_pre_v084') and x.get('status')!='superseded']; print(c[0]['id'] if c else '')")
        if [ -z "$LEGACY" ]; then
            echo "  (no legacy_pre_v084 company found — nothing to recreate)"
            exit 1
        fi
        echo "Recreating $LEGACY ..."
        curl -sS -X POST "http://localhost:8080/api/companies/$LEGACY/recreate" | \
            $PYTHON -c "import json,sys; r=json.loads(sys.stdin.read()); print('  new_id:', r.get('new_id')); print('  carried:', r.get('carried_over'))"
        ;;
    recreate-all)
        # Find every company that needs recreating and recreate it via
        # the API. A company needs recreating if:
        #   - legacy_pre_v084=true (old base_url fallback won't work)
        #   - OR container_id starts with 'subprocess-' (subprocess
        #     mode is fragile — the subprocess dies on every control-
        #     plane container restart)
        # Both cases get a fresh Docker-spawned company with the
        # right base_url. The old company becomes a tombstone.
        echo "Finding companies that need recreating..."
        IDS=$(curl -sS http://localhost:8080/api/companies 2>/dev/null | \
            $PYTHON -c "
import json,sys
d=json.loads(sys.stdin.read())
for c in d.get('companies',[]):
    if c.get('status') == 'superseded':
        continue
    ccid = c.get('container_id') or ''
    is_subprocess = ccid.startswith('subprocess-')
    is_legacy = c.get('legacy_pre_v084', False)
    if is_subprocess or is_legacy:
        print(c['id'])
")
        if [ -z "$IDS" ]; then
            echo "  (no companies to recreate)"
            exit 0
        fi
        echo "Recreating:"
        for id in $IDS; do
            echo "  $id ..."
            RESP=$(curl -sS -X POST "http://localhost:8080/api/companies/$id/recreate")
            NEW=$(echo "$RESP" | $PYTHON -c "import json,sys; r=json.loads(sys.stdin.read()); print(r.get('new_id') or r.get('detail','?'))" 2>/dev/null || echo "?")
            echo "    -> $NEW"
        done
        echo
        echo "Done. Refresh the dashboard to see the new companies."
        ;;
    test)
        echo "Running offline unit tests..."
        (cd control-plane && $PYTHON -m unittest discover -s tests -v 2>&1 | tail -30)
        ;;
    test-live)
        echo "Running e2e control plane boot test..."
        (cd control-plane && $PYTHON -m unittest tests.test_control_plane_boot -v 2>&1 | tail -40)
        ;;
    help|--help|-h|"")
        cat <<'EOF'
agent-corp.sh — Agent Corp no-make wrapper

Usage: ./bin/agent-corp.sh <command>

Commands:
  build              Build all docker images
  up                 Start control-plane + dashboard (detached)
  down               Stop containers (keeps volumes)
  down-v             Stop + wipe volumes
  restart            down + up
  logs               Tail control-plane logs (Ctrl-C to exit)
  logs-all           Tail logs for all services
  status             Show running containers + control plane env
  verify             Hit /api/health, /api/companies, /api/catalog/quickstart
  v084-test          Confirm a spawned company has MINIMAX_API_KEY in its env
  v084-proxy-test    End-to-end: create company, hit proxy endpoints, cleanup
  v088-recreate-test Pick the first legacy company and recreate it (1-shot)
  recreate-all       Recreate every legacy_pre_v084 company via the API
  test               Run offline unit tests
  test-live          Run e2e control plane boot test (needs fastapi)
  help               This message

If you DO have `make` installed, prefer the Makefile targets:
  make <command>     Same command names as above
EOF
        ;;
    *)
        echo "Unknown command: $cmd"
        echo "Run './bin/agent-corp.sh help' for the list."
        exit 1
        ;;
esac
