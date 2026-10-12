# LIVE_TEST.md — 5-minute end-to-end smoke test

> **Run this after your first deploy** to confirm the whole stack works
> against real models. Requires a MiniMax API key (or any other reasoning
> provider you wired up).

This document is intentionally not runnable from the sandbox — it requires:
- A running Agent Corp stack (control plane + at least one company container)
- A real model API key in the environment
- The host's network reachable from your laptop

Run it from your laptop or from a shell on the same host that runs the control plane.

---

## Prerequisites

```bash
# 1. The stack is up
docker compose ps
# → control-plane, dashboard, and any company containers you spawned

# 2. The control plane health endpoint is green
curl -s http://localhost:8080/api/health
# → {"status":"ok","ts":...}

# 3. You have a valid MiniMax key (or any other model)
echo $MINIMAX_API_KEY | head -c 20
# → sk-cp-... (or "sk-..." for OpenAI, etc.)
```

If the key isn't set, set it on the host BEFORE spawning the company:

```bash
export MINIMAX_API_KEY=sk-cp-your-key-here
docker compose restart control-plane
```

The control plane reads the env var when it spawns a new company container.

---

## Test 1 — Quick Start boots a company in 30s

**Goal:** prove the onboarding → spawn → agents-alive path works end-to-end with a real model.

```bash
# Create a Quick Start company via the control plane API
COMPANY=$(curl -s -X POST http://localhost:8080/api/companies \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "Smoke Test Co",
    "tagline": "Verifying the live flow",
    "type": "marketing_agency",
    "quickstart": true
  }')
echo "$COMPANY" | python3 -m json.tool

# Pull the company id + container port out
CID=$(echo "$COMPANY" | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])")
PORT=$(echo "$COMPANY" | python3 -c "import sys,json; print(json.load(sys.stdin)['container_port'])")
echo "Company: $CID on port $PORT"

# Wait 5s for the container to come up
sleep 5

# Health check
curl -s http://localhost:$PORT/api/health
# → {"status":"ok","company_id":"...","name":"Smoke Test Co"}

# All 7 agents should be present
curl -s http://localhost:$PORT/api/agents | python3 -m json.tool
# → 7 entries: CEO, CFO, COO, Designer, Copywriter, QC, Sales
```

**Pass criteria:** the company spawns in < 10s, the health endpoint returns 200, the agents endpoint returns 7 entries.

---

## Test 2 — Submit a job and watch it flow through 7 agents

**Goal:** prove the end-to-end job lifecycle works, including the real model call and the watchdog gates.

```bash
# Submit a small job: write a 100-word product description
JOB=$(curl -s -X POST http://localhost:$PORT/api/jobs \
  -H 'Content-Type: application/json' \
  -d '{
    "title": "Write a 100-word product description",
    "spec": {
      "product": "An eco-friendly bamboo water bottle",
      "audience": "environmentally-conscious millennials",
      "tone": "playful but informative"
    }
  }')
echo "$JOB" | python3 -m json.tool
TASK_ID=$(echo "$JOB" | python3 -c "import sys,json; print(json.load(sys.stdin)['task_id'])")
echo "Task: $TASK_ID"

# Watch the log for 60s (Ctrl-C to stop early)
echo "Streaming log for 60s…"
timeout 60 curl -sN http://localhost:8080/api/companies/$CID/log?limit=500 | python3 -c "
import sys, json
for line in sys.stdin:
    line = line.strip()
    if not line: continue
    try:
        # the API returns JSON; for streaming we'd use WS, but for the smoke
        # test we just poll
        pass
    except: pass
" || true

# After 60s, check the task state
curl -s http://localhost:$PORT/api/tasks | python3 -m json.tool
# → look for the task_id; it should be in a state beyond 'submitted'
#    (probably 'in_progress' or 'qc_review' or 'delivered')
```

**Pass criteria:** the task moves through at least 2 states (e.g. `submitted` → `ceo_review` or `delivered`). The log shows messages between at least 3 different agents.

If the task is stuck in `submitted`, check:
- `curl -s http://localhost:$PORT/api/agents` — every agent's `last_action` should be "thinking" or "calling_tool", not "idle"
- `curl -s http://localhost:$PORT/api/meter` — `total_tokens` should be > 0 (a real model call happened)
- If `total_tokens == 0` and `last_action == "waiting"`, the model call failed — check the log for a `ping_user` message

---

## Test 3 — Credit burn matches the meter

**Goal:** prove the cost accounting is real (not a stub).

```bash
# Read the credit account and the meter
curl -s http://localhost:8080/api/companies/$CID/meter | python3 -m json.tool
# → credit_account.current should be < credit_account.starting (1,000,000)
# → meter.credits should match credit_account.starting - credit_account.current
```

**Pass criteria:** the two numbers match within ±0.01 credits. If they don't, there's a bug in the meter's interaction with the credit account — open an issue.

---

## Test 4 — Customer Sim + QC actually evaluate the deliverable

**Goal:** prove the watchdog gating isn't a rubber-stamp.

```bash
# Tail the log filtered for QC and CUSTOMER_SIM messages
curl -s http://localhost:8080/api/companies/$CID/log?limit=200 | python3 -c "
import sys, json
data = json.load(sys.stdin)
for m in data['messages']:
    if m['from_role'] in ('QC', 'CUSTOMER_SIM') or 'verdict' in str(m.get('body', {})):
        print(m['from_role'], '->', m['to_role'], ':', json.dumps(m['body'])[:200])
"
```

**Pass criteria:** you see at least one message from QC and one from a Customer Sim persona, each with a `verdict` (PASS / FAIL or green / yellow / red).

If you only see PASS verdicts on obviously broken output, the watchdogs are rubber-stamping — that's a bug. Open an issue.

---

## Test 5 — Dashboard live stream works

**Goal:** prove the WebSocket pushes events to the browser.

```bash
# In a separate terminal, start a WS client
python3 -c "
import asyncio, websockets, json
async def go():
    async with websockets.connect('ws://localhost:8080/api/companies/$CID/stream') as ws:
        for _ in range(10):
            msg = await ws.recv()
            data = json.loads(msg)
            print(data.get('from_role'), '->', data.get('to_role'), data.get('kind'))
asyncio.run(go())
"

# In the original terminal, submit a small job
curl -s -X POST http://localhost:$PORT/api/jobs \
  -H 'Content-Type: application/json' \
  -d '{"title": "Stream test", "spec": {"text": "hi"}}'
```

**Pass criteria:** the WS client prints at least 3 events within 5 seconds of job submission (OWNER → CEO, then CEO → CFO or COO, then a status event from one of the agents).

---

## Test 6 — Retire a delivered job

**Goal:** prove the archive flow works.

```bash
# Wait for the test 2 job to be DELIVERED, then retire it
curl -s -X POST http://localhost:8080/api/companies/$CID/jobs/$TASK_ID/retire
# → {"retired":"..."}

# Confirm the task is in the retired state
curl -s http://localhost:$PORT/api/tasks | python3 -m json.tool
# → look for the task_id; state should be "retired"
```

**Pass criteria:** the task state is `retired` and the job no longer appears in the active job board in the dashboard (it's in the archive).

---

## Test 7 — Delete a company

**Goal:** prove the teardown is clean.

```bash
curl -s -X DELETE http://localhost:8080/api/companies/$CID
# → {"deleted":"..."}

# Confirm the container is gone
docker ps | grep $CID
# → no output

# Confirm the volume is gone
ls $AGENT_CORP_DATA/companies/$CID 2>&1
# → No such file or directory
```

**Pass criteria:** the container is stopped, the volume is removed, the control plane's company list no longer includes the company.

---

## What "pass" looks like end-to-end

If all 7 tests pass, you have:
- A working control plane + at least one working company container
- Real model calls succeeding end-to-end
- The 7-agent corporate structure alive and coordinating
- Watchdogs (Sales, QC, Customer Sim) actually evaluating
- Cost accounting that matches real usage
- Live WebSocket streaming
- Retire and delete flows

**Time budget:** 5 minutes for the smoke test on a fresh deploy. If any single step takes > 30s, something is wrong — check the agent states and the log for the bottleneck.

---

## Reporting issues

If a test fails, capture:
1. The exact curl command and its output
2. The full log of the failing company container: `docker logs <container-id>` or `cat $AGENT_CORP_DATA/companies/<id>/container.log`
3. The agent states: `curl -s http://localhost:$PORT/api/agents | python3 -m json.tool`
4. The meter: `curl -s http://localhost:8080/api/companies/$CID/meter | python3 -m json.tool`

Open an issue with that bundle. The dev team needs all four pieces to debug.
