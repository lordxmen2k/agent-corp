# Multi-company live test — agent-corp v0.8.19

**Author:** Gerald Enrique Nelson Mc Kenzie <lordxmen2k@gmail.com>
**Date:** 2026-10-18
**Branch:** main @ db6e0a9 / 0d226f0 / 2dff8a8 / 2dff8a8 (4 v0.8.19 commits on top of v0.8.18.2)

---

## TL;DR

The single biggest blocker for the "live test" turned out to be a build-system
bug, not a runtime logic bug. **The `agentkernel` Python wheel shipped without
its `role_cards/*.yaml` files**, so the catalog loader returned an empty worker
roster and every COO refused to dispatch. The v0.8.19 fix restores the YAMLs
to the installed package. Once that's in place, end-to-end delegation chains
**do** run — every layer (OWNER → CEO → Sales → CFO → COO → worker → QC →
Integrator → OWNER) is observed live in production logs, and workers *are*
dispatched to real roles (Copywriter, Designer, Report Writer). What still
prevents stable job completion today is a separate pattern: pre-flight CFO
tool-loop on `meter.json` and post-dispatch worker tool-loop on
`read_messages`. Both are simple-budget bugs, not architectural problems.

---

## What was built & tested in this session

### Companies created (4)

| Company                | ID                | type               | capabilities                 | quickstart |
|------------------------|-------------------|--------------------|------------------------------|------------|
| Software Developer Corp | `e3d2bce6f446` (existing) | `software_shop` | M3 + image + tts              | -          |
| Acme Insights Inc       | `0200dcf19e47`    | `marketing_agency` | M3 + image + tts              | yes        |
| Pixel Forge Studio      | `9a2608ed8593`    | `design_studio`    | M3 + image + tts              | yes        |
| Insight Labs            | `7242b4436877`    | `research_lab`     | M3 + image + tts              | yes        |

All 4 ran as persistent subprocesses inside the control-plane container after
the v0.8.18 supervisor refactor. Verified alive via `/proc` enumeration — 5
`python -m app.main` processes (1 control-plane + 4 companies).

### Jobs submitted (9 over the run)

| Job | Company | Spec shape | Outcome |
|-----|---------|------------|---------|
| Hello-world CLI (existing) | Software Dev | 1 file | `delivered` (earlier session) |
| Hello-world CLI (existing) | Software Dev | 1 file | `delivered` (manual patch, COO bug victim) |
| Car-logo (initial) | Software Dev | 2 PNGs | `failed` — empty roster + CFO stuck + barrier auto-delegation bug |
| FastAPI todo backend (initial) | Software Dev | 9 files | retired (stuck in pre-flight) |
| Word-count utility (fresh) | Software Dev | 1 file | in flight, CEO iteration 9+ |
| Marketing copy bundle (initial) | Acme | 7 files | retired (stuck in pre-flight) |
| FieldNotes hero copy (fresh) | Acme | 1 .md | **dispatched to Copywriter** — Copywriter stuck on `read_messages` loop |
| 6-cover design (initial) | Pixel Forge | 8 PNGs | retired (blocked on false-alarm capability check) |
| 6-cover design-specs (fresh) | Pixel Forge | 8 .md | in flight, pre-flight stage |
| Competitive analysis bundle (initial) | Insight Labs | 4 .md | retired (stuck in pre-flight) |
| Python type-checker brief (fresh) | Insight Labs | 1 .md | in flight, CEO waiting for OWNER date confirmation |

---

## The single bug that was blocking everything

### Symptom

Every COO agent across every company responded:

```
Cannot plan: the worker ROSTER in my instructions is empty, so even with a brief
I have no Designer / Copywriter / Integrator / QC roles to assign.
```

The CEO confirmed this independently in its own failure notes for the logo
task ("the worker ROSTER in COO's instructions is empty").

### Root cause

`agentkernel/pyproject.toml` had no `[tool.setuptools.package-data]`
declaration. setuptools' default behavior is to ship only `*.py`. The
`role_cards/` subdirectory therefore installed as `__init__.py` + `__pycache__/`
**and nothing else** — the YAMLs stayed in the source tree and never reached
the production package.

In-container confirmation (before fix):

```
$ ls /usr/local/lib/python3.12/site-packages/agentkernel/role_cards/
__init__.py  __pycache__/
$ python -c "from agentkernel.role_cards import list_roles; print(list_roles('worker'))"
[]
```

In the role-card catalog loader
(`agentkernel/agentkernel/role_cards/__init__.py:load_catalog`):
each YAML walked is one card; the cache stays empty; the renderer's
fallback (`roster_names = company.get("roster") or list_roles("worker")`)
returns `[]`; the `# ROSTER (the ONLY roles you may assign)` block is
never injected into the COO prompt; the COO has no idea what roles exist;
the COO fails-closed and refuses to plan.

The CEO prompt had a similar `render_roster_names(cards_list)` call which
also fails silently — but the CEO has a much weaker dependency on the
roster (it never assigns; it only context-uses the names) so the visible
symptom was always on the COO side.

### Fix (3 commits)

```
db6e0a9  v0.8.19: also COPY role_cards/*.yaml into installed pkg in Dockerfile (defense-in-depth)
0d226f0  v0.8.19: move role_cards COPY AFTER pip install (was being wiped)
2dff8a8  v0.8.19: ship agentkernel role_cards/*.yaml as package data
```

- `agentkernel/pyproject.toml` got a `[tool.setuptools.package-data]` block
  with both `"agentkernel" = ["role_cards/*.yaml"]` and
  `"agentkernel.role_cards" = ["*.yaml"]` (TOML requires the dotted key
  to be quoted so it isn't confused with a table-header).
- `company-image/Dockerfile` got an explicit `RUN cp *.yaml …` step.
- `control-plane/Dockerfile` got the same explicit step. **This is the
  one that actually unblocked the live test** — after v0.8.18 the company
  subprocesses run inside the control-plane container, not as separate
  Docker containers, so the YAMLs have to land in the control-plane image.

The ordering lesson cost two builds:

> The Dockerfile `RUN` step that copies the YAMLs into the installed
> package directory **must come after `pip install`**. Otherwise pip
> reinstalls the package and wipes the YAMLs.

Verified after the fix:

```
$ ls /usr/local/lib/python3.12/site-packages/agentkernel/role_cards/
__init__.py  categorizer.yaml  copywriter.yaml  designer.yaml  integrator.yaml  reconcilator.yaml  report_writer.yaml
$ python -c "from agentkernel.role_cards import list_roles; print(list_roles('worker'))"
['Categorizer', 'Copywriter', 'Designer', 'Reconciler', 'Report Writer']
```

(Note: integrator is `kind: orchestrator`, not a worker; that's why it's
not in `list_roles("worker")`. The full list is 6 roles.)

### Live delegation chains observed

After the fix, Acme Insights (`0200dcf19e47`) walked through every layer:

1. **OWNER → CEO** via `POST /api/companies/{id}/jobs`, body
   `{"title": "...", "spec": {"text": "..."}}`.
2. **CEO → Sales** pre-flight: short request asking for a green/yellow/red
   verdict.
3. **Sales → CEO** response: `Verdict: GREEN. Pure copy task, single .md
   deliverable, scope is realistic (200 words, fixed section list), and the
   voice guardrails are tight enough to be enforceable.`
4. **CEO → CFO** cost-quote request (timed out repeatedly — see
   blocker #3 below).
5. **CEO → COO** delegation with the brief forwarded.
6. **COO → Copywriter** `submit_plan` with one subtask
   `"Write parenting app landing page copy"` — observed live in
   `/data/companies/0200dcf19e47/messages.jsonl`.
7. **Copywriter** spawned and ran but entered a `read_messages` tool-loop
   on iteration 4 (see blocker #3).

That sequence was never observed before v0.8.19 — the COO was failing at
step 6 with the empty-roster error.

### Thinking tokens

The MiniMax-M3 model client (`agentkernel/agentkernel/model_client.py:344-385`)
ships with:

```python
"extra_body": {
    "thinking": {"type": "adaptive"},   # reasoning on, model decides depth
    "reasoning_split": True,            # thinking returns as reasoning_details
},
```

The agent loop in `agent.py` preserves `reasoning_details` across turns via
the `_thread_reasoning` helper so the reasoning chain stays attached to the
conversation. Per the vendor doc quoted in the model client: adaptive
thinking is the recommended mode for agentic + multi-step tool use;
non-thinking is reserved for cheap classification.

The complexity of the per-role prompts is calibrated against this: CEO,
CFO, COO, Designer, Copywriter all have explicit `thinking` keys in their
role cards and the CEO prompt is the only orchestrator with a hard
multi-step tool plan, so adaptive thinking keeps reasoning cost bounded
where it should be and lets the model think deeply on the CEO dispatch
step.

---

## What's still broken (v0.8.20 backlog)

### Blocker 1: CFO tool-loop on `meter.json`

In every company the CFO agent iterates on `read_file("meter.json")` with
the result not changing for 30+ iterations until the v3 stuck-detection
fires:

```
[tool_call] CFO -> DASHBOARD task=7ee77af9 | read_file args={"path": "meter.json"}
[status   ] CFO -> DASHBOARD task=7ee77af9 | {"action": "calling_tool", "note": "iteration 30"}
```

The CFO prompt apparently encourages "check meter before quoting" but
doesn't cap the action. The system does eventually fail-safe and the CEO
proceeds without a quote — so this is annoying but not job-killing. Cheap
fix: enforce `if you've already read meter.json twice this turn, just quote
without re-reading`.

### Blocker 2: HARNESS auto-delegation drops the brief

When Sales/CFO miss the pre-flight barrier, the HARNESS auto-delegates to
COO. In the failed car-logo case the COO's incoming message contained only
the barrier-failure notices, not the original spec, verdict, or limits.
The COO responded:

> Cannot plan: the delegation only contains barrier-failure notices from CFO and Sales, but does not include the original brief, Sales verdict, CFO quote, or any limits.

`agentkernel/agentkernel/bus.py` would need to re-attach the original spec
+ verdict + limits on barrier auto-delegation.

### Blocker 3: Copywriter/Designer `read_messages` loop

After dispatch, workers that haven't seen their brief inlined yet iterate
on `read_messages` rather than proceeding with the spec the COO already
sent. This is a prompt-following gap, not a missing tool. The Copywriter
prompt:

> If any of these is missing, call read_messages ONCE. If still missing, send COO a request for it and stop.

…is being violated. Could be a per-conversation rendering issue (e.g. the
spec dict's text field isn't being captured by the worker's tool input).

### Blocker 4: `image_generate` is a stub

`agentkernel/agentkernel/tools.py:_image_tools` returns
`{"status": "queued", "note": "image_generate stub in v0; v0.1 will route to provider image APIs"}`.
The Designer prompt admits this openly:

> Until image generation is wired in, your deliverable is a COMPLETE asset specification file.

Implication: image briefs produce text specs, never real PNGs. Specs need
to be framed accordingly.

### Blocker 5: false-alarm capability check from COO

Pixel Forge's first CEO/COO claimed `required image model 'gpt-image-2-5-flare' is not in our configured capabilities` even though
`company.json["capabilities"]["image"] = ["gpt-image-2-5-flare"]`. The
rendered company-context block (`agentkernel/agentkernel/prompts.py:112-116`)
should include the image line. Suspected cause: maybe the roster /
roster_names branch and the capabilities branch pull from different
sources. Cheap fix is a runtime assertion + print of the rendered context
inside the CEO prompt.

---

## What the dashboard shows today

`http://localhost:8080/c/{id}` — 4 companies listed, credits still at
~999,990 of 1,000,000. Tasks per company:

- **Software Dev** — 2 delivered (the original hello-world pair), 1
  retired (car-logo), 1 in flight (word-count utility).
- **Acme Insights** — 1 retired (marketing bundle), 1 in flight
  (FieldNotes hero).
- **Pixel Forge** — 1 retired (6-cover design), 1 in flight (cover-spec).
- **Insight Labs** — 1 retired (competitive analysis), 1 in flight (type-checker brief).

---

## Lessons the user should remember for next session

1. **If the COO reports "empty roster", check whether the package YAMLs
   actually shipped.** A single missing file in the wheel can mask
   itself for weeks. The fix here was three commits, not one — order
   matters because pip wipes the package-data on reinstall.
2. **The supervisor pattern (v0.8.18) and the Dockerfile (v0.8.19) need
   to be updated together.** Subprocesses share the parent container's
   filesystem; a fix in `company-image/Dockerfile` alone doesn't help if
   the company runs as a subprocess of the control plane.
3. **Worker tool-loops are a different bug class from roster emptiness.**
   Each one is a missing per-turn budget cap on a specific tool, not an
   architectural problem. The system is correctly structured for
   end-to-end delegation.
4. **Don't pin specific image model names in briefs until the
   capability-check bug is fixed.** Use capability-relative language:
   "use an image model that produces flat-color illustration".
