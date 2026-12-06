# A PREVIEW BUTTON THAT RUNS THE DELIVERED PROJECT

**Date:** 2026-12-06
**Target version:** v2.2.395
**Status:** design approved, not implemented
**Author:** Gerald Enrique Nelson Mc Kenzie (lordxmen2k@gmail.com)
**Copyright:** Tico Internet LLC

---

## 1. The problem, measured

A job is delivered when its files pass QC. QC's tool allowlist is exactly
`{"qc_verdict", "send_message", "update_task"}` (`agentkernel/agentkernel/prompts.py:530`),
so nothing ever *executes* the deliverable before it ships. Two live consequences
on this stack:

* **The stock dashboard (job `345e8da2`) shipped a frontend that was never
  opened in a browser.** It was correct, but nobody knew that until it was
  extracted and served by hand.
* **Its `/api/quote/AAPL` returns 502 with `{"error":"HTTP 429 …"}`** because
  Yahoo rate-limits this host. The project is not broken; the internet is. A
  preview that cannot tell those two apart would send the agents back to the
  drawing board on a project that has nothing wrong with it.

The dashboard's existing `previewDeliverable()` (`dashboard/src/v2/lib/api.ts:841`,
used at `ChangesPanel.tsx:238` and `ThreadsView.tsx:1203`) opens the delivered
**bytes** in a tab. It executes nothing.

## 2. What the kernel can already do

* `agentkernel/agentkernel/brief.py` parses a `Deliverable contract:` block from
  the brief (`declared_contract`, line 566) and `contract_checks()` (line 780)
  turns `entry` into a `runs` check — *"the entry point must be served and
  answer"*.
* `agentkernel/agentkernel/endpoint.py` executes that check: `_load_app` /
  `_routes_of` load the deliverable's **Python ASGI app** in a child process and
  `the_endpoint_answers` (line 813) probes the endpoints the customer named,
  with a fingerprint cache (`_fingerprint`, line 790) and a failure sentence.
* `agentkernel/agentkernel/importable.py` imports a module with `-I` and a
  timeout.

So the kernel already runs customer code pre-QC, in a child process, with
guards. **But `endpoint.py` only understands ASGI apps.** A browser-only
deliverable (`entry: index.html`) is not covered at all — the meeting cost
calculator and the stock dashboard's frontend both fall in that hole.

## 3. Decisions taken

| # | Decision | Why |
|---|---|---|
| 1 | **Playwright facts only — no vision.** | `GET /props` on the local llama-server reports `modalities: {"vision": false, "video": false, "audio": false}` for `Qwen4-35B-A3B-UD-IQ4_XS`. No multimodal projector is loaded, so a screenshot is not seen. Facts are deterministic and cost nothing. |
| 2 | **The project declares how it starts. No declaration, no preview.** | v2.2.394: the kernel does not guess. Guessing what a project is produces a false "broken". |
| 3 | **A failed preview reworks, with a cap; then the delivery stands with the failure recorded.** | The user asked for "go back to the drawing board and fix it". Uncapped rework burns credits forever; a report-only button leaves the fix to the operator. |
| 4 | **The button is the trigger. Nothing runs automatically at delivery.** | A browser run and a possible rework round cost model time; the operator decides when to spend them. |

## 4. The contract

The existing block gains one key:

```
Deliverable contract:
  files: index.html, styles.css, app.js
  entry: index.html
  run: static
```

`run:` is an **allowlist, not a shell**. v1 accepts exactly:

* `static` — serve the job folder over HTTP; the entry must be an `.html`/`.htm` file.
* `uvicorn <module>:<attr>` — an ASGI app inside the job folder.

Anything else is refused **by name** ("this preview cannot run `npm start`"), never
half-attempted. A job with no `run:` line has its Preview button disabled, with
the reason shown.

Parsing lands beside the existing keys in `brief.py` (`declared_contract`,
~line 608; `contract_for`, line 695; `contract_checks`, line 780) so the
structured `deliverable_spec` and the parsed block stay merged the same way.

## 5. Where the preview runs

**Measured constraint:** `control-plane/Dockerfile:33` — *"the kernel runs in
THIS container: the companies are SUBPROCESSES of the control plane (USE_DOCKER
is false)"*. Company rows carry `container_id: subprocess-N` and
`base_url: http://localhost:<port>`. So the browser must live in the
**control-plane image**.

New module `agentkernel/agentkernel/preview.py`, shaped like `endpoint.py`:

1. Resolve the job folder (`paths.resolve_company_root` → `workspace/jobs/<task_id>`).
2. Read the contract. No `run:` → return a refusal, never a guess.
3. Spawn a **child process** that boots the app and drives Playwright. The
   customer's code never executes inside the kernel process.
4. The child gets a **scrubbed environment** — no `AGENT_CORP_*`, no operator
   key, no `/etc/agent-corp/secrets.env` path — a free port, and a hard timeout.
5. The app is killed on **every** exit path, including timeout and exception.

Image change: `playwright` plus `chromium-headless-shell` in
`control-plane/Dockerfile` (and `company-image/Dockerfile`, for docker-mode
companies, which is currently off). No screenshots are taken — headless shell is
enough for facts, and the model cannot see images.

`agentkernel/preview.py` must be added to `scripts/deploy_manifest.py` PAIRS or
CI's drift check fails.

## 6. The verdict

The child returns one JSON object. Three classes:

**`clean`** — every fact below passed.

**`broken`** — any of:
* the app did not start within the timeout;
* the entry URL did not answer 2xx/3xx, or navigation failed;
* an uncaught JavaScript exception (`page.on("pageerror")`);
* a console error that is **not** attributable to a failed request;
* a same-origin request failed or returned >= 400, and its body does not name an
  upstream cause (see below);
* the DOM is empty — zero text and zero element children in `<body>`.

**`external`** — nothing is broken, and the only failures are cross-origin, or a
same-origin failure whose **response body names an upstream host or an upstream
HTTP status**.

The last rule is the stock-dashboard rule, and it is deliberately narrow. A 5xx
with no explanation is the app's own fault and is `broken`. A 5xx whose body says
`HTTP 429` from a named host is the internet's fault and is `external`. Northwind
Labs' own guardrail already requires this of the deliverable — *"a data source
that cannot be reached is named in the deliverable, not hidden"* — so the
preview reads what the app was required to say.

A console message of the form "Failed to load resource" is **attributed to the
request it names** and is not counted twice. An uncaught exception is always
`broken`.

Facts collected, always: entry status and URL; every page error; every console
error; every failed request with its URL, origin and status; `document.title`;
the length of `document.body.innerText`; the element count in `<body>`.

## 7. The rework loop

**Preview repair is not a customer change request.** v2.2.394 refuses a request
that names several files, and a broken page often implicates several. It is the
kernel's own path:

1. The preview names the files it saw fail.
2. For each, find the piece that produced it (`changes._the_piece_that_produced`)
   and re-open **that piece only**, carrying the preview evidence as its
   rejection notes — the machinery QC rejections already use
   (`paths.the_rejection_of_a_piece`, `paths.failed_piece_is_still_owed`).
3. The agents rework, QC re-judges, the job re-delivers.
4. The preview runs again.

**Cap: 2 preview rounds.** When the cap is hit, the last delivery stands and the
preview failure is recorded on the job, visible in the UI. An `external` verdict
consumes no round and re-opens no piece — nothing was wrong with the project, so
there is nothing to go back to the drawing board for.

## 8. The button and the routes

* `POST /api/preview` on the company (`company-image/app/main.py`), body
  `{"task_id": "..."}`.
* `"preview"` added to `_COMPANY_PROXY_PATHS` in
  `control-plane/app/main.py:1501` so the dashboard reaches it through nginx.
* A **Preview** button beside the existing file link in `ChangesPanel.tsx` and
  `ThreadsView.tsx`. The existing action opens bytes and is renamed **open file**
  so the two cannot be confused.
* The button is disabled, with the reason, when the job declares no `run:`.

## 9. What is refused

* No `run:` declaration — refused by name.
* A `run:` outside the allowlist — refused by name, never attempted.
* A job whose folder is missing — refused.
* A preview while another preview is running on the same job — refused, so two
  browsers cannot fight over one port.

A refusal changes nothing: no piece is re-opened, no version moves, and it never
looks like a delivery.

## 10. Tests

`agentkernel/tests/test_v2395_the_preview_runs_the_delivered_project.py` — RED on
the old tree **on assertions, not imports** (new readers reached via `getattr`).
Coverage:

* a contract with no `run:` is refused, and the refusal names the reason;
* a `run:` outside the allowlist is refused and never spawns a process;
* the verdict classifier: an empty DOM is `broken`; an uncaught exception is
  `broken`; a cross-origin failure is `external`; a same-origin 5xx naming an
  upstream status is `external`; a same-origin 5xx with no cause is `broken`;
* a "Failed to load resource" console message is not counted twice;
* the child environment carries no `AGENT_CORP_*` variable;
* a `broken` verdict re-opens only the piece that produced the failing file;
* the cap stops the loop at 2 rounds and records the failure;
* an `external` verdict re-opens nothing and consumes no round;
* a refusal moves no version.

CI is the local command `C:\Python314\python.exe scripts\ci_run.py`. No
`.github/workflows/` is ever created.

## 11. Costs and risks

* **Image size.** `chromium-headless-shell` plus its system libraries adds
  roughly 400–600 MB. The control-plane image is 766 MB on the NAS today.
* **Deploy interrupts work.** A rebuild and redeploy stops in-flight model work.
  The meeting-cost-calculator job (`d37f5840`) is running as this is written.
* **Secret boundary.** Subprocess mode already runs customer code in the same
  container as the operator key; `endpoint.py` does this today. The preview does
  not widen that door, and the scrubbed child environment narrows it.
* **False `broken`.** A project that depends on a service this host cannot reach
  will read `external` only if its failure body names the upstream. Otherwise the
  agents get one round to find out, and the cap stops the loop.

## 12. Out of scope for v1

* Vision / screenshots judged by a model — the local model cannot see images.
* Non-web deliverables (`python main.py`, `node server.js`, `npm start`).
* Running the deliverable's own test suite — that is defect 2, still open.
* Docker-mode companies (`USE_DOCKER` is false on this stack).
* Automatic preview at delivery — decision 4 says the button is the trigger.
