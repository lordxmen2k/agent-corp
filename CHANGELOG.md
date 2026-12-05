# Changelog

The releases of agent-corp, newest first.

Every version below is a commit in this repository. The bracketed
number is the section of [`docs/specs/mvp-hardening.md`](docs/specs/mvp-hardening.md)
that tells the story of that release: the defect that caused it, the
fix, and the measurement that closed it. That spec is the long form;
this file is the index.

The version number counts **deliveries** (v2.2.100): a change that
ships nothing new is a fix, not a version.

## v2.2.129 -- v2.2.132 -- 2026-10-23

**The control plane's data is backed up, and the backup proves itself.**

- `scripts/backup_volume.py` builds a restorable archive of the control
  plane's data volume -- the SQLite database, `master.key` and every
  company workspace -- from inside the container, writes it atomically
  (a temporary name and one rename), and then VERIFIES what it wrote:
  the archive is re-read, hashed, the database is extracted and put
  through SQLite's integrity check, and the master key is checked for
  being a real Fernet key.
- `scripts/restore_volume.py` restores such an archive. It is a **dry
  run until `--apply` is given**, it refuses to overwrite existing data
  without `--force`, and it refuses to restore into a RUNNING control
  plane.
- `scripts/backup_self_test.py` exercises the whole round trip in a
  temp directory and never touches the live `/data`.

**The dashboard can serve HTTPS, and it still works without one.**

- `docker-compose.yml` publishes the dashboard on `${BIND_ADDR:-127.0.0.1}`
  -- the loopback default is unchanged, and exposing it is now a
  deliberate choice -- and mounts `./config/tls` read-only.
- `dashboard/nginx.conf` carries three server blocks: plain HTTP,
  a plain-HTTP redirect, and HTTPS. The entrypoint renders exactly one
  of them. The API key is injected on the HTTPS block too, because a
  dashboard that works over HTTP and 401s over HTTPS is the kind of
  difference nobody notices until the day TLS is switched on.
- `dashboard/entrypoint.sh` takes the HTTPS block out when there is no
  certificate. nginx refuses to start on a certificate that is not
  there, so "optional TLS" has to mean the block is REMOVED, not that
  the block is empty.

**The eval set covers a media deliverable.**

- `evals/briefs.json` grows from 28 briefs to 31: an image deliverable
  (`harborlight-wordmark`), a motion deliverable
  (`fennwick-motion-banner`) and a video deliverable
  (`saltcreek-teaser-package`). Image and video delivery are what the
  product sells, and until these three nothing in the set guarded them.
- The docs this repository never had: `README`-adjacent
  `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md` and
  `docs/runbook.md`.

## v2.2.133 -- 2026-10-24

**A worker that answers with prose has NOT done its piece.**

- The live spread stalled on the Kestrel scope proposal (task
  `c07df582`) and the job could neither finish nor fail. The Writer
  picked the assignment up, the model replied with TEXT at iteration
  **zero**, the turn ended, the piece stayed `running`, and nothing
  happened for forty minutes.
- The kernel already knew: the piece was running, it had no
  deliverable path, the worker called no `write_file`, and there was no
  file on disk. It said nothing. And the force-progress gate could not
  catch it -- that gate needs six iterations, and this turn ended at
  zero.
- Now it says so, in this order: the model is corrected **inside its
  own turn** (capped at two corrections -- a correction the model
  ignores twice is a loop); the piece is **re-dispatched** with a fresh
  assignment (capped at two, counted **on the piece**, because the piece
  is what is being asked again and the agent is recreated per turn); and
  when that cap is reached the piece is **FAILED** with a reason and the
  COO is told that a new plan is needed. A failed piece is a piece the
  COO re-plans; a piece that is `running` for ever is a job that never
  finishes.
- `agentkernel/tests/test_v2133_piece_owes_work.py`: 7 tests, **3 fail
  on the old code**, on the assertions and not on an import.

**A dependency edge follows a revision.**

- When the QC rejected a piece, the replacement had a **new id** and the
  dependent still pointed at the old one -- so the dependent waited for
  ever and the job could not ship. The mirror case was worse: a
  dependent that had already integrated the rejected copy stayed
  `passed`, and the job shipped an artifact nobody had reviewed.
- The edge is now redirected onto the replacement, and the stale
  dependents are invalidated back to `BLOCKED`, transitively. The stale
  set is computed from the **original** graph, before the redirect.
- `agentkernel/tests/test_v2133_dependents_follow_the_revision.py`: 6
  tests.

**Four substrate primitives: a question you can answer, a job you can
come back to, a call you can see.**

- **Typed interrupts** (`agentkernel/interrupts.py`). A job stops at a
  named point and asks a **typed** question -- a string, a number, a
  boolean or a choice. The answer is validated against the declared
  type, recorded durably *before* it is handed back to the agent that
  asked, and the job carries the marker, so "is this job waiting on a
  human, and on what?" has one answer that survives a restart. The
  first real raise point is the **revision cap**: when the QC has sent
  a piece back three times the job needs a *decision*, and a decision
  has options -- retry with the QC's notes, ship it as it is, cut the
  scope, or cancel the job.
- **Rewindable checkpoints** (`agentkernel/rewind.py`). A job can be
  put back to a named moment and re-run with new input. The present
  state is checkpointed first, so nothing is destroyed silently; a
  rewind goes backwards; a live job is not rewound; and the restore is
  atomic -- the files are staged, a journal is written, and they are
  renamed in, so a crash leaves the job wholly old or wholly new. The
  kernel checkpoints at the two moments worth having: **when the QC
  rules** and **when the job ships**.
- **Per-call tracing and token streaming** (`agentkernel/tracing.py`).
  One span per model call and one per tool call: the model, the
  duration, the token counts and the error -- and deliberately **not**
  the prompt and **not** the answer, because a trace that carries the
  customer's words is a trace that leaks them. The live view shows the
  text arriving instead of a spinner.
- The operator's side of all three is the control plane
  (`/api/v2/threads/{id}/interrupts`, `/checkpoints`, `/rewind`,
  `/trace`, `/stream`), and every one of them is **scoped**: another
  customer's job is a **404, never a 403**.

**The eval set is a BENCHMARK, not a floor check.**

- `evals/briefs.json` now carries **36 briefs, and every one of them
  can fail**. Each brief ships with its own reference deliverable and
  its own *defect* -- the realistic mistake a competent-but-imperfect
  deliverable makes -- and `scripts/eval_benchmark.py` scores both.
- The measurement: **36/36 satisfiable** (the reference is full marks),
  **36/36 able to fail** (the defect does not pass), **0 floor
  checks**, and the broken-score spread is **0.275** (min 0.675, max
  0.950).
- That is the difference the old 20-brief set could not express: 19 of
  20 briefs scored 1.000, which says a deliverable is not terrible and
  nothing else. It cannot tell a good deliverable from a great one, and
  it cannot validate a quality predictor.

**The instrument found a real defect.** The spread ran against the
**deployed** product, it stalled, and the stall was a kernel bug -- a
job that could neither finish nor fail. That is what an instrument is
for.

## v2.2.134 -- 2026-10-24

**A tool name with the provider's PREFIX is still the tool.**

- Found on the deployed product, in the live Kestrel job. The model
  asked for the right tool, with the right arguments, and the kernel
  refused it:
  `tool functions.send_message blocked for role Writer: not in
  available set`.
- `functions.update_task` is the **legacy OpenAI spelling**. Some
  providers hand the name over that way, and a model imitating one
  does it too. The kernel matched the name against the tool set
  **exactly**, so the decorated name matched nothing and the call was
  refused. In the live job **every** tool call from that Writer was
  refused -- five `functions.send_message` and two
  `functions.update_task` -- so the piece could not progress.
- The name is now normalized **once**, wherever a provider hands one
  over (`model_client._tool_name`), and the agent matches the TOOL, not
  the spelling. A known namespace (`functions.`, `tools.`,
  `function:`) is stripped; an unknown one is left alone, because a
  tool called `my.tool` keeps its name.
- `agentkernel/tests/test_v2134_tool_name_prefix.py`: 3 tests, **2 fail
  on the old code**, and the captured log reproduces the live refusal
  exactly.

**And the rest of the v2.2.133 delivery, measured on the product.**

- The old stalled Kestrel job (task `c07df582`) is **delivered**. Its
  piece passed, and the file CHANGED: the QC-rejected 1368 bytes
  (sha256 `0c9012bd…`) were replaced by 2438 bytes
  (sha256 `3f526b9b…`), and the QC's specific complaint -- that the
  proposal "blends the two readings instead of choosing one" -- was
  fixed.
- The v2.2.133 correction fired **live**, on the new build: `piece not
  done: Writer answered with prose on piece 1a3d0001 -- correcting it
  (correction 1/2)`. The kernel caught a worker that produced nothing
  and said so, in the model's own context, while the model was still
  in the turn.
- The eval set is a benchmark: 36 briefs, **36/36 satisfiable**, **36/36
  able to fail**, **0 floor checks**, broken-score spread 0.275.

## v2.2.135 -- 2026-10-24

**THE REVIEWER GETS THE FILE THE CONTRACT PINNED.**

- The QC has no `read_file` any more: the kernel attaches the text of
  the deliverable to the request, so the reviewer cannot loop on a file
  it cannot read. But the content was only attached if the path the
  **worker** reported resolved to a file.
- When it did not -- the worker wrote `"UNKNOWN -- not supplied in the
  QC request body"`, or a path with a typo, or a path from another job
  -- the QC was handed **nothing**, and the only verdict available was
  "there is nothing here to review". The file IS on disk: the contract
  pinned it.
- The live measurement: **11 of 185 pieces** failed with "no
  `deliverable_content` was supplied", and two of them had no usable
  path at all.
- The kernel now falls back to the **declared** path of the piece,
  rewrites the request to name it, and records the correction in the
  request so nobody can tell later that the worker reported the wrong
  path. The reviewer then judges the file the contract asked for, and
  the verdict records the path the file really is at.
- The guards: a path that resolves is left alone, content the worker
  already supplied is not overwritten, and **a file that does not
  exist is not invented** -- the reviewer must never judge a fiction.
- `agentkernel/tests/test_v2135_qc_request_path.py`: 5 tests, **2 fail
  on the old code**.

**And the measurement that motivated it, from the live spread.**

The re-run spread on the fixed build: **kestrel-scope-proposal scored
1.000 and is DONE**, against **0.000** ("working:ceo_review") on the
previous build. The same brief, the same rubric, the same product --
the difference is the kernel.

## v2.2.137 -- 2026-10-24

**THE KERNEL HAD TWO ANSWERS TO WHERE THE COMPANY LIVES.**

Found on the deployed product, during the final eval spread: the kernel
kept a SECOND, hard-coded copy of the company's data root --
`Path(f"/tmp/agent-corp-data/{company_id}")` -- written into the
source in four places. In the deployed product the company's own
subprocess runs with `AGENT_CORP_DATA=/data/companies`, so the real
company folder is `/data/companies/companies/<company_id>`; the
hard-coded copy pointed at a folder that holds nothing.

- **The guardrails never reached any agent.** The COMPANY CONTEXT
  (`company.json` -- the company's name and its guardrails) was read
  from the hard-coded path, so `_company_from_agent` returned `{}` and
  every agent ran with an EMPTY company context. The guardrail
  `"don't fabricate file paths or URLs"` was in no agent's prompt.
- **The CFO fabricated seven file paths** -- `state.json`,
  `messages.json`, `inbox.json`, `jobs/index.json`, `ledger.json`,
  `memory/CFO.md`, `tasks.ndjson` -- none of which exists -- and the
  kernel answered each one with the path it had tried LAST: the
  hard-coded one. Seven confident-looking messages naming a folder that
  does not exist, then `v3 stuck-on-errors: 4 consecutive error
  results`, twice on the same job.
- **ONE resolver.** `agentkernel/agentkernel/paths.py` gains
  `paths.resolve_company_root(company_id)` -- the company folder that
  actually HOLDS company files (it has a `company.json`, a `workspace`
  or a `tasks.json`) -- and `paths.company_root_candidates(company_id)`,
  every real layout, best first. There is no second copy of the list
  anywhere else in the kernel.
- **Three sites in `agent.py`** now resolve the company root through it:
  the role state written for crash recovery, the on-disk `meter.json`,
  and the company context.
- **The `tools.py` sweep**: the company root is resolved everywhere,
  and the "file not found" answer is now HONEST -- it lists every place
  it LOOKED (`looked_in`), lists what IS really there (`available`) and
  says which workspace it looked in (`note`). One honest correction
  instead of seven wasted calls.
- **The regression tests**:
  `agentkernel/tests/test_v2137_one_data_root.py` (the resolver, the
  candidate list, the trap that a legacy folder which merely EXISTS must
  not be trusted, and the rule that the source may not hard-code the
  data root), `agentkernel/tests/test_v2137_agent_company_context.py`
  (the company context, the on-disk meter and the role state) and
  `agentkernel/tests/test_v2137_read_file_not_found.py` (the miss must
  not teach the model a path that is not there).
- The story, the rule and the measurement: [10.140].

**AND THE COMPANY HAD NO EDGE.**

The same hour, the same file: the kernel knew where the company lived
but not where it ENDED. The containment rule (v2.2.90) refused an
ABSOLUTE path outside the company -- and a RELATIVE path with `..`
walked straight out of it, because `base / rel` does not stop at
`base`. Proven on the disk, through the real tools:

```
read_file("../../OUTSIDE/secret.txt")
  -> {'path': '.../companies/co-x/../../OUTSIDE/secret.txt',
      'content': 'THE API KEY'}
write_file("../../OUTSIDE/escaped.txt")   -> ok
```

In the deployed product that is `/etc/agent-corp/secrets.env`, four
`..` away, readable by any worker holding the `read_file` tool.

- A relative path that climbs out of the company is now REFUSED, by
  name, on the read side AND the write side. The check is textual (the
  file may not exist yet, and `Path.resolve()` follows symlinks), and
  it measures against the company the worker is actually in -- the same
  folder the reader and the writer use, so the three of them cannot
  disagree about where "inside" is.
- A `..` that stays INSIDE the company is still allowed. The rule is
  about the boundary, not about the punctuation.
- `agentkernel/tests/test_v2137_containment.py` proves it on the disk:
  the normalizers refuse a climbing path, `read_file` returns no
  content for a file outside the company, and `write_file` leaves
  nothing outside it.
- The story, the rule and the measurement: [10.141], [11.11].

## v2.2.138 -- 2026-10-24

**A DELIVERABLE THAT HAS NOT BEEN WRITTEN MUST BE WRITTEN, NOT READ.**

Found live, on the deployed product, by counting in the log during the
final eval spread on the v2.2.137 build:

```
read_file calls:         11   (hit 4, missed 7 = 64% missed)
'stuck-on-errors' waits:  1
the paths asked for MORE THAN ONCE:
    4 x  jobs/cee389fa-.../kestrel-scope-proposal.md
model calls spent re-asking for a path that is not there: 3
```

The pattern is ordinary model behaviour, and it is not a model bug: a
worker told to PRODUCE a file checks whether the file is there first.
It is not there -- because the work has not been done yet. And
"file not found", with a listing of what else is in the workspace,
reads like *that file is somewhere else*, so the model asks again.
Four times. Then the kernel's own stuck-on-errors guard ends the
turn -- the guard that exists to stop a stuck agent becomes the thing
that stopped it.

- A miss inside the worker's OWN job folder now returns
  `not_written_yet: true` and a note that says WRITE it, naming the
  exact `write_file` call to make. It does NOT say "read one of the
  entries in available instead" -- there is nothing there to read: the
  work has not been done.
- A REPEATED miss escalates, in both cases: in the job folder, "you
  have asked for this N times and it is still not there -- stop
  reading it and write it"; elsewhere, "you have asked for this N
  times... do not ask for it again -- act on one of the entries
  above". The same answer four times is not an answer.
- A miss outside the job folder keeps the v2.2.137 answer unchanged.
  It is the right answer there: what is really there, and where the
  workspace root is.
- `agentkernel/tests/test_v2138_missing_deliverable.py` -- 4 of its 7
  tests fail on v2.2.137.
- The story, the rule and the measurement: [10.142], [11.12].

## v2.2.139 -- 2026-10-24

**A PLAN THAT DID NOT GO THROUGH MUST NOT LEAVE THE JOB ORPHANED.**

Found live, on the deployed product, during the final eval spread. The
Kestrel job `c0646a8d` died with no pieces and no deliverable, and the
auto-deliver watchdog logged, every fifteen seconds, for the rest of
the job's life:

```
auto-deliver: task c0646a8d (Write the scope proposal for K) --
no subtasks and no workspace files; skipping
```

The watchdog was right: there was nothing to ship. The job was dead.

From the log, the cause:

```
stuck detection: COO called the same tool 3x in a row: submit_plan
tool_call submit_plan -> {"error": "submit_plan requires non-empty 'subtasks' list"}
```

The CEO had delegated "plan and dispatch this job" to the COO. The COO
called `submit_plan` three times with no subtasks; every call errored;
the stuck detector ended the turn -- correctly, the model was looping
on a failing tool -- and then NOTHING re-planned the job.

Why the kernel did not notice: the force-progress gate answers "has
this agent been going round in circles?", and it counts ITERATIONS. The
planner had two. The gate needs six. **The gate was watching for a
loop while the job was dying of an exception.**

- A `submit_plan` that FAILS now sets a per-turn flag and counts
  `submit_plan_failed` -- a REGISTERED counter (the v2.2.54 lesson:
  an unregistered counter is dropped on every restart, and the house
  test that checks exactly that caught it again on the way in).
- The force-progress gate fires on that flag without waiting for six
  iterations, and the kernel submits the job's DEFAULT plan: one
  piece, the role the spec names, the file the brief DECLARED. The
  default plan is not fabricated content -- it is the kernel
  dispatching the work to a role, with the declared output path. The
  work is still written by a worker and still judged by the QC.
- The rescue is charged to the JOB, so the job's takeover budget still
  bounds it: one rescue, not one per turn.
- `agentkernel/tests/test_v2139_failed_plan.py` -- 3 of its 4 tests
  fail on v2.2.138.
- The story, the rule and the measurement: [10.143], [11.13].

## v2.2.141 -- 2026-10-24

**THE KERNEL OWNS THE RETRY POLICY, AND A DEAD KEY IS FLAGGED, NOT FORCED.**

The OpenAI key depleted mid-job: the Writer's chain (`[gpt-4o,
MiniMax-M3]`) answered 1,835 gpt-4o calls and then every call was a 429,
and the spread was measuring the result of a dead credential. v2.2.140
removed that key from the company. This version is the other half of
that story: **the kernel would not have spent the money in the first
place.**

Two defects, and they are different things.

- **The retry policy was not the kernel's.** The provider SDKs retry by
  themselves -- the OpenAI SDK's default is `max_retries=2`, Anthropic's
  is the same -- and the kernel *also* retries, on `AGENT_CALL_RETRIES`
  (default 4). One kernel attempt could put three requests on the wire;
  four attempts could put twelve, all against a credential the provider
  had already refused. The SDK cannot read the error. Only the kernel
  can. Every SDK client is now built with `max_retries=0`.
- **A refusal of the CREDENTIAL was indistinguishable from a blip.** The
  transient test was a list of substrings in the agent loop (`"429"`,
  `"500"`, `"rate"`, ...). It had no way to say "the key is dead", so a
  401, a 403 and an out-of-quota 429 were retried until the cap.
- **One classifier.** `model_client.classify_provider_error(exc)` returns
  `"dead_key"`, `"transient"` or `"permanent"`, from the HTTP status, the
  provider's own error code and the message. The list lives in ONE place
  now, so the model client and the agent loop cannot disagree about what
  a provider error means.
- **A dead key is never retried.** The turn ends, the owner is told, and
  the money stops.
- **The provider is blocked, not the model.** A key belongs to a
  provider, and one provider's models share it, so the whole provider is
  BLOCKED for a cooldown (`AGENT_DEAD_KEY_COOLDOWN`, default 300 s): the
  next job puts NO request on the wire at all, and the chain moves on to
  the next entry. After the cooldown one probe is allowed through, so a
  fixed key recovers without restarting the company.
- **One outage, one page.** The bus counter `provider_dead_key` and one
  `PING_USER` to the owner, naming the provider and the fix. The report
  is claimed from the registry, so it happens once per outage -- not once
  per agent, per job, per turn. `redact_secrets()` blanks anything that
  looks like a credential out of the error body before it reaches a log
  or an operator.
- **The company now runs on MiniMax only, so a false reading would
  block everything.** That is why a plain rate limit is still transient
  and is still retried, and the cooldown bounds the damage if the
  reading is ever wrong.
- `agentkernel/tests/test_v2141_dead_key.py` -- **30 checks, 27 of them
  fail on v2.2.140.** The fault is injected at the HTTP transport, so
  the real SDK, the real model client and the real agent loop all run.
  The SDK's own retry is deliberately left ON in that file: if a request
  reaches the wire twice, the test fails.
- The story, the rule and the measurement: [10.145], [11.14].

## v2.2.142 -- 2026-10-24

**A SET HAS NO SINGLE FILE FOR AN OUT-OF-SET WRITE TO LAND ON.**

The Northgate Freight job scored 0.000 in the spread -- "the job did
not ship before the 2400s timeout". The score says nothing; the
message log says everything: **169 refusals in twelve minutes**, seven
scratch filenames, and a job that escalated to the owner and shipped
nothing. The deliverable was a SET of two files, and the roles asked
each other for copies and notes.

- **The redirect was written for ONE file and kept working for a set of
  N.** v2.2.58 says that anything outside the declared set "still lands
  on the pinned path". With a set there is no single file for it to
  land on -- the worker's content for a scratch file landed on the
  migration guide's bytes -- and then the set-incomplete guard refused
  the write, naming a DIFFERENT action than the one the worker asked
  for. The worker could not converge.
- **The redirect could corrupt the deliverable.** When the deliverable
  was not on disk yet, the scratch CONTENT became the deliverable, and
  the missing-file check then said the guide was done. When the set was
  complete and a later turn wrote a scratch file, it OVERWROTE the
  finished deliverable. Both are now regression tests.
- **A SET deliverable never redirects an out-of-set write onto a
  declared file.** The v2.2.13 redirect stays for a SINGLE-file
  deliverable, where a guessed name really is the same file.
- **The out-of-set write is REFUSED, and the refusal names the action
  the worker asked for**: what happened to the file (NOT written, and
  NOT changed if it was there), what the deliverable actually is (its
  declared files), and the ONE file the worker still owes -- from the
  same ONE builder the bus uses. When the set is complete, the action
  is "hand it over".
- **The job folder IS the deliverable.** The archive the customer
  downloads is built from it, so every file in it ships; a file that is
  not one of the deliverable's own files has no business being there.
- **Only a file that IS on disk is called "already on disk"** -- a
  refusal must not contain two false claims.
- **The Copywriter gets `read_file`.** It was the only worker role
  without one, and the company's own "Writer" bot serves that role --
  the SAME bot has `read_file` when it acts as "Writer". The capability
  was lost by the ROLE NAME, not by the bot. Live cost: the Copywriter
  could not read the deliverable it was asked to produce, so it asked a
  colleague to paste the files into a message, and the paste came back
  cut off mid-sentence.
- `agentkernel/tests/test_v2142_out_of_set_write.py` -- **13 checks, 6
  of them fail on v2.2.141**, including both corruption witnesses. The
  old cases are proved on both trees: each declared file of a set is
  still written at its own path, and a single-file deliverable still
  takes the redirect.
- The story, the rule and the measurement: [10.146], [11.15].

## v2.2.143 -- 2026-10-24

**A PAYMENT REFUSAL IS A DEAD KEY, IN THE PROVIDER'S OWN WORDS.**

Found live on the deployed product while the final spread was running.
The MiniMax account answered HTTP 402 with `{"error": {"type":
"insufficient_balance_error", "message": "The Token Plan usage limit
has been reached. To avoid interruption, please upgrade your plan or
buy credits and turn on auto consumption. (2067)"}}`.

v2.2.141 reads a refusal of the CREDENTIAL as a dead key -- 401, 403,
out of quota -- so the owner is paged once per outage and the provider
is blocked. The classifier did not hear this one:

- **402 was not in `DEAD_KEY_STATUS`** (401 and 403 only), so the
  status fell through to the "not retryable" rule;
- **the provider's code is `insufficient_balance_error`** -- the
  underscore form -- and the list held `insufficient balance`, with a
  space;
- **its sentence was in no list at all**.

So the answer was **"permanent"**. The turn ended -- right, an
exhausted account must not be hammered -- but the provider was **not
blocked** and the owner was **not told**, so every job after it made
the same doomed call and nobody knew why. Meanwhile the network path
to `api.minimax.io` was degraded (a 21-second handshake), so each
attempt left a half-open connection behind: 780+ sockets in SYN_SENT,
3000+ bound sockets in Docker's backend, and the host out of socket
buffer space (`WinError 10055`) -- which is what made the CI fail with
fourteen unrelated failures and a hang.

- **402 joins 401 and 403 in `DEAD_KEY_STATUS`** -- Payment Required
  says the same thing: this credential cannot pay.
- **The provider's own code and sentences join the lists** --
  `insufficient_balance`, "token plan usage limit", "upgrade your
  plan", "buy credits", "auto consumption".
- **Every one of those is about PAYMENT.** A rate limit says "requests
  per min" and stays **transient**, because the company runs on ONE
  provider and a false dead-key reading would block the whole company.
- `agentkernel/tests/test_v2143_payment_refusal.py` -- **13 checks, 8
  of them fail on v2.2.142**: the provider's wording, the status
  alone, the code alone, the message alone, the owner not being told,
  the outage not being counted, the owner told twice, and the second
  job putting another request on the wire for an account with no
  balance. The five that pass on both trees are the old cases (a rate
  limit is still transient and still retried, a 500 is still
  transient, a 400 is still permanent, an exhausted quota is still a
  dead key) plus "one request", which passed before too -- what the
  old tree did NOT do was stop the next job from calling, page the
  owner, or count the outage.
- The story, the rule and the measurement: [10.147].

## v2.2.144 -- 2026-10-24

**A JOB WHOSE CREDENTIAL IS REFUSED MUST END.**

The same live incident as v2.2.143, one layer down. v2.2.143 stopped
the requests and started the flag; the JOB still sat in "submitted" for
ever.

The CEO auto-failed the REQUEST -- a message to the owner -- and never
touched the TASK. So the customer saw a job that never ended, the
submitted-task wake-up watchdog re-asked every 90 seconds (the job was
being FORCED long after the provider was blocked), and the eval waited
the whole 2400 s timeout for every brief: five briefs, three and a
third hours, for five zeros that were already known.

- **The kernel fails the JOB** when the turn ends because the
  credential was refused, with the reason in a NOTE -- and a note, not
  only a history entry, because the control plane reads the task's
  notes for the `failure_reason` it shows on the dashboard.
- **The control plane already knew how to show it**: "failed" is in its
  legacy-state map, so a failed task is a failed job on the dashboard
  and a TERMINAL state for the eval -- which is what makes a brief end
  instead of waiting out the clock.
- **The trade-off, stated plainly**: the provider stays blocked for the
  cooldown (300 s), so a key fixed inside that window needs the job
  re-dispatched. A job that never ends and never delivers costs the
  customer more than one that ends with a reason they can act on.
- `agentkernel/tests/test_v2144_dead_provider_ends_the_job.py` -- **8
  checks, 3 of them fail on v2.2.143** (the job fails, the job says why,
  the death is counted). The five that pass on both trees are the old
  cases: a rate limit does NOT end the job, a 500 does not, a healthy
  call does not, and a job that already shipped is not failed again by a
  late refusal.
- The story and the rule: [10.148].

## v2.2.145 -- 2026-10-24

**A PERIODIC LIMIT PARKS THE JOB; A DEAD KEY ENDS IT.**

v2.2.143 and v2.2.144 were both about the same refusal -- MiniMax's HTTP
402 -- and both were right about the wire and wrong about the JOB. v2.2.144
filed "the plan window is exhausted" under "the credential was refused",
and a window that resets does not deserve the same fate as a key that
does not.

The owner's rule: "some providers have daily weekly and monthly limits so
when requests are made if an api key comes back on its own then it should
be fine to keep going keep that in mind."

- **The refusals are split.** `DEAD_KEY_STATUS` is `{401, 403}` again and
  402 moved to the new `PERIODIC_LIMIT_STATUS`; the classifier now returns
  a third verdict, `periodic`, for a payment refusal, an exhausted quota
  and an exhausted credit balance. A plain rate limit is still
  `transient` -- the company runs on one provider, and a busy minute must
  not park the whole company.
- **A periodic refusal PARKS the job** (`TaskState.PARKED`): not terminal,
  visible, and it says what it is waiting for. A refused key still ENDS
  the job (v2.2.144).
- **A parked job says what it is.** It is not `awaiting_user_approval` --
  nobody has to decide anything, and the customer cannot act on a
  provider's plan window. The control plane maps it to its own thread
  state, the dashboard renders "Parked -- waiting on the provider's plan
  window, it resumes by itself", and the release button is NOT offered:
  releasing it would ship a job with no deliverable. The API refuses it
  with a 409 too.
- **A parked job is BOUNDED.** The marker rides on the JOB
  (`parked_provider`, `parked_reason`, `parked_at`), so a company that
  restarts mid-outage still knows which provider to wait for. The
  company's watchdog resumes the job when the provider really answers --
  not on a timer, because a timer is not evidence -- and ends it at its
  deadline if the limit outlasts the work.
- **A periodic limit gets its own cooldown** (`AGENT_PERIODIC_LIMIT_COOLDOWN`,
  3600 s by default) because a window that resets daily cannot be probed
  every five minutes. While the provider is blocked, no request goes on
  the wire.
- `agentkernel/tests/test_v2145_periodic_limit.py` -- **13 of 21 checks
  fail on v2.2.144**; the 8 that pass on both trees are the old cases (a
  rate limit is still transient and still retried, a 500 is still
  transient, a healthy call changes nothing, a refused key still ends the
  job, one page per outage, no second request against a refused
  account).
- `company-image/tests/test_v2145_parked_resume.py` -- **4 checks, all 4
  fail on v2.2.144**: the old company had no way to park a job at all.
- `control-plane/tests/test_v2145_parked_state.py` -- **3 of 5 fail on
  v2.2.144**: without the mapping a parked job was reported as
  `working:sales_review`.
- The story and the rule: [10.149].

## v2.2.146 -- 2026-10-25

**A SENTENCE IS NOT A FILE NAME, AND AN ASK IS CAPPED.**

Found by the stress run, and the worst defect in the set so far,
because it does not fail loudly -- it fails slowly.

The Tico Coffee brew calculator (task `1ae2a1bb`) was a SET of three
files. The Programmer wrote all three -- 14,310 bytes of real code on
disk -- and the job still burned its whole budget and shipped nothing.
The job's own message log says why: the kernel sent the worker **233**
asks, **229** of them the same one, and the file it named was

  jobs/<id>/index.html and jobs/<id>/app.js (plus a work report at
  work/<id>/app-build.md). The page must open and work by
  double-clicking index.html from disk (file://)

-- a SENTENCE. No write can produce a file with that name, so the ask
could never be satisfied.

Where it came from: the Programmer's subtask carried no file contract
of its own, so the contract was parsed out of the COO's requirements
sentence, and the parser split that sentence on commas. Five prose
fragments ("with no build step", "no network calls", ...) became the
deliverable's file list, and because the subtask's GUESSED contract won,
the parent's real contract was never asked.

- **A declared file must LOOK like a file**: no whitespace in it, and
  it carries an extension. Prose in a declaration line is prose. The
  rule was chosen against the corpus -- the eval set declares 29 files
  across 36 briefs and not one has a space in it or lacks an extension.
  The trade-off, stated: a file name with a space must be declared in
  the structured `deliverable_spec`, where the name is data.
- **The ask is capped, and the cap is PER FILE.** Three asks for a file
  and the kernel moves on to the next missing file; when every missing
  file has been asked for too often it stops, says so, and fails the
  PIECE so the COO can re-plan. The cap counts files and not asks,
  because a five-file set needs one ask per file -- a cap on the asks
  would fail every legitimate multi-file deliverable. The counter
  lives on the JOB: a cap that resets each turn is not a cap.
- `agentkernel/tests/test_v2146_sentence_is_not_a_file.py` -- **6 of 12
  checks fail on v2.2.145**. The six that pass on both trees are the
  old cases: a proper declaration still parses, the contract block
  still parses, the `contains:` list (which holds things, not files) is
  untouched, the whole eval corpus still declares exactly the files its
  rubrics name, a complete set is still handed over, and the ask still
  names the missing file by path.
- The story and the rule: [10.150].

## v2.2.147 -- 2026-10-25

**ONE PUBLISHER, ONE CAP -- AND THE CAP HAS TO BE ON THE MESSAGE THAT
REACHES THE WORKER.**

Found by the stress run, and it is a correction of the last version
rather than a new defect: **v2.2.146 capped the wrong copy of the
message.**

There were **two** publishers of the "which file is owed" ask: the
agent's force-progress gate, and the bus's `request_incomplete_set`.
v2.2.146 capped the agent's. The bus's copy had only `MAX_SET_ASKS` -- a
per-subtask counter held **in memory** on the bus instance -- and the bus
is recreated, so the counter reset.

The live proof is the same job's own message log, read again after the
fix shipped (task `1ae2a1bb`): **1,311** asks, **1,311** of them the
same one, every one of them from the bus, across **48 rounds** of the
worker's time, for one file whose name was a sentence. `MAX_SET_ASKS` is
5. The v2.2.146 run stopped because the worker finally wrote the file --
**not** because the cap stopped the ask.

And the live job on the fixed build shows the same fact from the other
side: the roast calculator got **five** set asks for two files -- **two
from the bus and three from the agent** -- so the worker was told one
instruction five times.

- **The bus is the ONE publisher.** The agent's force-progress gate
  delegates to it instead of publishing its own copy. The worker is told
  one thing, once.
- **One counter, on the JOB** -- `agentkernel/set_nudges.py` is the only
  reader and the only writer. Durable: a cap that lives in a process is
  a pause, and this one paused 48 times.
- **Counted per FILE, per ROUND.** The turn is the unit of work: the
  live job got five messages in three rounds, so counting messages
  charged the worker twice for one instruction. The round id is minted
  by the agent at the start of each turn and travels with the ask, so
  the second publisher in that round is recognised as the same ask.
- The round is also the SAFER unit, measured on the two live deliveries:
  the roast calculator's `app.js` was asked for in **2 rounds** and the
  drip-arcade game's `game.js` in **2 rounds**, while the runaway needed
  **48** for one file. So the round-counted cap of three is looser than
  the message-counted cap of three for every delivery that worked, and
  it cuts the runaway from 1,311 asks to three.
- **Unchanged:** the cap is still per FILE -- a five-file set still gets
  one ask per file -- and when every missing file has been asked for too
  often the kernel still stops, says so, and fails the PIECE so the COO
  re-plans.
- `agentkernel/tests/test_v2147_one_publisher_one_cap.py` -- **6 of 9
  checks fail on v2.2.146**. The three that pass on both trees are the
  old cases: a complete set is still handed over, the agent's gate still
  sends its ask, and the counter is still on the job.
- The story and the rule: [10.151].

## v2.2.148 -- 2026-10-25

**A PIECE IS ASKED FOR THE FILES IT OWNS.**

Found by the stress run, on the Grayling Market settlement brief (task
`996994e8`).

The CEO split the job into three pieces -- the Programmer writes the CSV,
the Report Writer drafts the memo, the Integrator writes the final memo --
and the deliverable contract names two files. The Programmer wrote the
CSV, the file it was asked for, and the set-completion gate told it:

    Your deliverable is a SET of 2 files and it is NOT finished. Still
    missing: jobs/996994e8-.../grayling-settlement-memo.md

That memo is the **Integrator's** file: it is written two pieces later,
by a piece that was **blocked** waiting for the Programmer's CSV, and it
is written from that CSV by a different role. The Programmer's spec did
carry the shared brief, so the piece could see that the deliverable was a
set of two files -- but its **assignment** and its **requirements** named
one.

So the ask was a **cycle**: the kernel asked the Programmer for a file
whose only producer was waiting on the Programmer. Asked three times,
the Programmer's piece was **failed** for not producing it -- and the two
pieces that depended on it sat blocked while the job sat `in_progress`.
The CEO re-planned and the job shipped, but it cost a piece failure, a
re-plan, and about ten minutes of the customer's job.

The house rule is "every subtask gets a UNIQUE output_path" (`prompts.py`):
a job split into pieces is a **pipeline**, and each piece produces
**one** file. The gate compared the **job's** declared set against the
job folder, so every piece was answerable for every file in the
deliverable.

And the product already knew better somewhere else. v2.2.74's
`_delivers_the_whole_set` says the whole-set checks belong to the piece
the plan marked `final`. The **QC** used that rule; the **gate** did not
-- so the two halves of the product could not agree about the same
deliverable.

- **One rule, used by both.** The gate now asks
  `_delivers_the_whole_set` the same question the QC asks. The piece
  that ships the set owns all of it; every other piece owns the declared
  files that no other live piece owns (their `output_path`).
- **A piece that was superseded or failed owns nothing**, so its file is
  nobody's and a piece that can still produce it is asked for it.
- **The job-level contract is untouched**: the customer still gets the
  whole set, and the job-level check -- every piece's own file on disk,
  plus the brief's file contract -- is still what says the job is
  finished.
- **Unchanged:** a job that is not split is not split. One piece, three
  declared files, and the piece that wrote `index.html` is still told
  that `app.js` is missing. That is the Verdem case, and it is what the
  set-completion gate was built for.
- `agentkernel/tests/test_v2148_piece_owns_its_files.py` -- **6 of 12
  checks fail on v2.2.147**. The six that pass on both trees are the old
  cases: the missing file is still named, the ask still reaches the
  worker, a complete set is still not asked about, and the piece that
  ships the set still owns the whole of it.
- The story and the rule: [10.152].

**And the eval set stops failing a deliverable that did the work.** The
stress run's two failures were the rubric's, not the product's. Both are
fixed, and both fixes are measured against the same live deliverables:

- `sablewood-logo-suite` required an exact mix of SVG elements (`<rect`
  twice, `<circle` once, `<text` twice) that the brief never mentioned.
  A corpus sweep of all 36 briefs proved it was the only brief in the
  set with an unstated structural requirement. The rubric now asks for
  what the brief says -- the right canvas, both inks, live text, and at
  least three shapes -- and the brief says so.
- `grayling-settlement-reconciliation` required a TOTAL row of
  `TOTAL,,148210,,739,147471` -- an empty merchant id and an empty fee
  rate -- while the assignment the worker was actually given said
  `merchant_id = "-"` and `fee_bps = 50`. The deliverable was
  **arithmetically perfect** (148210 gross, 739 fee, 147471 net, with the
  per-row floored fee summing to 739 rather than the month-level 740) and
  was failed for two cosmetic mismatches. The rubric now pins the
  **arithmetic** and accepts either spelling of the fee rate.
- Measured on the same v2.2.146 deliverables, the fixed rubric scores
  grayling **1.000** and sablewood **0.700**. The sablewood failure is
  now the one requirement the brief states outright -- "the minimum size
  the mark may be used at" -- and the deliverable paraphrased it.


## v2.2.149 -- 2026-10-25

**THE REVIEWER SEES ONE SNAPSHOT, BUILT IN ONE PLACE.**

Found by the stress run, on the drip-arcade brief (task `d643bb76`).

The piece was handed over **twice**. The auto hand-over sent the
reviewer the manifest, the package and all three files -- `game.js`,
`index.html`, `styles.css` -- with no package problems. Then the **stall
recovery** sent a second request that carried:

    manifest   : 0 file(s) []
    content len: 1610            <- index.html
    other files: None

So the reviewer was asked to judge a three-file deliverable and was given
one file and no file list. v2.2.55's rule -- "the reviewer must see the
WHOLE deliverable" -- broken on one path.

And the manifest it did get described the package as it was at the
hand-over, nine minutes before the worker's last write, so the reviewer
saw a file list that did not describe the files it was judging. It
failed the piece over a **stale archive** and told the worker to rebuild
it -- and rebuilding the archive is the **KERNEL's** job (it does it
again when the job ships, so the customer never gets stale bytes). The
revision piece's own note reads "Packaging defect fixed and verified:
deliverable.zip (rebuilt with the kernel packer, written last)".

**The honest part: the job shipped, and the deliverable scored 1.000.**
The product recovered -- the reviewer failed the piece, the COO
re-planned, the revision rebuilt the archive, the customer got a good
deliverable. It cost a revision cycle, a wasted round trip and **442
`run_python` calls** in the task, for a defect that was in the kernel's
own artifact. It worked by ACCIDENT: the reviewer noticed something was
wrong and asked.

- **ONE builder.** `tools.attach_review_input` is the only thing that
  builds what the reviewer is shown, and the auto hand-over, the
  worker's own hand-over and the stall recovery all use it. The package
  is rebuilt NOW, so the file list describes the files as they are at
  the moment of the review; every file's text goes with the list; and
  the reviewer is told the archive is the KERNEL's -- so it does not ask
  the worker to rebuild it.
- **A second defect, found while writing the fix.** The attach helper
  returns the REQUEST ITSELF when it could not read the file, so
  clearing the request and refilling it from itself EMPTIED the
  request -- the reviewer would have got no text, no path and no file
  list, which is exactly the "there is nothing here to review" that
  v2.2.135 worked to remove. The request is now replaced only when the
  helper really read a file, and that guard was proved to have teeth:
  with it removed, exactly one test in the file fails, and it is that
  one.
- `agentkernel/tests/test_v2149_reviewer_sees_the_whole_set.py` --
  **5 of 6 checks fail on v2.2.148**. The one that passes on both trees
  is the wipe guard: the old code had no in-place replacement, so it
  could not wipe the request.
- The story and the rule: [10.153], [11.16].

## v2.2.150 -- 2026-10-25

**THE REVIEWER'S VIEW HAS TO FIT IN THE REVIEWER'S WINDOW.**

Found by the stress run, on the same drip-arcade review (task
`d643bb76`), and the reviewer's own words about the file it was given:

    my copy of styles.css is truncated from the `.overlay {` rule
    onward. I have everything up to: ... gap: 10px ... and nothing
    after that point.

The reviewer was right, and **the cut was ours**. The body the kernel
built was **25,924 chars**; the window an event body is rendered into is
**24,000 chars**. The window cut **1,924 chars** off the end of the
request, and it landed in the middle of the `.overlay` rule --
byte-for-byte where the reviewer said its copy stopped. There was no
marker at the cut either: the only sign was a `[truncated 1924 chars]` at
the very end of the body, after the file it belonged to.

Two numbers, in two modules, that have to agree and did not: the window
(24,000, in `agent.py`) and the text the kernel attaches to a review
(16,000 for the entry point plus 8,000 per other file, in `tools.py`).
The per-file caps made the attachment look bounded, but they only bound
the **non-entry** files -- and this deliverable's entry point was the
big one (`game.js`, 14,083 chars), so the caps never bit and the body
grew to 25,924.

- **The numbers live in ONE place** (`budgets.py`, next to the token
  budgets `agent.py` and `tools.py` already share): the general window
  for an assignment (24,000, unchanged) and the **reviewer's window** for
  a body that carries the deliverable (120,000). The reviewer's input IS
  the deliverable, so its window is sized for a deliverable.
- **`agent.event_window(body)` is the ONE answer** to "how much of this
  body survives", and the kernel's attachment is sized against it: the
  room left is the window minus everything else in the body.
- **The per-file cap is a share of the window** (a third of it), not a
  number from the old window's era -- so a 12 KB file the window has
  room for is shown WHOLE instead of cut to 8,000.
- **A file that does not fit says so, in its own text**, with the size
  the file really is: "CUT BY THE KERNEL: this is N of M characters of
  styles.css... Judge what is here as a FRAGMENT of the file." A
  fragment that looks like a file is worse than no file -- the reviewer
  may rule "there is no such rule in the stylesheet" about a rule that
  IS there.
- **The reviewer's own history keeps the deliverable.** The general
  history is capped at 2,000 chars per message -- it is context, not
  input -- but the most recent deliverable-carrying message keeps the
  reviewer's window, so the files are still there on the reviewer's
  second turn.
- `agentkernel/tests/test_v2150_reviewer_view_fits.py` -- **6 of 8
  checks fail on v2.2.148**, on the assertions and not on an import. The
  two that pass on both trees are the old cases: the assignment's
  window did not move, and the reproduction still overflows the old
  window.
- The story and the rule: [10.154], [11.16].

## v2.2.151 -- 2026-10-25

**A DECLARED FILE THAT WAS NEVER WRITTEN IS NOT SHIPPED.**

Found by the stress run, on the Salt Creek teaser package (task
`f0da31e1`). The job never shipped.

The deliverable is TWO files -- a cut sheet and an .srt -- split across
three pieces: the Copywriter wrote the `.srt` and the QC passed it; the
Writer was told to write the cut sheet, wrote it, and the kernel
**refused the write**:

    jobs/f0da31e1-.../saltcreek-teaser-cut-sheet.md has already shipped:
    the QC passed that deliverable. A delivered file is final and must
    not be overwritten.

**The cut sheet had never been written.** It was not on disk and no
piece had produced it. What had shipped was the OTHER file of the set.

The Writer did the right thing -- it read the file back, found it
missing, and told the QC and the COO. The COO then re-read the job
folder from disk and tried to create the replacement pieces, and both
`create_subtask` calls came back "already_exists":

    turn stopped: idempotent return from create_subtask
    (already_exists); turn ended to prevent re-call loop
    max iterations / budget / stuck reached

And then nothing happened for ever. The job sat in `qc_review` with a
running piece that could not write, a blocked Integrator, and a package
holding **one file of two**. The customer got nothing.

v2.2.71 made the settled-file guard cover the whole declared SET,
because job `690829a3` shipped a landing page and `styles.css` and
`app.js` could be rewritten afterwards while `index.html` was
protected. But the SET is what the brief **DECLARES**, and a brief
declares files nobody has written yet -- so the moment any piece
passed, every file the brief named became un-writable. The guard asked
a question about the contract when it needed to ask one about the
deliverable.

- **A passed piece protects the files IT OWNS.**
  `_settled_deliverable_path` now uses `_piece_ownable_files` -- the
  same helper the set-completion gate uses (v2.2.148), so the guard and
  the gate cannot disagree about who owns what. A piece that DELIVERS
  the whole set still owns all of it (v2.2.71 is untouched); every
  other piece owns the declared files that no other live piece owns.
- **A file another piece still owes is still owed.**
- `agentkernel/tests/test_v2151_declared_file_is_not_shipped.py` -- **2
  of 4 checks fail on v2.2.148**, and the failure message is the live
  one, byte for byte. The two that pass on both trees are the old
  cases: the file the QC passed is still final, and a piece that
  shipped the whole set still protects all of it.
- The story and the rule: [10.155], [11.16].

## v2.2.153 -- 2026-10-25

**A PIECE'S FILE MUST BE VISIBLE TO THE KERNEL.**

Found by the v2.2.152 stress run, on TWO jobs at once. The v2.2.152 build
was deployed to let a dead plan's recovery through; the job it was
deployed for woke up, the CEO's request reached the COO, and the job
still died.

- **The Tico Coffee brew calculator (task `cfc2db7b`).** The CEO split it
  in two: the Copywriter to write `tips-copy.md`, the Programmer to build
  the app (final). The two paths were typed in two different places --
  `spec.requirements.output_path` for one, `spec.output_path` for the
  other -- and EVERY reader in the kernel looked at the second. So the
  Copywriter's claim was invisible, and the two files of the set that NO
  piece claimed (styles.css and app.js) fell onto the Copywriter, whose
  job is copy. The job's own log: the Copywriter wrote tips-copy.md,
  styles.css and app.js, and the QC then failed the COPY for
  contradicting the app it sat next to -- the Copywriter's own app.js.
- **The recovery then died in the next door.** The COO's replacement plan
  was refused "already_submitted", because the revision inference
  compared `spec.output_path` on BOTH sides and both were empty. The
  refusal carried the fix with it ("each replacement subtask MUST set
  spec.revision_of ... and MUST reuse that subtask's output_path") and the
  agent ended the turn on the same tool call that had just delivered it.
  The job hit the re-ask cap and was FAILED, with a complete deliverable
  on disk.
- **The same defect, independently, on the Drip Dash job (task
  `e7aafdc6`).** The Copywriter AND the Designer were both asked for
  styles.css and game.js -- the files the Programmer was supposed to
  build and nobody claimed. Nine pieces superseded; the eval scored it
  0.000 (timeout).

The fix:

- **One reader for a piece's file.** `piece_output_path(spec,
  deliverable_path)` reads `spec.output_path`, then
  `spec.requirements.output_path`, then `deliverable_path`. A path is a
  path; where the plan typed it is not part of the contract. It lives in
  `paths.py` -- the one place that knows where a job's files live --
  because `tools` imports `bus` and `bus` needs the answer too. EVERY
  reader now asks it: the ownership reader, the revision inference, the
  refusal's file name, the force-progress fallback, the "you answered
  with text" sentence, the hand-over path, the bus's hand-off, the stall
  watchdog and the replacement cap. The blind ones did not only
  mis-OWN the files: they told a piece to write the JOB's declared file
  ("writing to jobs/<id>/index.html" for a piece whose own file was
  tips-copy.md) -- which is how a piece ends up writing the shipper's
  file.
- **A piece owns the files it claims.** A piece owns a declared file when
  it CLAIMS it; a declared file that a DEAD piece claimed and no live
  piece claims is still owned (v2.2.148, unchanged); and a declared file
  that NOBODY claimed belongs to the piece that SHIPS the set -- not to
  whoever was left over. The piece that delivers the whole set still owns
  all of it (v2.2.71 is untouched).
- **A correction is not a dead end.** The plan-lock refusal carries
  `correctable: true` when it names a failed piece, and it NAMES the file
  the replacement must target. The agent's turn-stop rule honours the
  flag. The loop is still bounded: the repeat guard still stops a model
  that asks again and gets the same answer.
- `agentkernel/tests/test_v2153_a_piece_owns_its_file.py` -- **6 of 14
  checks fail on v2.2.152**, and the failure message is the live one. The
  8 that pass on both trees are the old cases: v2.2.148's ownership rules
  and v3.8's idempotent turn-stop are unchanged.
- The story and the rule: [10.157], [11.16].

## v2.2.154 -- 2026-10-25

**THE ANSWER MUST NOT BE ASKED FOR IN ONE PIECE. A LINK THE PROVIDER
DOES NOT SERVE IS DEAD.**

Two defects, both found by measuring the deployed product instead of
reading it. The first one had been zeroing briefs for hours and looked
like the network.

- **THE SIXTY-SECOND GATEWAY.** The kernel's chat call asked for the
  WHOLE answer in ONE request, and the provider's gateway drops a
  request that has not answered within about sixty seconds. The
  kernel's calls are exactly that long -- thinking mode on, a real
  prompt, 16k tokens of headroom, an agent that has to produce a whole
  file. Every drop in the trace was at the same age: 60.458 s,
  60.372 s. Not the kernel's timeout (420 s per call, 900 s per turn),
  not a rate limit -- the request was ACCEPTED and then dropped at the
  gateway's own age limit.
- Everything else measured from the same container, in the same minute,
  said the network was fine: 20/20 sequential calls, 30/30 calls in the
  kernel's exact request shape, 4/4, 12/12 and 19/19 concurrent calls,
  13/13 across a 75-second and a 100-second idle gap. Every probe was
  FAST; the product's calls are SLOW.
- **The same heavy request, replayed both ways:** the one-shot call
  FAILED at 60.2 s and 60.1 s; the streamed call returned the whole
  answer in 172.4 s and 175.9 s, with the first chunk inside fourteen
  seconds. The provider was answering the whole time -- it just would
  not answer it in one piece.
- **The loss was silent in the worst way.** The failure looked like a
  network blip, so the chain walked to the next model, and the next
  model made the same bet, and after four bets the turn had no answer.
  A job whose Programmer could not finish was not a slow job; it was a
  job with a BLOCKED Programmer, and the eval scored it 0.000.

The fix:

- **The chat path rides the STREAM.** `stream=True`, and the answer is
  assembled from the frames: the TEXT, the TOOL CALLS (fragments joined
  by index), the REASONING CHAIN (`delta.reasoning_details`, which the
  agent carries forward so the thinking stays intact), the USAGE and the
  FINISH REASON. The server writes the answer as it produces it, so the
  connection is never idle and the gateway never sees a socket it wants
  to drop.
- **One request, two shapes.** A provider that honours `stream` answers
  with SSE; a provider that IGNORES it answers with a normal completion
  body. Both are read from the SAME request -- the fallback never asks
  the provider twice, because a second question about the same answer is
  a second bill for the customer.
- **The usage is asked for** (`stream_options: {"include_usage": true}`):
  a streamed answer carries no token counts otherwise, and the meter has
  to keep counting what the company spends.
- **A provider that refuses the stream still works** -- it gets the
  one-shot shape it used before. A CONNECTION error does not: that is
  the failure the stream exists to survive, and it reaches the caller.
- **A model the provider does not serve is a DEAD LINK.** The house chain
  carried `MiniMax-M3-priority`, which the provider does not serve: over
  the company's life it was asked **4,303 times and failed 4,303 times
  (100 percent)**. The kernel now marks a model the provider says it
  does not know, skips it for the rest of the run, and tells the
  operator ONCE. It is its own verdict (`dead_model`), because a dead
  LINK is not a dead KEY: the next model in the chain can still answer,
  so the job lives.
- **The catalog stops advertising what the provider does not serve.**
  `MiniMax-M3-priority` and `MiniMax-M3-long` are out of the catalog and
  out of the seeded chains. The live chain in the deployed database is
  deliberately NOT rewritten -- the kernel fix is what makes a dead link
  harmless.
- `agentkernel/tests/test_v2154_stream_and_dead_link.py` -- **10 of 12
  checks fail on v2.2.153**, on the assertions and not on an import. The
  2 that pass on both trees are the old cases: a provider that refuses
  the stream still gets the one-shot shape, and a dead link still leaves
  the chain answering from the next model.
- The story and the rule: [10.158], [10.159].

## v2.2.155 -- 2026-10-25

**A CUT-OFF ANSWER IS NOT AN ANSWER.**

Found by the v2.2.154 measurement, and only findable because v2.2.154
fixed the defect in front of it.

- **THE PLAN NEVER ARRIVED.** With the chat path on the stream, the
  reasoning models finally ANSWER the planner instead of dying at the
  gateway's sixty-second limit. And what they answered was this: the
  COO's planning turn spent **15,800 tokens THINKING** (43,599
  characters of reasoning) to produce a **152-character answer**, ran
  into the 16,000-token output cap, and the `submit_plan` arguments
  arrived as `{}`.
- **The chain accepted it as the answer.** The provider says
  `finish_reason: length` -- an explicit statement that the answer is
  incomplete -- and the chain read it as a finished answer. The plan was
  simply not there. The turn then went looking for it (`read_file
  ./README.md`, `./brief.md`, `./status.md`, `./task.md` -- all "file not
  found"), four errors in a row, the stuck guard ended the turn, the COO
  auto-failed, and the job sat in `coo_assigned` with no plan and nobody
  working -- while every other model in the chain was healthy.
- **THE THINKING CANNOT BE ASKED FOR MORE POLITELY.** `effort: low` is
  a hint, not a cap. Over six identical planning calls, with and without
  a thinking budget, the model produced a complete plan in four and was
  cut off in two, and `thinking_budget` changed nothing.
- **THE FIX.** A response the provider cut off, carrying no usable
  action, is a FAILED attempt on that link -- exactly like an exception.
  The chain moves on to a model that can finish the job. The house chain
  already carries MiniMax-M2.7 (no reasoning, 4,626 tokens for the same
  plan), and that link is what answers when the reasoning model is cut
  off.
- **AND THE AGENT KEEPS WHAT IS ITS OWN.** A cut-off answer that DID make
  a usable call (a worker whose file was written) is kept, because the
  work happened. And when NO link in the chain can answer, the cut-off
  response comes back to the agent as it was: v2.2.52 continues the
  turn, tells the worker it was cut off, and caps the continuation. The
  chain never turns an incomplete answer into a fake one; it just does
  not let the FIRST incomplete answer end the walk.
- `agentkernel/tests/test_v2155_cut_off_answer.py` -- **2 of 4 checks
  fail on v2.2.154**, on the assertions and not on an import. The 2 that
  pass on both trees are the old cases: a cut-off answer that carries a
  usable call is kept, and a cut-off answer that no link can improve
  comes back marked as cut off.
- The story and the rule: [10.160].

## v2.2.156 -- 2026-10-25

**A CUT-OFF ANSWER THAT CARRIES A CALL IS EXECUTED.**

Found by the v2.2.155 measurement, and only findable because v2.2.155
fixed the defect in front of it.

- **THE PLAN WAS IN THE RESPONSE AND THE KERNEL DROPPED IT.** Task
  `9707f4b6` -- the Tico Coffee brew calculator. The COO's planning
  response ran into the provider's 16,000-token output cap (135.5s,
  `usage out: 16000`, `finish_reason: length`) and came back TRUNCATED
  -- and this time it carried a **complete** `submit_plan` call. The
  v2.2.155 chain keeps a cut-off answer exactly when it carries a
  usable action, and this one was kept.
- **THE AGENT THREW IT AWAY.** The truncation branch ended the model
  iteration with `continue`, BEFORE the block that executes tool calls.
  The plan was never submitted, so the turn carried on holding an
  answer with a call in it and a plan that was not in the kernel. The
  model went looking for the thing it had just produced (`read_file
  README.md` -> file not found, `jobs/` -> is a directory, and two more
  the same way), four errors in a row, the stuck guard ended the turn,
  and the job died in `coo_assigned` with **no pieces at all** -- while
  every other model in the chain was healthy.
- **THE FIX.** A cut-off answer that carries a usable call is
  **EXECUTED FIRST**, and the "you were cut off" continuation is sent
  **AFTER** the tool result: `assistant(tool_calls)` -> `tool(result)`
  -> `user(continuation)`. The order is the provider's contract, not a
  detail: a continuation that arrives before the tool result leaves an
  assistant message with a tool call and no answer for it. The counter
  `cut_off_action_executed` records the rescue.
- **AND THE OLD CASE IS UNTOUCHED.** A cut-off answer that carries NO
  usable call (the model burned the budget THINKING and never got to
  the call) still belongs to the agent: the worker is told it was cut
  off, the continuation is still capped at three (v2.2.52), and nothing
  is counted as a rescue because nothing was rescued.
- `agentkernel/tests/test_v2156_cut_off_action.py` -- **3 of 5 checks
  fail on v2.2.155**, on the assertions and not on an import. The 2 that
  pass on both trees are the old cases: a cut-off answer with no usable
  call still tells the worker it was cut off, and that continuation is
  still capped.
- The story and the rule: [10.161].

## v2.2.157 -- 2026-10-25

**AN EMPTY ANSWER IS NOT AN ANSWER.**

Found by the v2.2.156 measurement, and only findable because v2.2.156
fixed the defect in front of it.

- **THE PLANNER ANSWERED WITH NOTHING.** Task `62bd8d9c` -- the Drip
  Dash game. The COO's planning turn came back with no text, no tool
  call and no usage, after 84 seconds:
  `COO MiniMax-M3.1-Flash dur=84338.228 in=0 out=0 failed=False`. The
  v2.2.155 rule did not fire, because that rule is about an answer the
  provider CUT OFF (`finish_reason: length`), and this one was not cut
  off -- it was empty. The chain accepted it as the answer, the agent
  read it as a "respond" action, the turn ended with no plan, and the
  job sat in `coo_assigned` for **18 minutes** until the stall watchdog
  re-asked the COO.
- **THE FIX.** The chain asks one question about every answer: *did this
  link answer?* v2.2.157 gives it the second answer: **an answer that
  carries neither text nor a call did not answer either**, so the chain
  moves on -- exactly as it moves on from a cut-off answer that carries
  no usable action. If no link can answer, the empty answer comes back
  marked as empty; the chain never invents an answer.
- **THE RULE IS ABOUT NOTHING, NOT ABOUT TOOL CALLS.** A text-only
  answer is a real answer -- the CFO's budget assessment is prose and no
  call, and it is the whole job for that role -- and a response that
  MADE a call is never empty, even when the call carries no arguments.
- **AND IT LIVES IN THE CHAIN, AND ONLY THERE.** A first cut at this
  rule also taught the AGENT to retry an empty answer, and it broke two
  existing tests ("the model must have been asked exactly once" and "a
  stale error streak must not stop the new turn") for no gain: the chain
  had already asked every link. One reader per contract -- the chain
  decides whether a link answered.
- `agentkernel/tests/test_v2157_empty_answer.py` -- **1 of 4 checks
  fails on v2.2.156**, on the assertion and not on an import. The 3 that
  pass on both trees are the old cases: prose with no call is still an
  answer, a response that made a call is never empty, and the chain does
  not invent an answer when no link can answer one.
- The story and the rule: [10.162].

## v2.2.158 -- 2026-10-26

**THE OPERATOR'S CONNECTIONS ARE EDITABLE FROM THE INTERFACE.**

Found by reading the product's own surface, not by a measurement: the
operator could not point the product at a provider from the product.

- **THE GAP, MEASURED.** `GET /api/v2/providers` is READ-ONLY -- it
  reports which providers exist, whether a key is present and how many
  companies route to each one, and there was no write path for a
  provider at all. The credentials the kernel actually reads are
  ENVIRONMENT variables (`MINIMAX_API_KEY` + `MINIMAX_BASE_URL`,
  `CUSTOM_API_KEY` + `CUSTOM_BASE_URL`), so the only way to change a
  key or an endpoint was to edit a file outside the product and
  recreate the stack. And the model chain was ALREADY writable --
  `PATCH /api/v2/bots/{id}` takes `model_chain` -- while the dashboard
  only DISPLAYED it: a writable fact with no editor is a fact the
  operator cannot use.
- **THE FIX.** A `connection` row is the fact, and it lives where the
  operator can edit it: the provider id, the label, the kind, the base
  url, the probe model, whether it is enabled, and the key --
  **encrypted at rest** with the master key and **never returned** by
  any endpoint. The only part of a key that leaves the process is its
  first four characters and its last four.
- **THE TWO WIRES, NAMED.** The kernel speaks exactly TWO provider
  shapes, and the surface says so: `minimax` (the house) and `custom`
  (any OpenAI-compatible endpoint). The catalog offers about twenty
  providers; an operator has to be able to SEE that `anthropic` is not
  a wire this kernel has, instead of finding out when a job does not
  run. A custom connection cannot be ENABLED without a base url --
  there is no default for `CUSTOM_BASE_URL`.
- **THE DELIVERY HAS AN ORDER, AND THE ORDER IS THE RULE.** A
  company's own key beats the operator's stored key, and the operator's
  stored key beats the deployment's environment. The operator's key
  wins over the environment because the operator typed it into the
  product; a company's own key still wins because it is the more
  specific fact.
- **WHEN IT APPLIES IS STATED, NOT GUESSED.** The kernel reads its
  credentials at process start, so a change applies on the NEXT
  COMPANY START. The panel says so instead of letting the operator
  wonder why the running company still has the old key.
- **AND THE DANGEROUS STATE IS SAID IN WORDS.** An enabled connection
  with no key in force kills a job in a way that looks like a broken
  agent, so the panel says it in red, and a deployment where NO
  enabled connection holds a key gets a banner that cannot be missed.
  The absence of an answer is never drawn as the absence of
  connections: a 404, a 401 and a network failure each get their own
  message.
- `control-plane/tests/test_v2158_connections.py` -- **26 of 27 checks
  fail on v2.2.157**, on the assertion and not on an import (the
  surface answers 404 where the test expects a connection). The 1 that
  passes on both trees is the old case: an unknown provider is a 404.
- `dashboard/tests/v2-connections.test.ts` -- 31 checks over the rules
  the panel draws with.
- **AND A TEST TELLS THE TWO FACTS APART.** The Test button makes one
  real call to the provider and reports the TRANSPORT (the provider
  accepted the request) and the ANSWER (the provider actually said
  something) -- two different facts. A provider can accept a request
  and return NOTHING: the model spent the whole output budget thinking
  and the answer was cut off before it started (v2.2.157). The live
  proof of it was the first test of the deployed MiniMax connection:
  HTTP 200, `finish_reason: length`, **no content**, and a panel that
  said "The provider answered". It now says "The provider accepted it
  and answered NOTHING", in amber -- it is neither a refusal nor a
  success -- and the probe's budget is 64 tokens rather than 8, because
  a model that reasons before it answers needs room for the reasoning.
- The kernel does not change in this version. The story and the rule:
  [10.163].
- **AND IT SAYS WHICH "CONNECTIONS" IT IS.** The dashboard ALREADY had a
  "Connections" page -- the MCP servers and plugins a bot can call -- and
  the new panel was titled "Connections" too, so the operator found two
  different things answering to one name. The panel now reads "Provider
  Connections", and its empty state reads "No provider connections
  published". The wire name is unchanged (`/api/v2/connections`): a wire
  name is not a label an operator reads.

## v2.2.159 -- 2026-10-26

**THE WAY OUT OF A FAILED PIECE MUST BE NAMED.**

Found by the final measurement on the deployed v2.2.158 build, not by
reading the code.

- **THE JOB THAT DID NOT SHIP.** The first brief of the final run -- the
  Tico Coffee brew calculator -- timed out at its 2400 s budget. Its
  deliverable piece was failed by the QC **twice** (four real defects:
  the espresso grind hard-coded to 0:00, `build-app.md` contradicting
  the code, placeholders disagreeing with the default render, and the
  espresso fallback dropping the word "twice"), so the job owed a
  REVISION. The COO is the role that plans one, and the kernel asked it
  to -- and the answer to the COO's `submit_plan` call was:

  ```
  submit_plan requires non-empty 'subtasks' list
  ```

  Which names no piece, no role, no file and no notes. The COO's own
  report says it concluded there was "no edit path to an existing
  subtask" and gave up. The kernel's counters agree: `submit_plan_failed:
  2`, `revision_handoff_refused: 29`, `stall_reask_count: 2`.
- **AND THEN THE JOB SAT THERE.** The auto-deliver watchdog logged "has
  FAILED subtask; skipping" every fifteen seconds -- correct, a job with
  a failed deliverable must not ship -- but nothing ever ended the job.
  The stall watchdog re-asked the COO for a revision three times, fifteen
  minutes apart, and the eval gave up.
- **THE FIX: THE WAY OUT IS A VALUE, NOT A SENTENCE.** `submit_plan` with
  an empty `subtasks` list is now a **CORRECTION**: it carries the failed
  pieces' ids, their roles, their FILES and their QC notes, and a
  ready-to-pass `subtasks` list the agent can copy -- and it says the
  thing that matters about the plan lock, that a plan carrying
  `spec.revision_of` is a REVISION and is accepted even when the task's
  plan is already locked. A task with NO failed piece still gets the bare
  error: the kernel must not invent a way out where there is none.
- **THE REQUEST NAMES THE FACT, NOT JUST THE RULE.** Both revision
  requests said "same output_path" and never said WHICH path. They now
  carry `output_paths`, the replacements and the ready-to-pass plan
  items, and the text says which path each replacement must reuse.
- **THE JOB'S FAILURE SAYS WHY.** When the stall watchdog gives up, the
  reason names the piece that failed, the file it was writing and the
  notes that killed it. The old reason -- "no progress: COO never
  produced the file after 3 re-asks" -- named a file nobody was asked to
  produce.
- `agentkernel/tests/test_v2159_the_way_out.py` -- **6 of 8 checks fail on
  v2.2.158**, on the assertion and not on an import. The 2 that pass on
  both trees are the old cases that must not change: a task with nothing
  failed gets the bare error, and a worker that dropped its assignment
  keeps its reason. One of the new checks copies the payload the
  refusal hands over into the next `submit_plan` and asserts the
  replacement is created and supersedes the failed piece: a correction
  that does not work is a decoration.
- **WHAT IT DOES NOT CLAIM.** The brew calculator's job did not fail ONLY
  because the refusal was a dead end: its Programmer's turns also died
  with zero tool calls completed, twice, and the revision budget ran out
  while that was happening. This fix makes the COO's half of the loop
  survivable; it does not make a worker that cannot write write. The
  measurement that follows says which of the two the next run hits.
- The same live run produced a **delivered** hard brief -- "Drip Dash", a
  browser arcade game, shipped `index.html`, `styles.css`, `game.js`
  (16 KB), the copy set, a `deliverable.zip` and its manifest, after six
  revisions. So the product can deliver; the difference between the two
  jobs was that one of them had the facts it needed.
- The story and the rule: [10.164].

## v2.2.160 -- 2026-10-26

**A PLAN THAT FORGOT TO SAY WHO SHIPS IS NOT A PLAN.**

Found in the same live job as v2.2.159 -- the Tico Coffee brew
calculator (`db281b55`) -- and it is what actually killed the WORKERS.

- **THE DEFECT, MEASURED.** The COO's plan created three pieces and
  marked **NONE** of them `final`. The kernel's rule for that case was
  "every live piece delivers the whole set", so every piece was asked
  for the job's three declared files. The COPYWRITER's piece was
  `tips.md`, and the log says what it was told: *"auto hand-off:
  subtask dac8d44a is not finished yet -- 3 declared file(s) still
  missing: index.html, styles.css, app.js"*.
- **AND THEN THE READER CRASHED.** The copy piece went looking for
  the app's files and asked for the job FOLDER. `read_file` did not
  refuse a folder -- it raised `IsADirectoryError` out of the tool --
  and it did that FOUR TIMES: *"v3 stuck-on-errors: Copywriter got 4
  consecutive error results"*, and then *"think_and_act exited via
  stuck detection with no tool calls completed"*. The CEO saw it and
  said so in the job's own messages: *"both worker roles are failing"*.
- **THE FIX, IN TWO PARTS.** The shipper is now decided by **CLAIM**
  when the plan forgot to say: a live piece that claims a file the job
  DECLARED, and the LAST such claimant, because the shipper assembles
  last. A piece that claims a side file the job does not declare (the
  copy piece's `tips.md`) is not a candidate. And a job that declares
  NO files has no set and no shipper to decide, so it keeps the old
  behaviour.
- **AND A FOLDER IS REFUSED, NOT RAISED.** `read_file` on a folder is
  now refused the way a missing file is refused: with a note that says
  what IS in there, so the agent reads one of those entries instead of
  guessing another path.
- `agentkernel/tests/test_v2160_the_shipper.py` -- **4 of 8 checks fail
  on v2.2.159**, on the assertion and not on an import (the copy piece
  is asked for the app's files, and reading a folder raises instead of
  refusing). The 4 that pass on both trees are the old cases: a plan
  that marks a piece final, a job with no declared files, a
  single-piece job, and a piece that claims a declared file.
- **THE RULE IS THE v2.2.153 RULE, FINISHED.** That fix stopped a file
  that NOBODY claimed from being handed to "the last piece". This one
  stops EVERY piece from being handed it. A worker is asked for the
  files it OWNS, and the kernel decides that by CLAIM, never by "nobody
  said otherwise".
- The story and the rule: [10.165].

## v2.2.161 -- 2026-10-26

**A TRANSPORT ERROR IS NOT A REFUSED CREDENTIAL.**

Found by the v2.2.160 measurement: five briefs, every one `0.000`, all
of them `the job did not ship (state: failed)`, in twenty-four minutes
with no timeouts at all. That is not five failures -- that is one
failure, five times.

- **WHAT THE LOG SAYS.** *"provider key refused: the minimax API key
  was refused (model MiniMax-M3): Attempted to read or stream some
  content, but the content has already been streamed. ... a secondary
  request as part of an authentication flow."* The provider never
  refused anything. That is an httpx error, and httpx's own advice text
  mentions "an authentication flow" -- and the classifier's list of "the
  key was rejected" words held the bare word `authentication`.
- **THE CONSEQUENCES WERE IMMEDIATE AND TOTAL.** Five live jobs ENDED,
  the provider was BLOCKED so the whole company stopped, and **the owner
  was told their key was dead** -- while the key was answering a probe
  in 2.1 seconds (*"VERDICT: the quota window is OPEN"*).
- **AND THE SECOND DEFECT IS WHY THE FIRST ONE WAS SO EXPENSIVE.**
  `_read_stream_frames` read the response body AND, when that came back
  empty, went on to iterate the same stream. httpx refuses to read a
  response it has already streamed, so the SECOND read raised the very
  error the FIRST read had swallowed. That is what the classifier was
  handed.
- **THE FIX.** The transport question comes FIRST: if the error says the
  request never got there, or that the answer was already read once, it
  is transient -- whatever else the message says. httpx's stream errors
  are `RuntimeError` subclasses, so they are recognised by name
  (`StreamConsumed`, `ResponseNotRead`, `ResponseClosed`). The refusal
  list holds REFUSALS: the bare word `authentication` is gone.
  `authentication_error` and `invalid authentication` remain, because
  those are the provider's own words. And the body is read OR the stream
  is iterated -- never both.
- `agentkernel/tests/test_v2161_transport_is_not_a_refusal.py` -- **3 of
  10 checks fail on v2.2.160**, on the assertion and not on an import.
  The 7 that pass on both trees are the old cases: a 401 is a dead key,
  a 402 is periodic, a 429 is transient, a 400 is permanent, an unknown
  model is not a dead key, a real body is used, and a response whose
  body could not be read still goes to the SDK's own decoder.
- **THE RULE.** The provider's answer and the transport's story are
  different things. A refusal ends the job; a hiccup is worth another
  try; and a library's advice text is neither. Reading one as the other
  costs the operator their key, their account and their job.
- The story and the rule: [10.166].

## v2.2.162 -- 2026-10-26

**A WAY OUT THAT IS SWALLOWED IS NOT A WAY OUT.**

Found by the v2.2.161 measurement and then, twice more, by the
customer's own Neuragreet job (`7104eb60`) on the deployed v2.2.161
build. One rule, four shapes.

- **THE VERDICT WAS THROWN AWAY.** The QC called
  `qc_verdict(verdict="pass")` and the kernel answered: *"turn already
  stopped (role contribution sent (response -> CEO)); you must end your
  turn NOW. Do not call more tools."* The QC had ALSO sent a
  `send_message` to the CEO in the same turn, and the send ends the
  turn -- so the verdict was **announced** and never **recorded**. The
  piece stayed `in_qc` with no verdict on it and the job sat for **16.6
  minutes** until the stall watchdog re-asked the QC. The Programmer
  noticed and had to ask the QC to rule again; the CEO's own closing
  note says it: *"QC's first qc_verdict call was rejected by the kernel
  ('turn already stopped'), so the verdict was not recorded at that
  moment."*
- **A TOOL RESULT WAS ORPHANED BY THE COMPACTION.** The COO wrote a
  plan of **42,583 characters** -- it had repeated the whole brief into
  every piece -- and the kernel refused it (`subtasks[3] requires
  'assigned_to'`). That refusal was a tool result. The context was over
  the ceiling, so the compaction ran before the next model call -- and
  it walked the history MESSAGE BY MESSAGE: it kept the tool result
  and dropped the assistant message that had asked for it. The
  provider refused the request five times: *"invalid params, tool
  result's tool id(call_0_0) not found (2013)"*. The COO's turn died,
  the four-consecutive-errors guard fired, the job auto-failed, and it
  sat in `coo_assigned` with **no pieces** ever since. The compaction's
  own docstring had said since v2.2.131: *"Keep the groups intact: an
  assistant message and the tool results that answer it travel
  together."* The rule was in the DOCSTRING and not in the CODE.
- **THE PLAN WAS NEVER ASKED FOR.** The COO called `submit_plan({})`
  and the kernel answered `submit_plan requires 'task_id'` -- naming no
  job, no piece and no file. The COO then spent eight minutes reading
  files that had nothing to do with the job (`TASK.md`, `README.md`, a
  folder, **another job's** manifest), never planned, and the kernel
  had to take the planning over on the agent's behalf twenty-one
  minutes into the job.
- **A REFUSED PIECE NAMED THE PIECE AND NOTHING ELSE.**
  `subtasks[3] requires 'assigned_to'` does not say which roles this
  company staffs -- and the kernel knows. (The refusal for a role with
  no agent did name them: *"Assign one of: (none)"*.)
- **THE FIX.**
  - The tool that **records** a role's contribution is not another
    contribution: `qc_verdict` and `submit_plan` are exempt from the
    turn-stop guard, and both are idempotent, so letting them through
    cannot double a verdict or a double plan.
  - A compaction never splits a group. When the last group alone is
    over the ceiling, the kernel keeps it **whole** and overshoots:
    the ceiling is a COST target, not a protocol limit (MiniMax's
    context is 512k), while a split group is not affordable at any
    price -- it ends the turn.
  - A missing task id is a **CORRECTION** the kernel can answer: it
    knows which job the role is planning for, so the id is filled in
    and the answer says so.
  - A piece with no role is a **CORRECTION** that names the roles:
    `assignable_roles` and a note, so the COO can fix it in the same
    turn.
- **WHAT DOES NOT CHANGE.** A second verdict on unchanged content is
  still refused. A plan for a job with no failed piece still gets the
  bare error -- the kernel must not invent a way out where there is none.
  A plan for **another** job is still refused, so a mis-routed plan
  cannot be laundered by the fill-in. A role that has answered still
  cannot keep working. The kept context never starts with a tool
  result. The ceiling is still a ceiling.
- `agentkernel/tests/test_v2162_the_recording_tool.py` -- **5 of 7
  checks fail on v2.2.161**, on the assertion and not on an import.
  `agentkernel/tests/test_v2163_the_group_travels_together.py` -- **3 of
  6 fail on v2.2.161**, also on assertions and not on imports.
- **THE RULE.** Announcing a contribution is not the same as recording
  it, and a correction that never arrives is not a correction. A role
  that says "here is my verdict" has not judged anything until the
  judgment is on the board. A guard that stops a role doing more work
  must not stop the one call that puts the work down. A refusal that
  names the piece and not the way out is a dead end. And a tool result
  whose question has been dropped is not a cheaper answer -- it is no
  answer at all.
- The story and the rule: [10.167].

## v2.2.164 -- 2026-10-26

**THE NEWEST JOB IS FIRST.**

Found by the customer, on the deployed build: create a job, look for it at
the top of the list, and it is not there.

- **THE LIST ANSWERED THE WRONG QUESTION.** The job list was ordered by
  `updated_at` -- the last time a job was TOUCHED -- not by when it was
  CREATED. So a job that had just been created sank the moment an OLDER
  job was worked on. Live proof on the deployed build: the newest job by
  creation sat at **position 3 of 232**, because two older jobs had been
  updated after it. And it is not a small disagreement: measured on the
  live database, of the **195** jobs that had been touched more than five
  minutes after they were created, the old order and the new order put
  **188** of them in a different place.
- **THE TWO PLACES THAT OWNED THE ORDER DISAGREED.** The API ordered
  `pinned DESC, updated_at DESC`; the dashboard re-sorted by `updated_at`
  alone -- which also threw the **pinning** away, so a pinned job stayed
  on top only until the next job arrived and then sank back into the
  list.
- **THE FIX.**
  - The API orders **PINNED FIRST, then NEWEST FIRST BY CREATION**:
    `pinned DESC, created_at DESC, updated_at DESC`. The third term only
    breaks a tie between two jobs created in the same second, and it puts
    the one that is MOVING first.
  - The dashboard renders that same order through ONE exported function
    (`orderThreads`), so the order is stated once and can be asked about
    once.
  - The API's order is the order the PAGINATION is built on, so it has to
    be the order the dashboard renders: otherwise page 1 holds one set of
    jobs and the list shows another.
- **WHAT DOES NOT CHANGE.** Pinning still comes first -- that is what
  pinning is FOR. The tie-break still puts the moving job first. And the
  order changes nothing about the jobs themselves: no job's state, files
  or pieces move because the list is ordered differently.
- `control-plane/tests/test_v2164_newest_first.py` -- **2 of 5 checks
  fail on v2.2.162**, on the assertion and not on an import.
  `dashboard/tests/v2-newest-first.test.ts` -- **all 6 fail on v2.2.162**,
  on the assertion and not on a TypeError.
- **THE RULE.** The list must answer the question the customer asked.
  "Most recent" means most recently CREATED; an order that answers a
  different question -- most recently DISTURBED -- puts the job you just
  made somewhere else entirely.
- The story and the rule: [10.168].

## v2.2.165 -- 2026-10-26

**A RESULT MUST ANSWER THE CALL IT FOLLOWS.**

Found LIVE, on the deployed v2.2.162 build, on the customer's Neuragreet
job `7104eb60`: the provider refused the history 183 times in one
afternoon.

- **THE REFUSAL.**

      invalid params, tool call result does not follow tool call (2013)

  The first occurrence was at 05:04:24 and the last at 09:58:03. This is
  NOT the shape v2.2.162 fixed: v2.2.162 stopped the compaction
  orphaning a tool result ("tool result's tool id(call_0_0) not found"),
  and that shape stopped dead at the deploy -- its last occurrence was
  09:33:47, one minute before the v2.2.162 container came up. This one
  was still live after it.
- **THE CAUSE.** The assistant message NAMES its tool calls
  `call_{iteration}_{index}`, and the tool result has to answer with the
  SAME id. The result used to find its id with
  `f"call_{i}_{resp.tool_calls.index(tc)}"`. `.index()` returns the FIRST
  index of an EQUAL tool call, and `ToolCall` is a dataclass -- so two
  calls with the same name and the same arguments compare EQUAL. MiniMax
  DOES return three IDENTICAL `read_file` calls in one response; the
  kernel's own comment at `agent.py:1764` says so. The assistant message
  declared `call_0_0`, `call_0_1` and `call_0_2`, and the three results
  were all labelled `call_0_0`. The provider read the second result as
  the answer to the first call and refused the request. The history was
  correct in every way except the NAMES.
- **THE FIX.**
  - `_tool_call_id(iteration, index)` is the ONLY place a tool-call id is
    written. The assistant message and both places that append a tool
    result call it, so they cannot drift apart again.
  - The index is the POSITION in the response, so it is COUNTED, never
    searched for.
- **WHAT DOES NOT CHANGE.** The id format is the same, so the provider's
  contract is unchanged. A single call is still `call_0_0`. Two DIFFERENT
  calls still get their own ids. And the v2.2.162 turn-stop guard is
  untouched: a result refused by the guard is still refused -- it just
  carries the right id now.
- `agentkernel/tests/test_v2165_the_result_answers_its_call.py` -- **4 of
  6 checks fail on v2.2.162**, on the assertion and not on an import. The
  test drives a REAL turn and asserts against the message list the
  PROVIDER received.
- **THE RULE.** A name must answer for one thing. Two things that are the
  same must not share a name, and the way to tell them apart is the
  POSITION, not a search for equality.
- The story and the rule: [10.169].

## v2.2.166 -- 2026-10-26

**THE LIST ANSWERS THE QUESTION.**

Asked for by the customer: all the jobs listed by default, the most recent
one at the top on every filter, a toggle to sort oldest, and a search.

- **THE PROBLEM.** The list showed twenty jobs per page with no way past
  that without paging, there was no search, and there was no way to see
  the OLD end of the list -- where the job that has been running since
  Tuesday lives. The order was owned by the API and re-applied by the
  dashboard, which is the arrangement that let the two disagree (v2.2.164).
- **THE FIX.**
  - The API takes `order` (`newest` or `oldest`) and `q` (the search).
    **An order nobody recognises is a 400, not a silent fallback.**
  - The search is a SERVER search over the title, the brief AND the id:
    the customer remembers what they ASKED for, not what they titled it.
  - The count in the response is the count of what MATCHES, so the
    client can say "3 of 351" and mean it.
  - The dashboard asks for everything -- it sends `limit=0` explicitly --
    and the twenty-per-page default and the archive pagination are gone.
  - The order lives in ONE exported function (`orderThreads`), the same
    one v2.2.164 put there.
- **WHAT DOES NOT CHANGE.** PINNED stays first in BOTH orders, and the
  tie-break stays the same in both: two jobs created in the same second,
  the one that is MOVING goes first. A tie-break is not a direction.
- `control-plane/tests/test_v2166_the_list_answers_the_question.py` --
  **7 of 11 checks fail on v2.2.164**, on the assertion and not on an
  import. `dashboard/tests/v2-list-answers-the-question.test.ts` -- 6 of 6
  pass.
- **THE RULE.** The list must answer the question that was asked, and say
  when it cannot.
- The story and the rule: [10.170].

## v2.2.167 -- 2026-10-26

**EVERY JOB SHIPS A README.**

Asked for by the customer: every job should include a README saying what
was done, and for code, how it works and how to use it.

- **THE PROBLEM.** There was none. The job folder held the deliverable
  and a manifest, and nothing that said what the deliverable WAS. For a
  customer who received a zip of three files, the answer to "what do I do
  with this" lived in a conversation nobody was in -- and for code,
  nowhere at all.
- **THE FIX.** The kernel writes it, from the job's own record, at
  DELIVERY.
  - **Written by the kernel, not by a model.** No prompt can forget to
    write it and no model can invent work that was not done: every
    sentence is read off the brief, the pieces and their outcomes, and
    the files that are actually on disk.
  - **Written at DELIVERY, not at hand-off.** The QC still rules on the
    package it was given, and a README that described a job that then
    failed would be a lie in a zip file.
  - **It cannot block the ship.** A README that fails to write is logged
    and the job ships anyway.
  - Five sections: What was asked (the customer's own brief, quoted),
    What was done (a row per piece), What is in this package (a row per
    file), How to use it (the entry point, per file type), and How it
    works (the piece-by-piece account and the totals).
- **WHAT DOES NOT CHANGE.** The deliverable set is untouched -- the
  README is an addition, not a replacement, and the manifest still lists
  what the client gets. A job with a README and no `index.html` still
  owes `index.html`.
- `agentkernel/tests/test_v2167_the_shipped_job_says_what_was_done.py` --
  **8 of 10 checks fail on v2.2.162**, on the assertion and not on an
  import. The failure prints what it found instead:
  `'README.md' not found in ['MANIFEST.txt', 'app.js', 'index.html']`.
- **THE RULE.** The deliverable must say what it is, and the explanation
  must come from the RECORD rather than from a model.
- The story and the rule: [10.171].

## v2.2.168 -- 2026-10-26

**THE CONVERSATION IS READABLE BY A HUMAN.**

Asked for by the customer: conversations a person can read, a detailed log
AND a conversational one, and conversations that are not cut off -- or at
least an expand button.

- **THE PROBLEM.** The panel cut the conversation off in three separate
  ways and **none of them said so**: it kept the most recent 60 messages
  and dropped the rest; it reduced each message to a 160-character
  summary, so a message that explained what was done lost everything
  after its first sentence; and there was **no detailed log at all** --
  which tool was called, with which arguments, at what moment was
  invisible, and that is exactly what a person reads a log to find.
- **THE FIX.**
  - The conversation carries the WHOLE message -- the one-line `summary`
    AND the full `text` -- and a message over 16,000 characters says so
    (`text_truncated`) rather than pretending to be complete.
  - The detailed log is EVERY message on the bus, including the
    telemetry the conversation hides, with the tool, the action and the
    arguments. Bounded at 400 entries, and it says when it is bounded.
  - The conversation is bounded at 200 messages and the response carries
    `conversation_truncated` and `conversation_limit`, so the cut is a
    fact in the payload rather than a silence in the UI.
  - The dashboard folds a long message at 420 characters behind a
    "Show more (N more characters)" button, with "Show less" to put it
    back, and it says so when the API cut the text.
- **WHAT DOES NOT CHANGE.** The limits are on what the panel SHOWS, not
  on what the bus keeps -- `messages.jsonl` still holds everything. The
  log is a second VIEW of the same messages, not a second source. And
  `matched` is the count before the cap, so "showing 200 of 341" is true.
- `control-plane/tests/test_v2168_the_conversation_is_readable.py` --
  **7 of 8 checks fail on v2.2.164**, on the assertion and not on an
  import.
- **THE RULE.** A cut that is not named is a lie -- and then the cut has
  to be REVERSIBLE.
- The story and the rule: [10.172].

## v2.2.169 -- 2026-10-26

**A FILE NOBODY OWNS IS NOBODY'S JOB TO PRODUCE.**

Found LIVE, by the measurement's own first brief, on the deployed v2.2.165
build: the Tico Coffee brew calculator, job `b4751f79`, timed out at
2400 s with the job still owed `index.html`.

- **THE DEFECT.**

      plan-reconcile: task b4751f79 -- superseded 3 orphan piece(s):
      caf08ef9, 51ae5435, 38daee74

  One of them was the **Programmer**, and it owned `index.html` -- a file
  the job DECLARED. The plan did not replace it. So `index.html` was a
  file the job was still owed, it was not on disk, and **NOBODY owned it
  any more**. The kernel then did what it always does with a file nobody
  owns: it asked the piece that WAS working to write it.

      asked Designer to finish the deliverable set for 9b554536 --
      missing: jobs/b4751f79-d4bf-4769-9253-41a976fee407/index.html

  and the Designer failed for it, three times, and then the re-ask cap
  refused a fourth. That is the v2.2.160 disaster again -- "the
  COPYWRITER -- whose piece was `tips.md` -- was told it still owed
  `index.html`" -- in a path v2.2.160 did not cover, because v2.2.160
  fixed who **SHIPS** and not who may be **ORPHANED**.
- **THE FIX.** A piece is KEPT when all three hold: it owns a file the
  job **DECLARED** (read by the ONE reader, `brief.contract_for`, so the
  reconcile and the QC cannot disagree about what the job owes); that
  file is **not on disk** (the disk is what is true); and **no piece in
  the current plan owns that file**.
- **WHAT DOES NOT CHANGE.** A piece whose file IS on disk is superseded
  as before; a piece that owns a side file the job never declared is
  superseded as before; a piece whose file the current plan owns is
  superseded as before. The reconcile still supersedes orphans -- it now
  asks one more question before it does.
- `agentkernel/tests/test_v2169_the_file_nobody_owns.py` -- **1 of 4
  checks fails on v2.2.162**, on the assertion and not on an import. The
  other 3 are the old cases that must not change, and they are the point
  of the change.
- **THE RULE.** A piece that owns a file the job is still owed is the
  LAST OWNER of that file. Dropping it does not clean up -- it makes the
  file nobody's.
- The story and the rule: [10.173].

## v2.2.170 -- 2026-10-26

**A NULL PIN IS NOT A PIN.**

Found LIVE, by the probe that v2.2.166 shipped, on the deployed build:
the API's job list and the DASHBOARD's job list were in **different
orders**.

- **THE DEFECT.** The list is ordered by `pinned DESC`, and SQLite sorts
  NULL **last** in a DESC order. The live database holds **226 of its
  353** threads with `pinned = NULL` -- every legacy thread whose pin
  was never set -- and every one of them was pushed to the **bottom** of
  the list, below every job that had been explicitly unpinned, whatever
  their creation dates.

  So the list was not "PINNED FIRST, then NEWEST FIRST BY CREATION":
  there was a hidden **seam** in the middle of it, at position **127 of
  353**. The newer half of the list and the older half were in different
  orders.

  And the API and the dashboard disagreed about it -- **9 positions**
  apart -- because the API serialises `pinned` as a bool (so a NULL
  arrives as `False`) and the dashboard sorts on that bool, while the
  API's SQL sorts NULLs to the bottom. The two lists were different
  lists, and the PAGINATION is built on the API's order, so page 1 of
  the API held one set of jobs and the dashboard rendered another.
- **THE FIX.** One expression, in the ONE place that owns the order:
  `COALESCE(pinned, 0) DESC`. A thread that was never pinned is
  unpinned, and it sorts with every other unpinned thread, by creation.
  Both orders use it -- newest and oldest.
- **WHAT DOES NOT CHANGE.** The pin is still first in both orders, and
  the tie-break is still "the one that is MOVING goes first". The data
  is not touched: the legacy rows keep their NULL, because a migration
  that rewrites 226 rows of a live customer's database is a bigger risk
  than one expression in one query.
- **THE TEST HAS TO BUILD THE LEGACY SCHEMA.** The current model says
  `pinned` is `nullable=False`, so a database created today cannot hold
  the state the live one is in -- and the test proved nothing the first
  time it was written, because SQLAlchemy applies a column default when
  the attribute is `None`, so `pinned=None` stored a zero. The test now
  creates the table from the model's own DDL with the NOT NULL taken off,
  which is what the live database actually has.
- `control-plane/tests/test_v2170_a_null_pin_is_not_a_pin.py` -- **3 of 6
  checks fail on v2.2.169**, on the assertion and not on an import. The
  failures say which job came first:
  `AssertionError: 't-unpinned' != 't-null-pinned'`.
- **THE RULE.** An absent value is not a value. The reader has to say
  what an absent pin MEANS, and it has to be the same reader the other
  one uses.
- The story and the rule: [10.174].

## v2.2.171 -- 2026-10-26

**A PIECE MUST NOT WAIT FOR A PIECE THAT NO LONGER EXISTS.**

Found LIVE, by the final measurement's own first brief, on the deployed
v2.2.170 build: the Tico Coffee brew calculator, job `42a21ee4`, sat in
`qc_review` until the evaluation gave up on it at the 2400 s timeout.

- **THE TIMELINE**, from the piece histories and the container log:
  - 12:17:13 the plan: copy, styles, programmer (deps: copy, styles),
    integrator (deps: copy, styles, programmer; final)
  - 12:18:18 the QC rejected the stylesheet
  - 12:18:37 the COO revised it. The revision was created, the old
    stylesheet was SUPERSEDED, and the programmer's edge was redirected
    to the revision. In the SAME moment the plan reconcile superseded
    the PROGRAMMER -- the plan it locked named only the revision, so the
    programmer was an orphan.
  - 12:18:57 the revision PASSED. The programmer still waited for the
    copy, which had not passed yet, so nothing was released.
  - 12:20:09 the copy PASSED. The programmer's dependencies were all
    satisfied -- but the programmer was SUPERSEDED, so there was nothing
    left to release.
- **THE DEADLOCK.** The INTEGRATOR -- the last owner of `index.html`,
  kept alive by v2.2.169 -- still waited for the programmer.
  `Subtask.is_ready` says a piece is ready when every dependency is
  PASSED, and a SUPERSEDED piece is not PASSED and never will be. So the
  integrator waited for a corpse for ever: the job could neither ship
  nor fail, and the evaluation timed out.
- **THE FIX.** Two rules, and they are the same rule as v2.2.132's,
  applied to the path v2.2.132 did not cover.
  - **A piece must not wait for a piece that no longer exists.** When
    the reconcile supersedes a piece, every surviving piece that depends
    on it gets that edge repaired: REDIRECTED to the current plan's
    piece that owns the file the dead piece claimed, or REMOVED when
    there is nobody to wait for.
  - **A piece whose dependencies are all satisfied must RUN.** The
    release used to happen only when a piece *became* PASSED. It now
    also happens after the edges are repaired, for every blocked piece
    of the job.
- **WHAT DOES NOT CHANGE.** A piece that is already SUPERSEDED is a dead
  branch, and the kernel leaves dead branches alone. A piece whose
  dependencies are all alive is not touched.
- `agentkernel/tests/test_v2171_the_piece_does_not_wait_for_a_corpse.py` --
  **4 of 7 checks fail on v2.2.170**, on the assertion and not on an
  import. The whole kernel suite is green on the new tree: **1667
  passed, 5 skipped**.
- **PROVEN LIVE, on the same job.** The deployed v2.2.171 build repaired
  the very job that deadlocked on the build before it -- `42a21ee4`, the
  Tico Coffee brew calculator:
  - `plan-reconcile: task 42a21ee4 -- piece 8f7ae957 no longer waits for
    a piece that no longer exists (1 edge(s) repaired)`
  - `release: piece 8f7ae957 (Integrate deliverable and report
    index.html to QC) was released -- every dependency is satisfied`
- **And it released a job that had been stuck for 47 HOURS.** The
  Northgate migration pack `040abc72` was released, handed to the QC and
  **DELIVERED** at 13:11:12, with a README on it (v2.2.167) and a
  deliverable that `GET /api/v2/threads/6d281e76bd44/deliverable`
  returns. The limitation this release was written against -- "a job left
  behind by an interrupted run keeps spinning" -- is now a FIXED
  limitation.
- **THE RULE.** A dependency is a debt, and a debt owed to a corpse is
  not a debt -- it is a lock on nothing.
- The story and the rule: [10.175].

## v2.2.172 -- 2026-10-26

**THE QC MUST RECORD WHAT IT JUDGED.**

Found LIVE, by the final measurement's own first brief, on the deployed
v2.2.171 build: the Tico Coffee brew calculator, job `020b839b`.

- **THE HOLE.** The Designer's visual spec was auto-failed by the
  **deterministic check** at 13:20:18 --
  `contains banned phrase: 'placeholder'; missing required section:
  'dimensions'; missing required section: 'on-asset text'` -- and the
  piece's `qc_content_hash` was **empty**. The piece the *model* QC had
  passed in the same job carried one (`2d6b8e33264a03d9fa2a83d51e2f58a1`).
- **WHY THE HASH MATTERS.** It is the answer to "did the worker redo the
  work?". The reader that asks that question ([10.129]) compares the file
  on disk with the hash the QC recorded. With no hash the reader had
  nothing to compare, said "I cannot tell", and let the hand-over gate
  hand the **rejected bytes** straight back to the QC:
  - 13:20:18 the visual spec is auto-failed (23972 bytes on disk)
  - 13:22:52 the revision is dispatched
  - 13:23:07 the file is handed to the QC -- UNCHANGED, mtime 13:20:18
  - 13:27:26 the second revision is dispatched
  - 13:27:37 the SAME bytes are handed to the QC again
- **THE PROOF THAT IT WAS THE HASH AND NOTHING ELSE** is on the same
  build, in the same log, minutes apart: when the *model* QC rejected a
  file for another job, the gate fired exactly as it should --
  `hand-off on disk REFUSED for be537754: the file at
  jobs/be537754-.../index.html is the version the QC REJECTED (content
  hash b552da428ec69f51a2ff35bceb53d674)`.
- **THE FIX.** The deterministic check is a QC too, so it records the
  content it judged.
  - **ONE fingerprint implementation.** `tools._qc_judged_fingerprint(ctx,
    sub, path)` computes the fingerprint of the content a QC judged for a
    piece. The model's QC verdict handler and the deterministic check
    both call it, with the **same arguments** as before, so the hashes
    already on disk stay comparable with the ones written from now on.
  - **The auto-fail writes the hash**, before it saves the piece, exactly
    as the model's QC does.
- `agentkernel/tests/test_v2172_the_qc_records_what_it_judged.py` --
  **4 of 8 checks fail on v2.2.171**, on the assertion and not on an
  import. The 4 that pass on both trees are the old cases that must not
  change: the deterministic check still auto-fails the piece, a revision
  that rewrote the file still hands over, a first draft is unaffected, and
  the model's QC still records the **same** fingerprint it recorded
  before.
- The story and the rule: [10.176].

## v2.2.173 -- 2026-10-26

**THE REFUSAL MUST BE CAPPED.**

Found LIVE, in the same container log, while reading the proof for
v2.2.172.

- **THE LOOP.** The [10.129] gate refuses to hand over the file the QC
  already rejected and tells the worker to redo the work. That is right.
  It was also a loop: `cf04de83` was refused **734 times** over 38
  minutes (09:54:46 -> 10:32:26, 599 distinct minutes), `be537754` 121
  times over 22 minutes, `a1c9c5c8` 77 times over 33 minutes. Every
  refusal is a turn, a model call and a message to a worker that was not
  changing its mind.
- **THE HOUSE ALREADY KNOWS THE RULE.** A correction the model ignores
  twice is not information; it is a loop. The same is true of the
  refusal -- and v2.2.172 would have moved the deterministic rejections
  into this same loop.
- **THE FIX.** The refusal is capped at **three**, and then the piece
  FAILS.
  - **The count lives on the PIECE**, in its notes, because the piece is
    the thing that is being asked again: the agent is recreated per turn,
    the piece is not. A cap that resets each turn is not a cap.
  - **At the cap the piece fails**, with the reason in its transition
    note, and the COO is told to re-plan it. A failed piece is a piece the
    COO re-plans, and a job with a failed piece can still finish. A
    refusal that repeats for ever is a job nobody is steering.
  - **The counter is registered** (`revision_handoff_refusal_capped`), so
    the count survives a restart. It is an INTERVENTION and not a
    statistic -- the kernel stopped a loop and the job's plan changed --
    so it belongs with `piece_failed_no_work`.
- `agentkernel/tests/test_v2173_the_refusal_is_capped.py` -- **4 of 7
  checks fail on v2.2.171**, on the assertion and not on an import. The 3
  that pass on both trees are the old cases that must not change: a
  revision that rewrote the file still hands over, a first draft is
  unaffected, and the first refusal does not fail the piece.
- **PROVEN LIVE, on the job that was looping.** The deployed v2.2.173
  build ran against the very job the old build refused **121 times** over
  twenty-two minutes -- `eb924c27`, the Drip Dash job:
  - `14:24:12 hand-off on disk REFUSED for eb924c27: the file at
    jobs/eb924c27-.../index.html is the version the QC REJECTED (content
    hash fecafb001a6004fc2edd1cccad2848bb)`
  - `14:24:17 hand-off on disk REFUSED for eb924c27: ...`
  - `14:24:30 hand-off on disk REFUSED for eb924c27: ...`
  - `14:24:30 hand-off on disk REFUSED and CAPPED for eb924c27: the worker
    did not redo the work the QC asked for after 3 refusals (the file on
    disk is still the version the QC rejected) -- failing the piece so the
    COO can re-plan it`
  - **Three refusals, and then the piece fails.** The same gate, the same
    file, the same rejected bytes -- and this time the loop ends in a state
    somebody can act on.
- **AND ON THE FINAL MEASUREMENT'S OWN JOB, WHERE IT WAS NEEDED.** The
  final run's first brief -- the Tico Coffee brew calculator, job
  `fb9bc825` -- hit the exact shape the cap was built for:
  - the Programmer wrote `index.html` and not `app.js`, and the QC
    rejected it: "app.js is MISSING from the deliverable. The
    package/manifest lists only 3 files"
  - the revision wrote `app.js` (7477 B), and the QC rejected it again for
    real defects: "BUG -- the bean line is never rendered (the Bean
    dropdown has no effect)"
  - the second revision did NOT change `app.js`, so the hand-over was
    refused -- and then CAPPED: the piece failed, and the COO was told to
    re-plan it
  - The guard was right every time. What changed is that the loop now
    ends.
- The whole kernel suite is green on the new tree: **1682 passed, 5
  skipped**.
- The story and the rule: [10.177].

## v2.2.174 -- v2.2.274 -- 2026-10-27 to 2026-10-29

**ONE FILE, ONE OWNER, ONE PIECE.** A hundred versions, one story.

This batch was written on 2026-10-27 to 2026-10-29, proved against the
customer's live jobs -- the Neuragreet job `13f6a6c9` and the LumiGreet
job `8d350c8a` and `69d124c5` -- and then LOST: the working tree was
hidden from `git status`, so the next session saw a clean tree and a
release four months of work away from the one that was live. It was
recovered on 2026-11-10 and is released here as one batch, because a
hundred versions that fix one story are one story. [10.178]

- **The file rule.** A file belongs to exactly ONE piece. The piece
  carries the hash of the ONE file the QC judged, not of the set
  (v2.2.174); a file a RUNNING piece owns is IN FLIGHT and not owed
  work (v2.2.202); "your deliverable" means a file THIS PIECE owns, and
  one piece does not own four files (v2.2.212, v2.2.213); the files NO
  piece owns are OWED and go in the plan, and the panel says so
  (v2.2.225, v2.2.229); the folder is the JOB's folder and there is ONE
  key for "the same file" (v2.2.242); ONE file, ONE piece in the plan
  (v2.2.243); a new piece for a file TAKES the file from the piece that
  had it (v2.2.263); and the deliverable is what SHIPS -- the file list
  IS the deliverable, the dependency tree is not, a declared file ships
  even when its name is hidden, and a request that names the file gets
  the file (v2.2.268, v2.2.272, v2.2.273, v2.2.274).
- **The caps.** Backoff on the give-up path (v2.2.200), a piece that
  just started is not a stall (v2.2.201), the output cap (v2.2.207), a
  piece is never handed to an orchestrator (v2.2.209), a burst of
  refusals is ONE refusal (v2.2.226), new work gets a fresh budget
  (v2.2.227), the turn must END WITH ITS FILE (v2.2.246), the worker
  may not explore instead of writing (v2.2.247), the redo ask is told
  ONCE and it is true (v2.2.253), and the reads are counted and budgeted
  (v2.2.264).
- **The truth.** The notes live in the message and survive the chain
  (v2.2.204), every declared tool call gets an answer (v2.2.236), the
  reviewer's verdict is about the reviewer's bytes (v2.2.237), the brief
  must not say something that is not true (v2.2.239), the model must SEE
  the refusal before the turn ends (v2.2.250, v2.2.255), the reviewer's
  notes are the reviewer's notes (v2.2.258), and a turn the kernel ended
  on purpose is not a stuck turn (v2.2.262).
- **The production bar** -- one rule, and it is a delivery gate
  (v2.2.219, v2.2.223, v2.2.234) -- and **NO HUMAN IN THE LOOP**: the
  CEO decides, not a person (v2.2.244).
- **AND THE BATCH'S OWN HOLE, FIXED HERE.** It added five modules the
  deploy manifest did not carry, so the running container would have
  imported the OLD tree or died on the import:
  `agentkernel/agentkernel/production.py` (imported by `static_check.py`),
  `control-plane/app/backup.py` (imported by main.py's backup loop),
  `auto_brief.py` and `pdf_text.py` (the new-job route and the PDF
  reader) and `reviews.py`. The drift check could not see them: it
  scans the KERNEL package, and the control plane's `app/` directory was
  never scanned. All five are in the manifest now.

## v2.2.275 -- 2026-11-10

**THE CONVERSATION BELONGS TO THE JOB.**

Found LIVE, by the customer, on the deployed product: a finished job
whose conversation tab AND log tab both said "Nothing has been said on
this job yet". A lie -- the company's message log ROTATES at 64 MB, and
on the live product both generations (37 MB and 65 MB) held ONE job's
messages, so 358 of 359 jobs read as silent. The endpoint's own
docstring promised "the response says so rather than pretending" and
carried no note at all. [10.179]

- The kernel writes every published message to
  `<job folder>/conversation.jsonl`, next to the deliverable, where
  nothing rotates it away. The cap is 32 MB, and a cut is NAMED.
- The reader reads the job's file FIRST, then the log tail, merges the
  two in publish order and drops the duplicates by message id.
- The response carries `conversation_available` and a `note`, with three
  honest answers: the conversation is whole; the conversation was cut;
  the conversation could not be read in full. A job that has not said
  anything yet is NOT a loss, and is not dressed as one.
- `agentkernel/tests/test_v2275_the_job_keeps_its_own_conversation.py`
  -- **4 of 7 checks fail on the pre-fix tree**, on the assertion and
  not on an import.
  `control-plane/tests/test_v2275_the_job_keeps_its_own_conversation.py`
  -- **6 of 7 fail on the pre-fix tree**, on the assertion.

## v2.2.276 -- 2026-11-10

**THE QUALITY BAR IS A PROMISE MADE BEFORE THE WORK STARTS.**

Asked for by the customer, in their own words: "the quality score of a
job should default to 0.90 and be changeable by the user before the job
is submitted. A (0.60 / 1.00) for a finished job should only be
acceptable if that is what is defined at the outset". [10.180]

- The bar is stored as it was CHOSEN (`Thread.quality_bar`, nullable: a
  row that predates the feature made no promise) and the thread carries
  the bar in force as well (`effective_quality_bar`, default **0.90**).
- It is chosen at the outset -- `POST /api/v2/threads` takes it -- and
  may be patched only BEFORE the job is dispatched (409 after).
- It travels with the work: into the job spec, into the COO's delegation
  text, into the brief every piece is measured against, and into the
  job's README.
- The finished job is read AGAINST it: the score endpoint returns
  `quality_bar` and `meets_bar`, and an UNSCORED job has no verdict --
  `meets_bar` is null, because "not scored yet" is not "below the bar".
- The dashboard shows the score as "0.60 / 0.90" with one plain
  sentence, and an unscored job shows the bar and NO score.
- `control-plane/tests/test_v2276_the_quality_bar.py` -- **all 11 checks
  fail on the pre-fix tree**, on the assertion and not on an import.
- The whole kernel suite is green: **2032 passed, 6 skipped, 23
  subtests**. The control plane's own suite: **444 passed**. CI: every
  step green.

## v2.2.277 -- 2026-11-10

**THE KERNEL'S OWN FILES DO NOT MAKE A JOB FINISHED.**

Found LIVE by the FINAL measurement's own first brief -- the customer's
own Neuragreet brief -- on the build that ships. The job was DELIVERED
at 385 seconds with an EMPTY package (zero files), and the pieces that
were about to write the deliverable were dropped as events for a
"terminal" task. The log said why: "no subtasks but 1 workspace file(s)
found ... has all 1 deliverable file(s) on disk ... Auto-delivering".

One file -- and it was `conversation.jsonl`, the kernel's own transcript,
which v2.2.275 puts in the job folder next to the deliverable. The plan
had not landed yet (the COO submitted it eight seconds later), so the job
had no pieces and the watchdog's fallback counted the folder.

The package already knew which names are the kernel's own
(`package.EXCLUDED_NAMES`, v2.2.175 -- the list that keeps the
transcript out of the customer's archive, written for the same reason on
2026-10-27). The watchdog was the SECOND reader of that list, and the two
disagreed. Now it is one list and one meaning. [10.181]

`agentkernel/tests/test_v2277_the_kernels_own_files_do_not_make_a_job_finished.py`
-- **2 of 4 checks fail on the pre-fix tree**, on the assertion and not
on an import. The 2 that pass on both trees are the old cases: a job
whose own output file is on disk still ships.

## v2.2.278 -- 2026-11-10

**THE JOB'S OWN CONVERSATION IS NOT THE WORK.**

Found LIVE by the FINAL measurement's own Neuragreet job (5b317440), on
the build that ships -- the second defect that v2.2.275 introduced. The
COO read `conversation.jsonl` (the job's own transcript, which v2.2.275
keeps next to the deliverable so the customer can always read it) and
got **28,158,740 bytes**. The read RESULT is a message, so the
conversation grew by the size of the read: **51,342,384 bytes** in three
minutes, and the second read was 12,322,218 bytes. The job's own
transcript was eating the job.

The transcript is the kernel's file; the customer's file is the one the
plan named. An agent that reads the transcript gains nothing -- the work
is in the brief and in the plan -- and the read is recorded, so the file
grows by the size of the read and the next read is bigger. So
`read_file` refuses the JOB's transcript, with a reason and with what to
do instead, the way an absolute path outside the company is refused. It
is precise: a customer file that happens to be called
`conversation.jsonl` is still readable. [10.182]

`agentkernel/tests/test_v2278_the_job_own_conversation_is_not_the_work.py`
-- **2 of 4 checks fail on the pre-fix tree**, on the assertion and not
on an import. The 2 that pass on both trees are the old cases: the
deliverable is still readable.

## v2.2.279 -- 2026-11-11

**THE HAND-OVER GATE RUNS WHEREVER A HAND-OVER HAPPENS.**

Found LIVE by the FINAL measurement's own drip-arcade brief (company
`178ad5f5cb64`, job `49fcbc7e-b916-45ab-812c-48ac93543ea9`), on the build
that ships. The QC rejected the Designer's visual design specification --
seven contrast ratios with the WCAG formula and their true values, and the
geometry of the Start-game button band -- and the revision piece
(`2d79175b`) was dispatched to redo it.

The job's own transcript says what happened next:

```
1794329119.087  HARNESS  -> Designer  "This is a REVISION. The file at
                                  ... is still the version the QC REJECTED
                                  ... Redo the work: ..."
1794329119.088  Designer -> QC       "Deliverable ready for review."
```

The worker was told, in the same millisecond, to redo the work -- and it
handed the file over instead. The file was never rewritten (mtime
1794328562, 33,077 bytes, still carrying `1.50:1` and `1.44:1`), the QC
passed it with the notes `placeholder`, and the job shipped a specification
the QC had already refused.

Why the gate did not fire: the kernel has TWO hand-over paths, and only
one had the gate. The AUTO hand-off (`agent.py::_hand_off_code_deliverable`)
asks "is the file on disk the version the QC rejected?" -- and refused,
correctly, in the transcript above. The EXPLICIT hand-over
(`tools.py::_send_message`, where the worker calls `send_message(to="QC")`
itself) checked NOTHING. The worker chose the second one.

So the reader, the counter and the refusal writer now live in ONE place
(`tools.py`), and every path that hands over asks them: the hand-over is
refused, the reviewer is never asked to rule on bytes it has already
refused, a pass on those bytes is refused as well, and the refusal cap
(v2.2.173) counts a refusal wherever it happened -- and still ends in a
STATE. [10.183]

`agentkernel/tests/test_v2279_the_handoff_gate_runs_wherever_a_handoff_happens.py`
-- **7 of 8 checks fail on the pre-fix tree**, on the assertion and not on
an import. The check that passes on both trees is the old case: a worker
that really redid the work is still handed over, and still passed.

## v2.2.280 -- 2026-11-11

**A PASS MUST CARRY A REASON.**

Found LIVE in the same job. The QC's own verdict, at 1794329800:

```
QC -> CEO   response
  verdict: pass
  notes:   placeholder
```

`placeholder` is not a reason: it is the word a document leaves behind when
the author did not write it -- and it is ALSO the word the kernel bans
from a deliverable (every role card bans it in the files a piece owns). So
the QC accepted the work with the one piece of text that means "nothing was
written here", the piece passed, and the job's notes then claimed "both
round-1 must-fixes are addressed" about a file that still carried
`1.50:1` and `1.44:1`.

A verdict is a claim about CONTENT, so a pass must name what was checked.
The kernel refuses a pass whose notes are empty or name nothing
(`placeholder`, `ok`, `n/a`, `none`, `approved`, `tbd`, ...) and says what
to do instead: rule again, with notes that name what you checked against
the brief. The check lives in `_record_qc_verdict`, so the tool path and
the older message path cannot disagree, and a refused pass is never
published to the CEO as a verdict. A FAIL is left alone -- a rejection
needs no reason to stand. [10.184]

`agentkernel/tests/test_v2280_a_pass_must_carry_a_reason.py` -- **7 of 8
checks fail on the pre-fix tree**, on the assertion and not on an import.
The check that passes on both trees is the old case: a pass with a real
reason is still recorded, and the CEO is still told.

## v2.2.281 -- 2026-11-11

**THE THREAD'S STATE FOLLOWS THE JOB.**

Found LIVE in the same job. The job's own state file said `qc_review`; the
thread row said `working:failed`. The customer looked at the dashboard and
asked the only question a customer asks: "the job says failed -- why
doesn't it work?"

The state the customer sees was composed from two sources: the JOB's own
state (`tasks.json`) and the last `task_event` in the message tail. The
job's own state is the truth about where the job is; the event tail is a
notification about where it WAS. They drifted apart, and the tail won: the
QC rejected a piece, the job moved to `failed` and published an event; the
COO re-planned the piece and the job moved on to `qc_review` -- and THAT
move published no event, because the phase change that follows a hand-over
to the reviewer is made in code, not through the model's `update_task`
call. The row was then never corrected: the state was written when the
piece failed, and nothing moved it when the piece passed.

So the phase comes from the JOB, and the event tail is the fallback for a
job whose own state cannot be read at all. The in-flight state is the
plain `working` (v2.2.265 already decided that shape), and the phase is
reported next to it as `legacy_task_state`. [10.185]

`control-plane/tests/test_v2281_the_thread_state_follows_the_job.py` -- **4
of 6 checks fail on the pre-fix tree**, on the assertion and not on an
import. The 2 that pass on both trees are the old cases: a job that really
failed still says `failed`, and a delivered job still says `done`.

## v2.2.282 -- 2026-11-11

**A JOB FOLLOWS ITS COMPANY.**

Found LIVE, in the customer's own work. The customer's LumiGreet job
(`8d350c8a`) was dispatched on 2026-11-10 to the company `cd08aa95e7e7`.
That company was then RECREATED -- the box went down, the stack came
back, the company was replaced -- which gave the job a new sibling
company and left the job itself in the old volume. The old company was
marked `superseded`, and boot recovery skips a superseded company. So the
job could not be resumed, its files could not be seen, and nothing said
so: it simply sat there, parked, for ever.

The recreate carried over the CONVERSATION and nothing else. The jobs --
`tasks.json`, the workspace, the files already written -- stayed in the
old volume.

Three parts, one rule:

* a RECREATED company inherits its jobs: they are copied into the new
  volume BEFORE it starts, so it boots with the work and the kernel's
  own boot recovery resumes it (a parked job included);
* the jobs STRANDED by an earlier recreate are ADOPTED at boot, before
  the companies start: they are copied into the live company and the
  threads that named the old company are re-pointed at the live one;
* the RESUME follows the chain: a thread whose company was replaced
  resumes against the company that replaced it.

Every rule is idempotent, because the adoption runs at every boot: a job
already in the live volume is not copied again, and a record already
there is not overwritten (the newer record wins).

One trap worth naming: the company database has a THREAD-SCOPED session,
and closing it detaches every object the CALLER is holding. The first
version of this fix closed the caller's session inside a helper, and the
recreate's "mark the old company superseded" write was silently lost.
The old tree's own test caught it. [10.186]

`control-plane/tests/test_v2282_a_job_follows_its_company.py` -- **4 of 4
checks fail on the pre-fix tree**, on the assertion and not on an import.
The old tree carried over `log.jsonl` and nothing else, dropped the
stranded job, and posted the resume at the dead company.

## v2.2.283 -- 2026-11-11

**A LATE ANSWER IS AN ANSWER.**

Found LIVE, in the FINAL measurement's own Neuragreet brief. The CEO
fanned out to Sales and CFO; both made their first tool call within a
minute, but the model calls carrying their VERDICTS were slow, and the
barrier window closed at +480 s. The kernel auto-delegated to the COO
with "Sales did not respond in time / CFO did not respond in time" --
which was not true -- and dropped the answers that landed seconds later.
The CEO had to notice the gap and forward the recovered verdicts by
hand, twenty seconds later, in a message titled "PLAN INPUT ADDENDUM".

So the kernel made the CEO do by hand the work the kernel should have
done, and told a lie while doing it.

Now a reply that arrives after its barrier closed is still an answer: the
barrier's record is corrected to hold the REAL reply, the PLANNER is
told (it is already planning and must not plan without a verdict the CEO
asked for), and the timeout text says what happened -- the role "did not
answer within the window", not "did not respond in time". A reply that
arrived inside the window is untouched: it is part of the delegation
already. [10.187]

`agentkernel/tests/test_v2283_a_late_answer_is_an_answer.py` -- **3 of 4
checks fail on the pre-fix tree**, on the assertion and not on an import.
The check that passes on both trees is the old case: a reply that arrives
in time is part of the delegation, not an addendum.

## v2.2.284 -- 2026-11-12

**ONE JOB, ONE HOME.**

Found LIVE, in the customer's own LumiGreet job. The adoption (v2.2.282)
copies a stranded job into the replacement of EVERY superseded company
that held a copy of it -- so a job that had travelled through two
recreates landed in two live company volumes at once. Two companies
working the same customer's file is not a recovery: it is two companies
that both believe they own it, and neither can finish it, because the
other one is also writing to it.

The home of a job is now decided by the THREAD that carries it: the
customer asked for the job in a conversation, and that conversation
names the company the job belongs to. A job whose thread names another
live company is NOT copied here. And the thread follows its job -- a
thread whose job lives at another company is re-pointed at THAT company,
not at the replacement of the one it used to name. [10.188]

`control-plane/app/adoption.py` -- the adoption is still idempotent: a
job already in the live volume is not copied again, and a record already
there is not overwritten.

## v2.2.285 -- 2026-11-12

**A REVIVED PIECE NEVER CRASHES THE REVIVE.**

Found LIVE, in the customer's own LumiGreet job. One piece of it
(`f128b7ae`) has a SPEC THAT IS A STRING -- the model's own sentence,
stored where a spec belongs:

    URGENT - the manifest still on disk is the OLD rejected revision.
    Overwrite it now with write_file(...)

The resume reads every piece's spec to work out which files the job
still OWES, and it read it with a bare `.get`:

    (getattr(sub, "spec", None) or {}).get("output_path")

A string has no `.get`. So the read raised `AttributeError: 'str' object
has no attribute 'get'` and the WHOLE REVIVE died -- every piece of
every job in that company stopped being revived. The exception was
swallowed one level up, so the customer's resume returned `{"resumed":
true}` and NOTHING HAPPENED: the job sat with all 28 of its files on
disk and could not be finished.

The reader that never raises already existed -- `paths.piece_spec`
(v2.2.266) -- and this call site had simply never been moved onto it.
Now it has, and so have the other unsafe readers: six in `tools.py` and
one in `changes.py`. [10.189]

`agentkernel/tests/test_v2285_a_revived_piece_never_crashes_the_revive.py`
-- **both checks fail on the pre-fix tree**, on the assertion and not on
an import, with the live error in the message.

## v2.2.286 -- 2026-11-12

**ONLY A ROLE THAT CAN WRITE OWNS A PIECE.**

Found LIVE, in the customer's own LumiGreet job: 2,440 pieces, 792 of
them SUPERSEDED, 1844 carrying a `supersedes` link -- and ALL 28 of the
job's declared files on disk, none of them empty. The work was DONE and
the job could not close.

The log shows the loop, once per round:

    hand-off on disk REFUSED ... the worker wrote nothing this turn
    hand-off on disk REFUSED and CAPPED ... after 3 refusals
    plan-reconcile: superseded 1 orphan piece(s)

**THE CAP WAS COUNTED PER PIECE.** The COO re-plans the same file as a
FRESH piece, and a fresh piece starts at zero -- so three refusals fail
one piece and the next three fail the next piece, for ever. The cap
never bounded the JOB. It is now read across the whole job for the
SAME FILE: a file that has been refused three times is a file the job
has had its chances on, whichever piece was holding it that time.

**A PROVIDER REFUSAL IS NOT THE WORKER'S FAULT.** MiniMax was
answering HTTP 429 ("Token Plan rate limit reached"), so the worker
never got a turn and never had the chance to rewrite the file. Counting
that against the worker charges the customer for the provider's rate
limit. A provider-caused refusal is recorded (it happened) and counted
SEPARATELY, and the worker is told the truth: "This is not your doing."

**A PIECE THAT OWNS A FILE MUST BE OWNED BY A ROLE THAT CAN WRITE.**
Eight pieces were assigned to QC -- the REVIEWER, which has no
`write_file`. Such a piece can never produce its file, so it can only
fail, and the job spins on it. `create_subtask` had NO check at all; it
has one now, and the answer lives in the same table that hands the tools
to the role, so the gate and the grant cannot disagree. The change
request path copies the original piece's role onto the revision, so it
re-reads the role too. [10.190]

`agentkernel/tests/test_v2286_only_a_role_that_can_write_owns_a_piece.py`
-- **6 of 10 checks fail on the pre-fix tree**, on the assertion and not
on an import. The four that pass on both trees are the old cases: a
worker's own refusals still count, a piece that owns no file is not
gated, a role that can write keeps its piece, and the plan still refuses
an orchestrator's piece.

## v2.2.287 -- 2026-11-12

**A THROTTLE, NOT A HAMMER.**

Found LIVE, on the deployed product. MiniMax answered:

    Error code: 429 - Token Plan rate limit reached: Upgrade your Token
    Plan or switch to pay-as-you-go API usage. (2062)

and the kernel's only answer was to RETRY it -- `2 ** attempt` seconds,
four attempts -- which is the one thing the provider said not to do.
MiniMax's own words for error 2062 are: "Please lower your request rate
and concurrency and retry." Every agent in the company calls the SAME
provider with the SAME key, so the limit that matters is the limit on
the KEY: twenty agents each retrying in one second is twenty requests
in one second.

So the CLIENT slows down before the provider has to refuse: a RATE
WINDOW (at most N requests per 60 seconds, per provider) and a
CONCURRENCY CAP (at most N requests in flight, per provider). A call
that finds the window full WAITS for a slot. A 429 or a 2062 backs off
INSIDE the client -- 15 s, capped at 120 s -- so the agent's own retry
loop finds the throttle already satisfied. The penalty sits on the
shared throttle, so the whole company pauses instead of every agent
discovering the limit on its own.

The limits MiniMax publishes for MiniMax-M3 and MiniMax-M3.1-Flash are
RPM = 200 and TPM = 10,000,000. The kernel counts REQUESTS: the client
cannot know a prompt's token count before it sends it, so the token
ceiling stays with the provider and the request ceiling is held where it
CAN be.

`classify_provider_error` keeps its four verdicts -- a rate limit is a
TRANSIENT failure that deserves a LONG wait, and the classifier cannot
say "long", so the throttle asks its own question (`is_rate_limit_error`)
and does the waiting. `AGENT_PROVIDER_RPM=0` switches the window off:
zero means OFF, not "send nothing". [10.191]

`agentkernel/tests/test_v2287_a_throttle_not_a_hammer.py` -- **8 of 9
checks fail on the pre-fix tree**, on the assertion and not on an import.
The check that passes on both trees is the contract that must not move:
the classifier still answers four verdicts.

## v2.2.288 -- 2026-11-12

**A STALE PARK MARKER IS NOT A MARKER.**

Found LIVE, in the customer's own LumiGreet job. Its task record carried:

    state           = qc_review
    parked_provider = minimax
    parked_at       = 1793...

Two facts that cannot both be true. The job was not parked -- it was
waiting for a verdict on a file -- and the marker was never cleared,
because the watchdog only ever looked at jobs whose state **is**
`parked`. So a job that moved on kept the marker the park left on it.

And the marker is what the dashboard reads. So the customer saw a job
that says it is waiting for MiniMax, on a job that is waiting for a
reviewer, and the two answers disagree.

A marker is a fact about a job that is parked, and it is only true while
the job is parked. A job that is not parked and still carries the marker
has the marker taken off it. The watchdog does not touch anything else
about the job. [10.192]

`company-image/tests/test_v2288_a_stale_park_marker_is_not_a_marker.py`
-- **1 of 3 checks fails on the pre-fix tree**, on the assertion and not
on an import. The two that pass on both trees are the old cases: the
watchdog touches nothing else about a job that is not parked, and a job
with no marker is left alone.

## v2.2.289 -- 2026-11-12

**ONE KEY FOR THE SAME FILE.**

Found while proving the v2.2.286 cap on the customer's own job. The cap
is per FILE, and the key it used was the file's **NAME**. The house has
ALREADY been burned by that, on this very job: [10.242] (v2.2.242) fixed
the same mistake for the ownership reader, because
`backend/src/config.ts` was never the same file as `config.ts`, and a
piece that wrote one of them owned NOTHING.

So the cap used a second, worse answer to a question the kernel already
answers once. `frontend/index.html` and `public/index.html` are TWO
files, and a job that has both would give up on one of them because the
other was refused -- a false cap, on a file that has had no chances of
its own.

The cap now reads the key through `paths.job_relative_name`, the reader
v2.2.242 put in place: the path INSIDE the job folder. The live
spellings it has to cover were read off the customer's own job -- 805
pieces spell their file `jobs/<task_id>/<rel>`, 65 spell it the same way
in `deliverable_path`, and 4 spell it as the bare job-relative path --
and all three read as the same key. [10.193]

`agentkernel/tests/test_v2286_only_a_role_that_can_write_owns_a_piece.py`
-- **1 of 11 checks fails on the pre-fix tree**, on the assertion and
not on an import.

## v2.2.290 -- 2026-11-12

**THE KERNEL PROMISES, AND NOW IT ASKS.**

The customer's LumiGreet job (`8d350c8a`) could not ship for nine hours.
The company log holds **416,606 lines** and the whole of the story is in
four of them.

The kernel fails a piece "so the COO can re-plan it". That sentence
appears **four times**. The COO was asked to re-plan: **zero times**. The
ship gate logged `auto-deliver: task 8d350c8a has FAILED subtask;
skipping` **ninety-one times** -- every fifteen seconds -- and each time
it found the job blocked by a failed piece and asked nobody. The COO sat
in `run[COO]: waiting for event` the whole time.

So the job could neither ship nor fail. The three failed pieces owned
files no live piece owned, the plan was locked, and nothing was ever
asked to unlock it.

- The gate that finds a job blocked by a failed piece now **asks the COO
  to re-plan it** -- with the failed piece ids, the failure notes
  verbatim, the `output_path` each replacement must reuse, and the plan
  items ready to be copied into the next `submit_plan` call.
- It asks **once per window**, not every fifteen seconds, and the count
  is **durable**: the bus is recreated, and a cap that resets on a
  restart is not a cap.
- **The cap ends in a STATE.** After `AGENT_REPLAN_MAX` asks (3) the job
  **FAILS with the truth** -- the pieces that are still owed, named -- so
  the customer is not left waiting for a delivery that is never coming.
- The request is built in **ONE place**, and the stall watchdog asks the
  same question through it. [10.194]

`agentkernel/tests/test_v2290_the_kernel_asks_the_coo_to_replan.py` --
**5 of 7 fail on the pre-fix tree**, on the assertion and not on an
import.

## v2.2.291 -- 2026-11-12

**THE FILE IS THE PATH INSIDE THE JOB FOLDER.**

The customer's job had **two** failed pieces that owned the same file --
`backend/migrations/001_initial.sql` (`28041195` and `df68c9a0`) -- and
the ship gate skips a job that has a failed piece. So the job needed a
re-plan, and the re-plan could never work: the plan lock decides "is
this a revision?" by comparing the plan's `output_path` with the failed
piece's path **BY BASENAME**, and it stopped at the **FIRST** match.

One file, several failed attempts, one match: the plan was taken for a
revision of the first, and the second stayed FAILED for ever.

- The comparison now uses the one key the rest of the kernel uses
  (`paths.job_relative_name`, v2.2.242): the path **inside the job
  folder**. `backend/migrations/001_initial.sql` and
  `seed/001_initial.sql` are two files.
- **Every** failed piece that owned the file is replaced, not just the
  first one -- the reader is `tools.failed_pieces_for_a_file`, one reader
  for one contract, and the list is ordered oldest first so the LAST
  attempt is the direct predecessor. [10.195]

`agentkernel/tests/test_v2291_the_file_is_the_path_inside_the_job_folder.py`
-- **8 of 8 fail on the pre-fix tree**, on the assertion and not on an
import.

## v2.2.292 -- 2026-11-12

**THE ASK IS CAPPED, AND THE CAP ENDS IN A STATE.**

The kernel has three asks that tell a worker its deliverable is wrong:
"which file is owed" (capped), "write it again" (capped), and "your
deliverable does not hang together" (**uncapped**). The third one told
the worker the same sentence about the same set every two seconds for
nine hours -- 171 of those lines in the company's log.

- The count is on the **JOB**, per file, per round, in the same module
  that counts the other two asks -- one reader, one writer, one
  contract.
- At the cap the piece **FAILS**, so the COO re-plans it. A failure is a
  plan somebody can see; a refusal that repeats for ever is a job nobody
  is steering. [10.196]

`agentkernel/tests/test_v2292_the_ask_is_capped_and_says_what_is_wrong.py`
-- **3 of 5 fail on the pre-fix tree**, on the assertion and not on an
import.

## v2.2.293 -- 2026-11-12

**THE ASK SAYS WHAT IS WRONG, IN THE DELIVERABLE'S OWN TERMS.**

The "does not hang together" ask ended with three sentences about a **web
page**: "Every class the page uses must have a rule in the stylesheet,
every selector the script queries must exist in the page, and the page
must load only files that are part of the deliverable."

The customer's deliverable is a **TypeScript API and a PostgreSQL
schema**. It has no page and no stylesheet, so the advice was not merely
useless -- it was a sentence about a product that does not exist.

- The ask now carries the **problem** and nothing else. The problems
  name the file (v2.2.295), so the worker knows what to write. [10.196]

## v2.2.294 -- 2026-11-12

**ONE SHIPPER.**

The customer's job had **27** pieces marked `final` -- every revision
inherited the flag -- and **two** of them were live: `1ae1ff7a`
(`backend/src/worker.ts`) and `c10bc214`
(`infra/compose.production.yaml`).

The rule that reads "the piece the plan marked final is the piece that
ships the set" therefore said BOTH of them ship the set. So both owned
all 28 declared files, so a problem with the set was reported to BOTH of
them, and neither of them was the shipper anybody could name.

- When the plan names **more than one live shipper**, the v2.2.160 rule
  decides: the **LAST live claimant** ships, because the shipper
  assembles last.
- A piece that is superseded or failed is **never** the shipper -- it
  will never write another byte.
- A plan with zero or one live final piece behaves exactly as before. [10.197]

`agentkernel/tests/test_v2294_one_shipper.py` -- **3 of 6 fail on the
pre-fix tree**, on the assertion and not on an import.

## v2.2.295 -- 2026-11-12

**THE PRODUCTION BAR NAMES THE FILE.**

The customer's deliverable declared 28 files. One of them --
`backend/src/server.ts` -- was **forty-seven bytes** of
`/* draft placeholder - replaced immediately */`.

The production bar was RIGHT: the set had no proof of a server
component. But the finding said only "the deliverable has no proof of a
server component" -- a statement about the whole set with no file in it.
A finding that names no file is a problem with the set, and only the
piece that ships the set can fix it -- so it went to the shipper, which
could not do anything with it, because **the file it had to write was
never named**.

- Every component now names the **declared file** that must carry its
  proof (`production.component_carrier`, one reader for one contract),
  and the finding carries that file. So the finding reaches the piece
  that owns it, and the shipper is told which file to write.
- A component with no declared file to carry it stays a statement about
  the set, exactly as before. The bar is not lowered. [10.198]

`agentkernel/tests/test_v2295_the_production_bar_names_the_file.py` --
**8 of 13 fail on the pre-fix tree**, on the assertion and not on an
import.

## v2.2.296 -- 2026-11-12

**A RENDER IS NEVER WRITTEN OVER A FILE THE JOB DECLARED.**

The customer's job had been stuck in `qc_review` since the boot
recovery brought it back, and the reviewer's note said why -- in the
reviewer's own words:

> Blocked: no write_file/read_file tool exposed to this worker; cannot
> author the compose.yaml deliverable. Awaiting owner/tool re-enable.

The reviewer was RIGHT, and the reason was in the job's own front door.
The deliverable contract declares 28 files and its **entry** is
`compose.yaml`. `compose.yaml` on disk is **96,114 bytes of JPEG** --
the image provider's own AIGC metadata is inside it -- and it has been
that way since the job's FIRST shipped version (`.versions/v1/
compose.yaml`, 85,242 bytes of JPEG). Every existence check passed: the
file was there, and it was not empty.

The mechanism, read off the deployed build:

- `image_generate` saves its render under `_declared_render_name` --
  the contract's name, which is the job's **ENTRY**;
- the job's entry is `compose.yaml`, which is **code**, so a picture was
  written over the job's front door;
- `_conform_render` -- the step that exists precisely to make a file
  agree with its name -- read `EXTENSION_FORMATS.get(".yaml")`, found
  nothing, and concluded there was nothing to do. v2.2.125 fixed this
  shape in the other direction (a file named `.png` holding JPEG bytes);
  the reverse was not covered at all;
- the declared-file check asked "is the file on disk?" and never asked
  "is the file on disk **the file the job declared**?".

- A render may only be saved under a name that **claims to be a render**
  (`imagecheck.EXTENSION_FORMATS`, one reader for one contract). A job
  that asks for one picture (`poster.png`) is unaffected -- v2.2.124
  stands. A web app whose entry is `compose.yaml` is not: the render
  keeps its own name, and the model is **told why**, so it does not go
  looking for its render in a file that was never going to hold it.
- `_conform_render` now covers the direction it did not: image bytes
  under a name that does not claim an image are renamed after the
  truth, and the declared file they were wearing is then **missing** --
  which is the truth, and the customer is told.

## v2.2.297 -- 2026-11-12

**THE DECLARED-FILE CHECK READS THE BYTES.**

A file that is on disk is not automatically the file the job declared.
The check now asks the question in the direction that hid the most: a
file whose **name** says "code" and whose **bytes** say "picture".

- A declared file whose name claims text and whose bytes are an image
  is **owed**: the worker is told to write it, and the log says why,
  naming the file and the truth. The check that the reviewer and the
  delivery gate both use is `tools._missing_declared_files` -- one
  reader, so the two cannot disagree.
- The rule is deliberately narrow: a name with **no** extension is not a
  lie, it is a file with an odd name, and the kernel does not invent a
  contract the brief did not ask for. A real `compose.yaml` and a real
  `icon.png` are not owed, exactly as before.

`agentkernel/tests/test_v2296_a_render_is_not_written_over_a_declared_file.py`
-- **4 of 11 fail on the pre-fix tree**, on the assertion and not on an
import. The seven that pass on both trees are the old cases: a job that
declared a picture still gets that picture's name, a render under its
own image name is not moved, and a real declared file is not owed.

## v2.2.298 -- 2026-11-12

**THE READER CRASHED ON A PICTURE.**

The customer's job still could not ship, and the reason was in the
company's own log: **77 UnicodeDecodeError tracebacks**, **93
"stuck-on-errors" events**, and **988 superseded pieces**.

```
Traceback (most recent call last):
  File ".../agentkernel/tools.py", line 10040, in _read_file
    content = p.read_text(encoding="utf-8")
UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0
```

The file every one of them read was the job's **ENTRY** -- `compose.yaml`,
a JPEG (v2.2.296 is why it is a JPEG). So a worker told "redo this
file" read the file, got an **exception** instead of an answer, wrote
nothing, and its piece failed. The QC could not rule on it either. And
the kernel told the model `UnicodeDecodeError: 'utf-8' codec can't
decode byte 0xff` -- a fact about the **codec**, not about the file the
model has to write.

v2.2.160 already fixed this shape for a FOLDER ("asking for one must
not CRASH the reader"). A file that is not text is the same shape.

- The read never raises. A file that is not UTF-8 is said out loud, and
  when it is an image the kernel says **which image** -- the reader
  already knows (`imagecheck` is the one reader).
- The note **names the file** (v2.2.295): a correction that names no
  file cannot be acted on, and this one has to be acted on -- the file
  has to be written again.
- Reading a text file is unchanged.

## v2.2.299 -- 2026-11-12

**A REVIVED JOB GETS A FRESH SET OF ASKS.**

The re-plan counter (v2.2.290) is DURABLE, and it must be: a cap that
resets on a restart is not a cap. But the customer's job was asked
three times -- "ask 1 of 3", "ask 2 of 3", "ask 3 of 3" -- the cap
ended in a STATE and the job **FAILED**, and the count went to **four**,
one past the cap. The customer then pressed RESUME and the job came back
to life.

The gate that asks the COO then found the count at four: past the cap,
so it asked **nothing** and failed **nothing**. The job was alive and
mute at the same time.

A revive is a **new attempt**. The counter belongs to the attempt, not
to the job's id for ever.

`agentkernel/tests/test_v2298_a_file_that_is_not_text_is_not_a_crash.py`
-- **3 of 5 fail on the pre-fix tree**, on the assertion and not on an
import. The two that pass on both trees are the old cases: reading a
text file is unchanged, and a resume of a job that was never asked
changes nothing.

## v2.2.300 -- 2026-11-12

**THE WRITER READ A NUMBER THE RUNNER NEVER WROTE. AND THE v2.2.297
RUN HAD SHIPPED.**

Two defects, found together, and the second one is the one that
matters.

**The writer.** The measurement writer read the summary keys `mean` and
`spread`. Two tools write these report files and they do not write the
same summary: `scripts/run_eval_spread.py` writes `mean` and `spread`,
while `rubric.aggregate` -- the function the live runner AND the final
runner both call -- writes `mean_total` and writes **no** `spread` at
all.

So on a report the CURRENT runner produces, the writer found neither
key, and every number became `0.000`. **The final run would have
printed a mean of 0.000 and a spread of 0.000 no matter what the
product actually earned.**

The self-test did not catch it, and that is the part worth keeping:
its synthetic report was in the **old** shape -- the one shape the
writer already understood -- so a green self-test proved the writer
could read a shape it was never going to be given.

There is now ONE reader, `report_numbers`, and it reads both shapes.
When the report carries no spread, the spread is the spread OF THE
SCORES: the largest total minus the smallest, the same definition
`run_eval_spread.py` uses (min 0.9387, max 1.000, spread 0.0613).

`scripts/finalize_measurement_self_test.py` -- **5 of the 26 checks
fail on the pre-fix tree**, on the assertion and not on an import. The
old writer's own output said the defect out loud: a report whose mean
was 0.750 came back as `mean 0.000, spread 0.000`.

**The run.** The v2.2.297 measurement run was cancelled because its
build was about to change, and its report was never flushed -- so its
row read as a zero. The zero was **wrong**. The control plane's own
record says what happened:

| what | when (epoch) | what it was |
|---|---|---|
| the v2.2.297 commit | 1794518877 | the build |
| the image was built | 1794518934 | 57 s later |
| the container started | 1794518950 | 16 s later |
| the runner started | 1794519021 | the customer's Neuragreet brief |
| the job was created | 1794519023 | `0eb85227` |
| **the job DELIVERED** | **1794519315** | **293 s after it was created** |

The job shipped. The runner was killed before it scored the brief and
wrote the report, so the NUMBER was lost -- not the deliverable.
`run_eval.py --attach` scores a thread that was already dispatched, and
the same rubric on the same job on the same build gives the number the
cancelled run would have written:

```
brief                           role           con  str  sub  fid  cmp  cst   total
-------------------------------------------------------------------------------------
neuragreet-system-spec          Writer        1.00 0.83 1.00 1.00 1.00 1.00   0.950  FAIL
      - missing section(s): Security, Privacy and the Zero-Log Architecture
```

So the v2.2.297 row is **1 brief, 0 passed, mean 0.950, spread 0.000**
-- not a zero. The number was **read off the product**, not invented to
fill a cell, and the report file is `evals/live-report-stress-v2297.json`.

**What it says about the product.** Five of the six dimensions are
1.000 and the sixth is 0.833: the deliverable missed one required
section and the **structure gate** said so, so the brief did not pass.
The product shipped a document that did not carry every section the
brief demanded -- and the rubric is what caught it, not the kernel.

## v2.2.303 -- 2026-11-21

**THE REVISION BROUGHT THE ENTRY BACK.**

- The story, the rule and the measurement: [10.207].

v2.2.302 fixed the NEW plan: a packaging piece created by a plan gets the
JOB FOLDER instead of the job's entry.

A **REPLACEMENT** carries the failed piece's own file -- "a replacement
that writes a different file is a different job" -- and that path was not
changed. So when the packaging piece failed and the COO re-planned it,
the revision came back with the ENTRY.

Live, on the customer's own LumiGreet job (`8d350c8a`), measured on the
deployed v2.2.302 build. The plan the COO made carried:

```
"Rebuild and prove the customer package (deliverable.zip +
 regenerated manifest)"
output_path: jobs/8d350c8a-.../compose.yaml
```

So the entry was owned by the shipper of the package again -- the one
piece in the job whose own brief says *"do not rewrite another piece's
source file"* -- and the job could not ship. The revision is the path a
job takes when a piece FAILS, and that path still carried the old answer.

**The fix.** `paths._replacement_output_path` is the ONE reader of "the
file a replacement owns": it carries the failed piece's file, and for a
packaging piece it carries the JOB FOLDER. The entry, which nobody owns,
is OWED (v2.2.224), so the kernel plans a piece that writes it.

**The old cases still hold.** A replacement of an ordinary piece still
carries its own file, and a job that declared nothing keeps the old
behaviour exactly.

**Measured.**
`agentkernel/tests/test_v2303_a_revision_of_a_packaging_piece_does_not_own_the_entry.py`
-- **1 of 3 fail on the pre-fix tree**, on the assertion and not on an
import.

## v2.2.304 -- 2026-11-21

**A PLAN THAT CANNOT FIT MUST NOT BE ASKED FOR.**

- The story, the rule and the measurement: [10.208].

The customer's own job never started. LumiGreet (thread `027ce8afc2bc`,
job `3f32a037-69d7-46e7-a3ca-e19aa165bfc4`) was re-run from zero on the
deployed v2.2.303 build, and it sat in `coo_assigned` with **ZERO**
pieces and an empty workspace.

**The arithmetic that killed it.** The delegation told the COO to call
`submit_plan` **ONCE** with the full graph, and the COO's card told it to
put `"brief": <full brief>` and `"shared_brief": <identical in every
subtask>` into **every** subtask. The brief is 5,936 characters and it
declares **TWENTY-EIGHT** files -- so one tool call had to carry the
brief twenty-eight times: about **240 KB of JSON**.

**What happened.** The COO's model call took **117.8 seconds** and came
back with a tool call whose arguments were **EMPTY**. Every tool-call
parser in the kernel read the provider's arguments string with
`json.loads` inside a bare `except: arguments = {}`, so a payload that
did not survive as JSON became an empty dict -- indistinguishable from a
call that never carried anything -- and the raw text was thrown away.

And the refusal said *"This task has no failed piece, so there is no
replacement to plan."* That is not true: the job owed twenty-eight files.
It named no file, no count and no way forward, so the COO read it as
*"there is nothing to do here"* and went to read files instead -- seven
`read_file` calls, four of them errors -- and the stuck detector ended
the turn. The job never began.

**The fix, in four parts.**

- **THE KERNEL OWNS WHAT IT ALREADY KNOWS.** The job carries the brief,
  so the kernel hands every piece the job's own brief and the COO's plan
  carries only what only the COO knows. The shared brief is written
  **ONCE** and copied by the kernel into every piece -- which is the
  COO's own rule, now carried by the kernel.
- **A PLAN MAY BE SUBMITTED IN BATCHES.** The plan lock waits for the
  plan that **covers the brief**: while the brief still owes files, a
  call that adds those files is a batch, not a duplicate. The result
  names the files still owed and says whether the plan is complete, and
  the COO's turn ends only when it is.
- **THE REFUSAL SAYS WHAT ACTUALLY HAPPENED.** `no_arguments`,
  `unreadable_arguments`, `no_subtasks` and `empty_subtasks` are four
  different facts now told apart -- and every one of them carries the way
  out: how many files the brief declares, that the brief is already in
  the job, and that the plan may be batched.
- **THE RAW ARGUMENTS SURVIVE.** `ToolCall` keeps the text the provider
  sent, so a call whose arguments did not parse is still an ACTION and
  the kernel can name the problem instead of calling it a cut-off answer.

**The old cases still hold.** A job that declares no files is locked after
one call; a failed piece still gets its named replacement; a plan with a
role the company does not staff is still refused by role; a piece that
carries its own brief keeps it.

**Measured.**
`agentkernel/tests/test_v2304_a_plan_that_has_to_fit.py` -- **15 of 21
fail on the pre-fix tree**, every one of them on the assertion and not on
an import.

## v2.2.305 -- 2026-11-21

**AN ANSWER THAT IS WRITTEN INSTEAD OF SENT IS AN ANSWER.**

- The story, the rule and the measurement: [10.209].

The customer's own job stalled in `quoting` with zero pieces. LumiGreet
(thread `027ce8afc2bc`, job `ab67168c-fad3-455c-9b35-9bea6540d59e`) was
re-run from zero on the deployed v2.2.304 build. The CFO quoted and **sent**
its answer. The Sales role answered too -- **in prose**:

```
Sales -> DASHBOARD [status] {"action": "talking", "note": "action: respond"}
```

-- and there is **no `Sales -> CEO [response]` message anywhere in that
job's conversation**. `action.get("message")` was read **nowhere in the
kernel**: "respond" meant "the turn is over", and the text went with it.

**What the job saw instead.** The barrier waited for Sales, the barrier
timed out, and the timeout wrote a **forged** reply into the barrier --
*"Sales did not answer within the window"* -- and that forgery is what the
company's own planner was handed as the Sales verdict, while the
assessment sat on the floor, written in full, 48 seconds earlier.

**The fix, in four parts.**

- **THE KERNEL DELIVERS THE ANSWER.** A role woken by a **request** that
  writes its answer down has answered: the kernel publishes the text as a
  `RESPONSE` to the requester.
- **THE ANSWER IS DELIVERED ONCE.** The `send_message` tool publishes its
  own message, so the kernel keeps its own record of who it has already
  answered -- and if the CEO already holds this role's reply (v2.2.5), no
  second answer goes out. Two verdicts for one task is the bug v2.2.5 was
  built to kill.
- **A WORKER THAT OWES A FILE HAS NOT ANSWERED.** v2.2.133 still holds.
  The piece is now looked up on every turn, so the kernel knows whether the
  prose came from a worker that has still not written its file.
- **THE KERNEL DOES NOT GUESS A VERDICT.** It reads an **explicit** verdict
  statement out of the prose -- and only that. *"This is not a red-flag
  deal"* is not a verdict.

**The Sales card now says how to reply**, the way the CFO's card always
did, so the structured path is the normal path and the kernel's delivery
is the fallback.

**Measured.**
`agentkernel/tests/test_v2305_an_answer_that_is_written_is_an_answer.py` --
**8 of 12 fail on the pre-fix tree**, every one of them on the assertion
and not on an import.

## v2.2.306 -- 2026-11-21

**A TOOL CALL THAT ARRIVES AS TEXT IS A TOOL CALL.**

- The story, the rule and the measurement: [10.210].

**THE PLAN WAS NEVER WRONG. IT WAS NEVER READ.**

The customer's own job (LumiGreet, thread `027ce8afc2bc`, job
`ab67168c-fad3-455c-9b35-9bea6540d59e`) sat at **zero pieces** after the
COO had worked for twenty minutes. The COO's answer was in the company's
own stream log: 31,960 characters, and a **complete** plan -- twelve
pieces, each with its title, assignment, requirements, risks, inputs,
output path, owner, dependencies and final flag, with exactly one
shippable piece.

**The provider wrote it into the TEXT**, in its own inline tool-call
shape, with its own marker between every tag:

```
<invoke name="submit_plan"><task_id>ab67168c-...</task_id>
<subtasks><item><title>Scaffold: ...</title>...</item></subtasks></invoke>
```

The kernel had **no reader** for that shape. The plan was parsed as
prose, the turn ended, and no piece was created.

**The provider's own output is not even well formed**: the live plan
closed a `<requirements>` element with `</assignment>`. A strict parser
would reject the whole plan over one mismatched name -- and the plan is
the customer's job.

**The fix, in three parts.**

- **A CALL THAT ARRIVES AS TEXT IS A CALL.** The model client reads the
  provider's inline shape and lifts it into the structured tool call the
  rest of the kernel already knows how to run.
- **THE READER IS LENIENT, BECAUSE THE PROVIDER IS.** A closing tag
  closes the element that is open, whatever it is called.
- **THE TOOL'S OWN SCHEMA SAYS WHAT A FIELD IS.** `<final>true</final>`
  arrives as the string `"true"` -- and the string `"false"` is TRUE. The
  kernel coerces a value to the type the tool declared.

**And the first error is the error that happened.** The `StreamConsumed`
the kernel reported was not what happened: the connection had dropped
mid-answer, httpx had marked the response consumed, and the fallback read
it a second time -- so the second error hid the first. Now the first
error is raised.

**Measured on the live plan.** Twelve pieces, the right task id, the
three roles the company staffs, one shippable piece, all final flags
booleans, dependencies as lists, and **zero** pieces missing a required
field. Before the fix it was prose.

**Measured.**
`agentkernel/tests/test_v2306_a_tool_call_that_arrives_as_text.py` --
together with the v2.2.305 file, **20 of 25 fail on the pre-fix tree**,
every one of them on the assertion and not on an import.

## v2.2.307 -- 2026-11-21

**ONE FILE, ONE OWNER -- WHATEVER THE PROVIDER SAID.**

- The story, the rule and the measurement: [10.211].

**THE LIST WAS NEVER READ. IT WAS READ AS A DICT'S REPR.**

The customer's LumiGreet job was re-dispatched on the deployed v2.2.306
build (job `76197000-5c07-4d63-8ce8-116d2c08e1a6`). The v2.2.305 and
v2.2.306 fixes are visible in the company's own log -- the Sales role
**sent** its verdict instead of writing it into the void, and the COO's
plan was **read** -- and the job still died at three files of twenty-eight.

**Why.** The provider writes a piece that owns SEVERAL files as ONE plan
item whose `output_path` is a LIST -- `{"item": [...]}` in a structured
tool call, the same `item` convention it uses in the XML it writes into
the text. The kernel read the dict's **repr** (`{'item': [...]}`) as the
name of a file, and three things followed:

- the worker was asked to write a file called `jobs/76197000-.../{'item':
  [...]}`, which cannot exist;
- the plan lock could not see that the brief still owed those files, so
  it refused the batch that carried the **rest** of the plan;
- and the extra files of a piece were reported as **owed**, so the rescue
  planner planned a second piece for each -- and then another. The live
  job reached **35 pieces, 28 of them running, 6 of 28 files on disk**,
  and `compose.yaml` was never written.

**The fix, in four parts.**

- **A DICT WHOSE ONLY KEY IS `item` IS A LIST.** The provider's own
  encoding, read in one place, so the structured channel and the inline
  channel cannot disagree about what a call carries.
- **THE TOOL'S OWN SCHEMA SAYS WHAT A FIELD IS -- ON EVERY CHANNEL.** The
  v2.2.306 coercion was wired into the inline reader only, so
  `final: "false"` was a boolean on one channel and the truthy string
  `"false"` on the other.
- **A PLAN ITEM THAT NAMES SEVERAL FILES IS SPLIT BY THE KERNEL**, into
  one piece per file. Each child keeps the assignment, requirements,
  risks, inputs, brief, shared brief and dependencies of its parent. The
  kernel does the split, so the model is not asked for a second round
  trip to fix a shape the kernel can read.
- **EVERY FILE THE PLAN NAMES GETS ITS OWN PIECE.** Including a file
  the brief did not declare: the live plan asked for `infra/Caddyfile`,
  which the brief does not declare, and that file is still work the plan
  asked for. It is simply not part of the deliverable, so it cannot make
  a batch invalid.

**And the accounting is plural.** A piece that owns three files owns
three files, so the rescue planner does not go and plan a second piece
for the other two.

**The old cases still hold.** A plan item that names one file is left
exactly as it was; a job that declares no files is locked after one call;
a failed piece still gets its named replacement; a piece that carries its
own brief keeps it; and the raw text the provider sent is still kept.

**Measured.**
`agentkernel/tests/test_v2307_one_file_one_owner.py` -- **17 of 26 fail
on the pre-fix tree**, every one of them on the assertion and not on an
import: the new readers are looked up with `getattr` on purpose, so the
file fails with a statement of what is MISSING rather than a traceback.

## v2.2.308 -- 2026-11-21

**THE KERNEL DOES NOT FABRICATE A DELIVERABLE IT CANNOT PRODUCE.**

- The story, the rule and the measurement: [10.212].

**THE JOB'S ENTRY WAS A MARKDOWN DRAFT.**

The customer's LumiGreet job (thread `027ce8afc2bc`, job `44c4247c`) on
the deployed v2.2.307 build. The v2.2.307 fix worked -- the plan was
read, split into one piece per file, and the job reached twenty-one
pieces with real files on disk (`config.ts` 27,948 bytes, `db.ts` 22,841)
and real QC verdicts.

And `compose.yaml`, the job's **entry**, was a markdown draft with
`<Draft the integrator deliverable here>` in it -- a file whose name
promises YAML and whose content is markdown.

**Why.** Two house rules collided -- and then it turned out they were
about **DIFFERENT JOBS**.

- **v2.2.70** said the kernel does NOT fabricate code -- "a fake
  deliverable is worse than no deliverable, because it ships" -- but it
  was keyed on the **ROLE** (`Programmer`, `Engineer`) and not on the
  **ARTIFACT**. The Integrator was writing a **compose file**.
- **v2.2.125** said the fallback writes "the file the job DECLARED" for
  the piece that delivers the job, and **v2.2.302** said the opposite:
  the shipper owns the PACKAGE and the **entry belongs to the piece that
  WRITES it**. The Integrator's piece had no file of its own, so the
  fallback reached for the job's declared entry. The later rule is the
  right one, and it was not applied here.

The owner of a file depends on the **SHAPE of the job**: a job that
declares **ONE** file has no set and no other owner, so that file is the
piece that delivers the job (v2.2.125 stands); a job that declares a
**SET** has an entry, and the entry belongs to the piece that WRITES it
(v2.2.302 stands). One reader decides which:
`tools.job_declares_a_package(spec)`.

**The fix, in four parts.**

- **THE ARTIFACT DECIDES, NOT THE ROLE.** The kernel composes MARKDOWN,
  so it writes prose and nothing else: a `.yaml`, `.ts`, `.html`, `.sql`,
  `.json` or `.svg` gets no draft -- and neither does a path with no
  extension or a folder.
- **THE ENTRY IS NOT THE KERNEL'S TO WRITE.** The fallback writes the
  piece's OWN file, and falls back to the job's declared file only for a
  job that declares **ONE** deliverable. For a **package** it writes
  nothing at all.
- **THE KERNEL DOES THE TWO THINGS IT CAN DO HONESTLY.** The work is on
  disk -> hand it to the reviewer; it is not -> say so plainly, with the
  exact path, and let the worker's next turn do the work.
- **A PROSE DELIVERABLE STILL GETS ITS SPECULATIVE DRAFT.** The old
  rescue stays exactly as it was -- and so does the v2.2.125 rescue of a
  job that declares one file.

**Measured.**
`agentkernel/tests/test_v2308_the_kernel_does_not_fabricate.py` -- **8 of
11 fail on the pre-fix tree**, every one of them on the assertion and not
on an import: the readers are looked up with `getattr` on purpose, so the
file fails with a statement of what is MISSING rather than a traceback.

## v2.2.309 -- 2026-11-21

**A PIECE WHOSE JOB IS GONE IS NOT WORKED, AND IT IS RETIRED.**

- The story, the rule and the measurement: [10.213].

**ELEVEN LIVE PIECES WITH NO JOB.**

Measured on the customer's own company, on the deployed v2.2.308 build:
eleven pieces were still `running` or `blocked` whose **parent job was
not in the task store at all**. Their parent ids were not job ids --
`PENDING`, `neuragreet-web-app`,
`jobs/8d350c8a-39b8-4680-9aeb-1727c11b4fe`, `ac61d3c1` -- a
placeholder, a slug, a PATH and two ids whose job row is gone. They
had been alive for weeks.

**Why it matters.**

- **A piece is work FOR A JOB.** If the job is gone, nothing can
  review it, nothing can ship it, and no worker should ever be woken
  for it.
- **The store could not see them.** The reconcile that closes a piece
  whose job *finished* walked the jobs it knew about, so a piece whose
  parent was never there was never visited.
- **The "which file is owed" ask could not stop.** Its cap is stored
  **on the job**, so for an orphan it never bound and the ask repeated
  for ever -- a model turn the customer pays for, for work that can
  never land.
- **A dead job's work keeps the company busy.** The company's workers
  are a shared pool.

**The fix, in three parts.**

- **ONE READER: `TaskStore.parent_job_is_live`.** It answers "is this
  piece still the work of a job that is still open?" and it **fails
  CLOSED** -- an empty id, an unknown id and an exception all answer
  *no*.
- **THE ORPHANS ARE RETIRED when the store opens**, as `superseded`:
  not rejected, but replaced by the end of a job that no longer exists.
- **AN ORPHAN IS NEVER WORKED.** The kernel's ONE publisher refuses
  it, the release path releases nothing for it, and the set ask
  publishes nothing for it.

**The grace period.** A piece can be written a moment BEFORE the job
row it belongs to, so `ORPHAN_PIECE_GRACE_S` (one hour) gives a young
piece time to find its job. A piece that has been looking for its job
for an hour never will.

**The old cases still hold.** A piece of a live job is still
dispatched, released and asked for the file it owes; a piece of a
finished job is still retired; a piece that has just been created is
still left alone.

**Measured.**
`agentkernel/tests/test_v2309_an_orphan_piece_is_not_worked.py` -- **6 of
11 fail on the pre-fix tree**, every one of them on the assertion and
not on an import: the reader is looked up with `getattr` on purpose, so
the file fails with a statement of what is MISSING rather than a
traceback.

## v2.2.310 -- 2026-11-21

**A RESUMED JOB IS THE JOB THAT WAS PARKED, NOT A NEW JOB.**

- The story, the rule and the measurement: [10.214].

**THE PARK RESUMED THE JOB BY STARTING IT AGAIN.**

The customer's LumiGreet job (`44c4247c`), measured on the deployed
v2.2.308 build: the MiniMax Token Plan window closed while the job was
IN PROGRESS with twenty pieces running, and the kernel parked it --
which is right, because a window resets on its own. When the window
reset, the resume put the job back to `submitted` -- the state of a job
that has NEVER STARTED -- and woke the CEO instead of the workers.

So the delivery gate skipped the job for the rest of its life ("the
plan has not been submitted, so nothing in the job folder is a
deliverable yet"), the twenty running pieces were never re-dispatched,
and every agent sat in "inbox timeout (qsize=0)" while the job held
fifteen of its twenty-eight files. The job could neither ship nor
finish.

**Why it matters.**

- **A PARK IS A PAUSE, NOT A RESTART.** The provider's window closing
  is not a reason to throw away the job's place.
- **THE STATE LABEL AND THE PIECES DISAGREED.** The state said "never
  started"; the pieces said "twenty files in flight". The state is the
  label; the pieces are the truth.
- **THE RESUME WOKE THE WRONG AGENT.** The CEO starts jobs that have no
  plan. This job had one -- and waking the CEO could only ever start a
  SECOND plan for it.

**The fix, in three parts.**

- **THE PARK REMEMBERS WHERE IT INTERRUPTED THE JOB.** The kernel writes
  `Task.parked_from_state` and the store persists it on every save.
- **THE RESUME CONTINUES THE JOB.** It restores the recorded state and
  re-notifies the work that was in flight with the SAME function a boot
  uses (`_replay_live_work`), so a boot and a resume cannot drift apart.
- **THE CEO IS NOT WOKEN INTO A SECOND PLAN.** The CEO is woken only for
  a job with no plan at all -- v2.2.145's case, unchanged. And at boot a
  job whose state says `submitted` while its pieces are in flight is put
  back to IN PROGRESS.

**The old cases still hold.** A parked job with no plan still goes back
to `submitted` and still wakes the CEO; a job whose provider is still
blocked still waits and puts nothing on the wire; a parked job still
ends when its deadline passes.

**Measured.**
`company-image/tests/test_v2310_a_resumed_job_is_the_job_that_was_parked.py`
-- **6 of 8 fail on the pre-fix tree**, every one of them on the
assertion and not on an import. The 2 that pass are the old-case guards,
and they pass on both trees.
`agentkernel/tests/test_v2310_the_park_remembers_where_it_interrupted.py`
-- **4 of 4 fail on the pre-fix tree**, every one of them on the
assertion.

## v2.2.311 -- 2026-11-21

**THE KERNEL DOES NOT OVERWRITE THE CUSTOMER'S README.**

- The story, the rule and the measurement: [10.215].

The customer's LumiGreet job (`44c4247c`), measured on the deployed
v2.2.308 build: the brief declares **28** files and `README.md` is one
of them. The worker wrote a 36,825-byte project README ("A private,
invite-only social web app for small trusted circles"). The kernel
writes a README of its own at delivery -- to `README.md`, the same name,
with `path.write_text(...)` -- so the customer's README was one command
away from being replaced by a package inventory.

**The fix.** `readme.write_job_readme` asks the ONE reader of the
contract whether the job declares a `README.md`. If it does, and the
file is there, the kernel leaves it exactly as the worker wrote it.

**The old cases still hold.** A job that declares no README still gets
the kernel's guide, and a job that declares a README it has not written
yet still gets it: there is nothing of the customer's to protect, and
the archive must not ship without a README.

**Measured.**
`agentkernel/tests/test_v2311_the_customers_readme_is_the_customers.py`
-- **1 of 3 fail on the pre-fix tree**, on the assertion and not on an
import. The 2 that pass are the old-case guards, and they pass on both
trees.

## v2.2.327 -- 2026-11-22

**THE DELIVERY GATE READS THE BYTES, AND A SPENT CAP IS REPORTED.**

- The story, the rule and the measurement: [10.234].

The customer's LumiGreet job (`44c4247c`) had **twenty-nine of its thirty
declared files whole and owned**, and it could not ship.

**The gate asked "is the file THERE?" -- and a truncated file IS there.**
The whole-file rule (v2.2.322) ran at the PIECE hand-over and nowhere
else, so a declared file cut off in the middle of an expression
(`tests/e2e/flows.spec.ts`, 35,672 bytes, eight unclosed brackets) was a
file the customer would have received.

**And a file that spent its refusal cap was still OWED.** The cap ends
the file's rework (v2.2.325) -- so the file was not going to be worked
on, and "owed" is what the job WAITS for. Measured on the deployed
build: six files had spent their cap, and two of them
(`frontend/src/App.tsx`, 30,578 bytes, and `backend/src/server.ts`,
15,201 bytes) were **whole**, owned by no live piece, and blocking the
ship gate. The job waited for pieces that could not be planned.

**The fix, in two rules.**

1. **The delivery gate reads the bytes.** A declared file that is not a
   whole file is not deliverable. The reader is
   `complete.file_incomplete_reason` -- the same reader the owed-file
   reader and the write gate ask.
2. **A file that spent its cap is REPORTED, not owed.** The cap's promise
   is kept in full: the file is not planned again, the ship gate does not
   wait for a piece that cannot exist, and the job's failure reason names
   it.

**Measured.**
`agentkernel/tests/test_v2327_the_delivery_gate_reads_the_bytes.py`
-- **4 of the 9 fail on the pre-fix tree** (`72d063d`), every one of them
an `AssertionError`: the readers are looked up at RUN TIME and reported
as missing. The 5 that pass on both trees are the old-case guards.

## v2.2.328 -- 2026-11-22

**THE REVIEWER IS SHOWN THE FILE, AND SO THE JOB CAN FINISH.**

- The story, the rule and the measurement: [10.235].

The customer's LumiGreet job (`44c4247c`) had **twenty-nine of its thirty
declared files whole** and could not ship -- and the truth on the disk was
BETTER than the truth in the job's own record: `compose.yaml` was a
**real, parsing compose file** with six services (13,060 bytes), and all
three PWA icons were **real PNGs at the right dimensions** (192x192,
512x512, 512x512 maskable).

Three readers disagreed, and one of them was blind.

- **The gate read the FOLDER; the packer read the SHIPPED tree.** The
  512 icon's bytes sat at `<job folder>/jobs/<job id>/frontend/public/
  icons/icon-512.png` -- a path naming the job folder twice, because the
  worker wrote it with a script that ran in the job folder. The packer
  re-roots that path, so the archive holds the right name and the right
  bytes; the delivery gate asked the folder, found nothing, and said the
  file was MISSING.
- **The reviewer was shown NO FILE.** The re-planned pieces named their
  file in `spec.output_path` while their `deliverable_path` was EMPTY, so
  the request named no file, the attach helper returned at once, and the
  reviewer was asked to judge a file it had never seen. It said so in its
  verdict: *"in this QC session I cannot open the file (no read access
  in this lane), so I will not certify content I have not seen"*. The
  bus hand-over told the reviewer WHERE the file was and gave it nothing
  to read.
- **A blind verdict was RECORDED as a verdict.** The kernel already
  refused a fail built on the reviewer's own trouble -- and asked the
  reviewer again WITH the file attached -- but "no read access" and "will
  not certify" were not in that list. So the fail stood, the piece went
  back for a redo, and the redo brief told the worker to fix
  `frontend/vite.config.ts`, which EXISTS (7,610 bytes).

**The fix, in four rules.**

1. **The gate reads the file that SHIPS** -- through the packer's own
   reader (`package.the_shipped_file`), so the gate and the packer
   cannot disagree about the deliverable.
2. **A request that names no file gets the file** -- the pinned path, read
   through the one reader that validates it, on every path that asks for
   a review.
3. **A verdict that says the reviewer was BLIND is not a verdict** -- it
   is refused, and the reviewer is asked again with the file attached.
4. **The cap is read under the CURRENT rule** -- the exhaustion mark
   carries the rule that produced it, exactly like the refusal does, so
   the refusals made under a superseded rule are HISTORY, not debt.

**Measured.**
`agentkernel/tests/test_v2328_the_job_can_see_the_file_and_finish.py`
-- **7 of the 20 fail on the pre-fix tree** (`dd66ebb`), every one of them
an `AssertionError`: the new reader is looked up at RUN TIME and reported
as missing. The 13 that pass on both trees are the old-case guards.

## v2.2.329 -- 2026-11-22

**A FILE THAT IS NOT WHOLE IS NOT A DRAFT, AND THE WORKER IS TOLD HOW TO
FINISH IT.**

- The story, the rule and the measurement: [10.236].

The customer's LumiGreet job (`44c4247c`) was **one file away** from
shipping on the deployed v2.2.328 build: twenty-nine of the thirty
declared files were whole, and `tests/e2e/flows.spec.ts` was on disk at
35,672 bytes with **eight unclosed brackets** -- a provider response cut
off in the middle of an expression.

The Programmer wrote it, and then tried to fix it, and the fix was
REFUSED twice:

- **"A worker writes its deliverable ONCE per turn"** refused the repair
  as a re-draft -- but a file that does not PARSE is not a draft worth
  protecting, and a worker that wrote one cannot fix it in the same
  turn.
- **The keep-the-best rule compared by SIZE** (with no deterministic
  checks to compare), so the truncated file WON every comparison and the
  worker's rewrite was refused as "worse than the draft already on
  disk".
- **The worker was never told.** The kernel had just written the bytes
  and KNEW the file was cut off; the write result said nothing about it,
  and the worker was told, at the hand-over, that the file was "the
  version the QC REJECTED" -- true, and silent about the cut.

**The fix, in four rules.**

1. **A file that is not whole is not a draft worth keeping.** v2.2.322
   already said it: "a file that was not a whole file was never
   shipped".
2. **A file that is not whole may be written again in the same turn.** A
   repair is not a re-draft.
3. **The write says when the file is not whole, and how to finish it** --
   with the exact append call. An append is not a re-draft, and it is
   the only way to finish a file that does not fit in one message.
4. **The refusal rule moves, so the debt the old rule produced is
   history.** The refusals counted under v2.2.328 were not the worker's
   failure to do the work -- they were the kernel's. The chain, measured
   live on the v2.2.328 build:

   - the truncated file was on disk, and the keep-the-best rule refused
     the rewrite because it compared by SIZE;
   - so the bytes did not change, and the hand-over was refused because
     the content hash was **UNCHANGED**;
   - that refusal counted, the cap was spent, and the file was marked
     exhausted -- so it stopped being **owed**, and the job could never
     come back to it.

   A rule about drafts kept a file that does not parse, and the file's
   unchanged hash was then read as the worker having done nothing. So
   `REVISION_REFUSAL_RULE` moves to `v2.2.329` and the v2.2.328 marks
   become history -- exactly as the v2.2.325 marks became history in
   v2.2.328. **The cap is not lost:** it re-arms under the current rule,
   so a hand-over that is genuinely refused still ends the file's rework
   in a state.

**Measured.**
`agentkernel/tests/test_v2329_a_broken_file_is_not_a_draft_worth_keeping.py`
-- **6 of the 11 fail on the pre-fix tree** (`03ed862`), every one of them
an `AssertionError` and not an import. The 5 that pass on both trees are
the old-case guards.

## v2.2.331 -- 2026-11-22

**A FILE THE QC REJECTED IS NOT A DRAFT WORTH KEEPING.**

- The story, the rule and the measurement: [10.238].

v2.2.330 removed the read contradiction -- the kernel told the worker to
READ THE FILE and then refused the read -- and **the fix WORKED**: the
worker read the file it was told to read, and wrote a new version of it.

And then the keep-the-best rule refused the new version:

- **"kept the best draft ... the candidate was worse (it is shorter than
  the draft already on disk (2155 words < 5614 words))"** -- and the
  draft on disk was the version the QC **REFUSED**. The reviewer had
  said what was wrong with it, and the worker's rewrite was the attempt
  to fix it.
- **"hand-off on disk REFUSED ... is the version the QC REJECTED"** --
  because the bytes never changed.
- **"hand-off on disk REFUSED and CAPPED ... ENDING this file's rework:
  it is not planned again"** -- so the job kept the rejected content on
  disk for ever.

"Shorter than the version the reviewer rejected" is not a bar worth
keeping. The job does not want those bytes. This is the same shape as
v2.2.329's rule, and it follows from the same sentence: **a file the job
does not want is not a draft worth keeping.**

**The fix, in two rules.**

1. **A file that is the version the QC rejected is not a draft worth
   keeping.** The worker's rewrite of it lands, whatever its size. The
   reader is `rejected_bytes_on_disk` -- the SAME reader the hand-over
   gate asks.
2. **The refusal rule moves to v2.2.331**, so the debt the v2.2.330 rule
   produced is history. The cap is NOT lost: it re-arms under the
   current rule.

**Measured.**
`agentkernel/tests/test_v2331_the_rejected_file_is_not_a_draft_worth_keeping.py`
-- **1 of the 3 fails on the pre-fix tree** (`a9a382b`), an
`AssertionError` and not an import. The 2 that pass on both trees are the
old-case guards.

## v2.2.339 -- 2026-11-23

**A VERDICT THAT NAMES NO DEFECT IS NOT A VERDICT, AND A VERDICT ON A DEAD BRANCH DOES NOT BRING IT BACK.**

- The story, the rule and the measurement: [10.246].

v2.2.338 gave the ship gate and the planner the SAME facts. With that in place
the customer's LumiGreet job (`44c4247c`) had **all thirty declared files whole
on disk** -- and waited on **one** file, `infra/compose.production.yaml`,
16,157 bytes of real content that had been through **NINETY-TWO pieces**.

**What kept it owed was a "rejection" whose notes named no defect at all:**

```
Context for job 44c4247c-... was compacted away and I cannot see the brief
or the referenced images (URLs only). Requesting the brief details (service
name, image tag, ports, env/secrets, datastores, proxy/TLS) from OWNER
before writing infra/compose.production.yaml, to avoid shipping a placeholder
compose file.
```

That note says **nothing** about what is wrong with the file. It says the
*writer* lost its context and is asking for the brief -- and the v2.2.312 rule
says a verdict that names no defect is not a verdict. The **detector** missed it,
because the detector is a list of the wordings the provider used *before*.

**Three rules.**

1. **The wordings are the wordings the provider ACTUALLY used.** The marker
   list gains the stems of this note: `compacted away`, `cannot see the brief`
   and `requesting the brief`. A rule that only knows the wordings it was
   written with is a rule that misses the next wording.
2. **THE UNWRAPPER UNWRAPS; THE DECIDER DECIDES.**
   `paths._reviewer_verdict_for_a_file` took the notes as they were, so a
   hollow verdict was read as a rejection. The question *"does this verdict
   name a defect?"* is asked by the reader that **decides** what is owed
   (`paths.file_owes_work`), with the ONE reader of that question
   (`verdicts.actionable_notes`) -- and not by the reader that **unwraps**.
   The unwrapper keeps the shipped v2.2.316 contract: the worker is given
   what the **reviewer said**, not the kernel's sentence about it. And it
   moves on to the piece the reviewer ACTUALLY rejected, so a hollow verdict
   can never hide a real one.

   *This rule was wrong in its first draft.* Putting the judgement inside
   the unwrapper made a hollow verdict come back as `""`, which broke the
   shipped v2.2.316 contract -- and two contracts were fighting over one
   function. The rule is now split where the **consequences** split: the
   unwrapper unwraps, the decider decides. (This was found by the suite,
   not by inspection: `test_v2316_a_hollow_verdict_cannot_come_back_wrapped`
   went red.)
3. **A verdict on a piece that was SUPERSEDED does not bring it back.** Piece
   `4d15a40c` was superseded at 16:29:50 ("dropped by the current plan") and
   the verdict arrived at 16:35:45 -- **354.9 seconds later**. It moved the
   piece from `superseded` back to `failed`, and the job waited for ever. The
   verdict is **recorded**; the piece stays replaced. Whether the file is still
   owed is the revive path's question, and it already answers it.

The counter `verdict_on_a_dead_branch` is **registered**.

**Measured.**

`agentkernel/tests/test_v2339_a_verdict_that_names_no_defect_is_not_a_verdict.py`
-- **8 of the 13 fail on the pre-fix tree** (`9d9a88d`), every one of them an
`AssertionError` and not an import. The five that pass on the old tree are
the OLD CASES: a real finding is still a finding, the reviewer's own words
are still handed back, and the old wordings still count.

The shipped test `test_v2316_a_hollow_verdict_cannot_come_back_wrapped` went
RED against the first draft of this rule, and it was **not** edited. That is
how the unwrapper and the decider were separated: the draft had put the
judgement inside the unwrapper, so a hollow verdict came back as `""` where
the shipped contract says the reader hands back the reviewer's own text.

## v2.2.340 -- 2026-11-23

**THE CI IS A COIN, AND A COIN IS NOT A GATE.**

- The story, the rule and the measurement: [10.247].

The release gate for v2.2.338 + v2.2.339 went RED -- and the red was not
in the kernel. The kernel suite (2663 passed), the control-plane suite,
the company suite, the eval suite and the scorer all passed. The
**dashboard** suite failed: 36 failures out of 103, every one of them the
same two lines --

```
Error: The service was stopped
Error: The service is no longer running
```

-- and one process death:

```
FATAL ERROR: Zone Allocation failed - process out of memory
```

**WHAT IT WAS.** Every dashboard test file builds a component with
`esbuild.build()`, and esbuild's JS API talks to **ONE shared service
process**. `node --test` runs the test FILES in parallel -- one child
process per file, up to the machine's CPU count -- so on this 28-core box
the suite started 28 children, each asking that one service to build. On
a loaded host (this one was running an unrelated 7 GB model server and
7.5 GB of WSL, with 2.85 GB of 31.73 GB free) the service died, and
every build waiting on it died with it.

**THE CODE WAS FINE.** The same tree passes **200 of 200** with the
fan-out bounded to one, and **202 of 202** with it bounded, in seconds.
The suite was a coin: it passed on an idle machine and
failed on a busy one. Nothing in the product changed; the *gate* was
broken.

**THE RULE. THE TEST SUITE'S FAN-OUT IS BOUNDED, AND THE BOUND LIVES IN
THE SCRIPT** -- not in the CI invocation, because everyone who runs the
suite must get the same bound, not only the pipeline:

```json
"test": "node --test --test-concurrency=2 \"tests/**/*.test.ts\""
```

`dashboard/tests/ci-fanout.test.ts` keeps the bound there, and keeps the
suite asking for **every** test file -- a bound on the fan-out is not a
bound on the coverage.

**THE BOUND WAS CHOSEN BY MEASUREMENT, NOT BY TASTE.** The host was
starved while this was measured (free memory fell to **1.23 GB of
31.73 GB**, with an unrelated 7 GB model server and 9 GB of WSL running),
so the same tree was run at every fan-out:

| fan-out | result | duration |
|---|---|---|
| 28 (the CPU count -- what the script asked for) | **36 of 103 failed** | -- |
| 4 | **7 of 195 failed** | 7.0 s |
| 4 (again, with more memory free) | 202 of 202 passed | 7.1 s |
| **2** | **202 of 202 passed** | 9.6 s |
| 1 | 202 of 202 passed | 17.1 s |

Two is the bound: it survived the worst memory state that was measured,
and it costs less than half of what running the suite serially costs.

**WHAT IS STILL NOT FIXED, STATED PLAINLY.** The residual failure mode is
the **machine**, not the code: esbuild's service is a Go process, and when
the host is genuinely out of memory it dies with `fatal error: runtime:
cannot allocate memory`, and every build queued behind it dies with it. The
bound is the product's part of the answer; the rest is the host's. This
build does not pretend the suite is immune to a machine that has no memory
left.

**WHY IT MATTERS MORE THAN IT LOOKS.** The gate that guards the FINAL
measurement was failing for a reason that had nothing to do with the
code under test. A gate that goes red on a good build teaches you to
ignore the red.

**Measured.**

`dashboard/tests/ci-fanout.test.ts` -- **1 of the 2 fails on the pre-fix
tree** (`9d9a88d`), on the assertion that the script bounds its fan-out,
and not on an import. On the fixed tree: **202 of 202** dashboard tests
pass.

## v2.2.343 -- v2.2.344 -- 2026-11-24

**THE TURN'S INPUT IS NOT MEMORY, AND THE COMPACTION MUST NOT DROP IT.**

- The story, the rule and the measurement: [10.250].
- The second half of the same run -- the kernel's own queue is not the
  turn's work: [10.251].

**TWO VERSIONS, ONE BUILD, ONE MEASUREMENT.** v2.2.343 is the
compaction; v2.2.344 is the throttle queue. They ship together because
the first fix makes the reviewer's request BIGGER -- the reviewer finally
sees the file -- and a bigger request holds the provider's slot for
longer, so the starvation had to be fixed in the same build or the first
fix would have made the contention worse.

This is the defect behind the neuragreet brief's **0.000** in the FINAL
measurement on v2.2.342. It is not a provider limit, and it is not a bad
draft: the file was on disk the whole time.

**WHAT HAPPENED.** The kernel hands the reviewer the deliverable's TEXT in
the request -- up to `MAX_REVIEW_EVENT_CHARS` (120,000) -- because the QC
has no `read_file` and cannot open the disk (v2.2.15). Then, on the way to
the model, the compaction in `_compact_context` **threw the request away**.

The compaction drops the OLDEST part of the context. The oldest part was
the request. The kernel's ceiling is 60,000 characters
(`max_history_chars()`), and a review request is **bigger than that by
construction**. So the compaction dropped the request and kept the spec
blocks -- the piece's brief, the shared brief, the requirements and the
risks.

Measured on the REAL requests the neuragreet job published, taken out of
its conversation log:

| the request | its body, as published | the deliverable after the compaction |
|---|---|---|
| `qc_req_024` | 17,229 chars | kept |
| `qc_req_029` | 39,528 chars | **GONE** |
| `qc_req_036` | 70,439 chars | **GONE** |
| `qc_req_047` | 70,576 chars | **GONE** |
| `qc_req_063` | 70,576 chars | **GONE** |
| `qc_req_091` | 70,895 chars | **GONE** |
| `qc_req_153` | 101,986 chars | **GONE** |
| `qc_req_174` | 105,266 chars | **GONE** |
| `qc_req_314` | 82,106 chars | **GONE** |

**Eight of the nine.** Every request for the piece that failed was one of
them.

And the reviewer said exactly what it had, in its own words, in the notes
of a verdict the kernel then had to refuse:

> "the QC request body carried the brief, shared brief, requirements and
> risks, but the deliverable_content field was empty/absent, so no text of
> the finished section is available to review"

It was RIGHT. It had never seen the file. The QC did everything it should
have: it refused to certify a document it was not shown, it refused to
invent a defect, and it asked for the text. The kernel re-issued the
request with the text inline (records 153 and 174) -- and the piece still
could not settle, because the plan re-cut it and the job ran out of time.

**THE RULE. THE MEMORY MAY BE DROPPED. THE INPUT MAY NOT.** The request
that woke the agent, the piece's assignment and the job's requirement are
the reason the turn exists. They are not memory. So:

- `_build_context` records **where the turn's input starts**, and
  `_compact_context` splits the context into the input and the memory;
- the **memory** (the agent's own history and the bus replay) is compacted
  against what the ceiling leaves over -- the compaction is NOT disabled;
- the **input** is kept, always;
- the ceiling is raised to fit the input when the provider did not say how
  big its window is (the ceiling is a COST target; the provider's window
  is a different fact, and the reviewer is paid to read the file);
- and when the provider DID say -- the local server's 16,384-token window
  -- the **file is cut, and the cut SAYS it is a cut**
  (`tools._mark_fragment`), rather than the request being dropped whole.

A reviewer that gets a fragment knows it is a fragment. A reviewer that
gets nothing cannot rule at all.

**Measured.**

`agentkernel/tests/test_v2343_the_turn_input_is_not_memory.py` -- **3 of
the 6 fail on the pre-fix tree** (`7bb6084`), and all three are
`AssertionError`s that name the missing file:

| test | pre-fix | fixed |
|---|---|---|
| the reviewer still has the file after the compaction | FAIL: the marker is not in the context | pass |
| a small provider gets a cut file and not no file | FAIL: the marker is not in the context | pass |
| the input survives the second call of the turn | FAIL: the marker is not in the context | pass |
| a small request still works | pass | pass |
| the spec the reviewer asked for is still there | pass | pass |
| the memory is still compacted | pass | pass |

**AND THE BOUNDARY IS LOCATED BY THE MESSAGE, NOT BY A REMEMBERED
INDEX.** That last test was written because the FIRST version of this
fix was wrong, and the way it was wrong is the way this defect was
found.

The compaction runs on **every model call in a turn** -- the context
grows as the model works, and every call re-sends all of it. So the
compaction runs again, on a context the first compaction has already
**rebuilt**. The first version kept the boundary as an INDEX, and the
index went stale the moment the context was rebuilt: the boundary then
pointed at the wrong message, the request was classified as MEMORY, and
the memory is what the compaction drops. The original defect, one call
later.

So the boundary is now the MESSAGE that opened the turn, found by
identity -- the repair and the compaction both keep the message objects
they carry -- and the index is only the fallback for a context this
agent did not build.

That is proved, not asserted: putting the stale index back (the first
version of this fix, unchanged) makes the new test fail with

> `AssertionError: 'DISTINCTIVE-MARKER-LINE-OF-THE-FINISHED-SECTION' not
> found in ...`

and the file is still on disk.

**AND: THE KERNEL'S OWN QUEUE IS NOT THE TURN'S WORK.** (v2.2.344)

- The story, the rule and the measurement: [10.251].

The second half of the same run. The compaction fix above makes the
reviewer's request BIGGER -- the reviewer finally sees the file -- and a
bigger request holds the provider's slot for longer. So the starvation had
to be fixed too, or the first fix would have made the contention worse.

Measured over the eval company's own log, the whole v2.2.342 measurement
window:

| what the log says | how many |
|---|---|
| "the minimax provider is over its request rate and the throttle could not get a slot: no concurrency slot was free within 90s" | **195** |
| "model call timeout (attempt N/4, 900s of 900s turn budget used)" | **103** |
| the provider REFUSING (a dead key, an exhausted window, a 429) | **0** |

**Every one of those 195 refusals happened inside the measurement window.**
There were none in the nine hours before it. The provider never said no --
so this is product-caused, exactly like the compaction defect.

**WHAT IT WAS.** The throttle holds a call until the provider has room for
it. That wait is the KERNEL's queue, and it was charged to the turn's model
budget as if the model had been working all that time. A job with a dozen
agents shares six slots, and the agents that lost the race paid for the
losing with their turn's WHOLE budget. The attempt's own timeout was
clamped by what was left of that budget, so the queue ate the timeout too,
and the call died of a timeout it never had a chance to cause.

**THE RULE. THE TURN'S BUDGET IS THE MODEL'S TIME.** The queue wait is
REPORTED to the agent (`ModelResponse.queued_seconds`) and is NOT charged
to the turn -- and it no longer eats the call's own timeout. The wait is
bounded (the throttle refuses a call that cannot get a slot), so this
cannot run away. The retry backoff is still charged, on purpose: that one
is the kernel's own chosen delay and it is what bounds a retry storm.

**Measured.**

`agentkernel/tests/test_v2344_the_queue_is_not_the_turns_work.py` -- **3 of
the 4 fail on the pre-fix tree** (`7bb6084`), and all three are
`AssertionError`s that name the budget:

| test | pre-fix | fixed |
|---|---|---|
| the queue wait is not charged to the turn | FAIL: `'model budget' unexpectedly found in 'the turn used its whole 1s model budget (2 attempts)'` | pass |
| a refused call does not spend the turn's budget | FAIL: the same | pass |
| the response carries the queue wait | FAIL: the response has no `queued_seconds` | pass |
| the model's own time is still charged | pass | pass |

## v2.2.345 -- THE REVIEW LOOP -- 2026-11-25

**THE LADDER MEASURED THE REVIEW LOOP, AND THE REVIEW LOOP DID NOT WORK.**
The difficulty ladder ran three briefs -- one file, three files, six files --
on the shipping build. The MEDIUM job's piece count went from **3 to 12**; the
HARD job's reached **25** for six files; and the MEDIUM job sat in `qc_review`
for **55 minutes** with every declared file on disk and every file QC-passed,
and it could not ship.

The ladder's report blamed a reviewer enforcing a contract the customer never
gave. **THE REVIEWER WAS NOT THE CAUSE. THE REVIEWER WAS THE VICTIM.** Every
one of those pieces was driven by the kernel, and every one of them drove a
piece that did not deserve it. Five defects, one story, all traced to a line
of the kernel and not to a prompt. The long form is [11.19] in the spec.

- **A PIECE IN `running` MEANS A WORKER IS ON IT.** The Programmer's turn ran
  out of its 900 s model budget and ended; its piece stayed `running` for
  ever. The delivery gate refuses to ship a job with a piece QC has not ruled
  on, and the stall watchdog looks for a running piece that has a file or a
  declared path -- so both gates said the job was fine while nothing could
  move. A turn that ends now ends the way a NORMAL turn ends: the work is on
  disk -> the kernel hands it to the reviewer; the work is NOT on disk -> the
  piece is failed with the reason and the COO is told to re-plan it. The
  provider paths are NOT touched: a parked job is resumed with its pieces
  intact (v2.2.145).
- **A REPLACEMENT INHERITS THE FILE OF THE PIECE IT REPLACES.** The COO's
  revision plan named the piece it replaced and did not repeat the output
  path, so the new piece was created with NO path at all -- and a piece with
  no path owns nothing, cannot be handed over, is invisible to the watchdog
  and blocks the ship. The kernel now reads the path from the ONE reader
  (`paths.piece_output_path`), so the model cannot get it wrong.
- **A PIECE WITH NO PATH OWNS NOTHING.** The ownership reader used to give the
  WHOLE declared set to any piece whose path the kernel could not read. The
  Designer's piece had no path, so it owned all three files, so the banned
  word in the PROGRAMMER's HTML failed the DESIGNER -- and the Designer redid
  the stylesheet three times for a defect it did not own. A finding that
  names a file is that file's problem; the piece that SHIPS the set owns the
  set (v2.2.186).
- **A REFUSAL THAT CARRIES A WAY OUT MUST BE CORRECTABLE.** The COO's closeout
  plan came back `already_submitted: true, correctable: false` with a note
  that said "call submit_plan again with a piece for each of them". The
  turn-stop rule ended the turn ON THE CALL THAT CARRIED THE WAY OUT, so the
  COO never acted on it. The flag now follows the CONSEQUENCE, not the error
  text.
- **THE REFUSAL MUST STATE THE TRUTH.** "This job's brief declares 3 file(s)
  and they are still owed" was false whenever the files were on disk: the
  count was the number DECLARED, not the number OWED. One reader now writes
  that sentence, and it names the files that are actually owed.
- **A PLAN WITHOUT A SHIPPABLE PIECE IS NOT COMPLETE.** The CEO is woken by
  "every FINAL piece has passed" and the delivery gate asks for the final
  pieces, so a plan that covers the brief and names no shippable piece
  produces a job that can never be handed over -- and the kernel said
  "plan_complete: true" while it happened. Completeness now has two facts,
  read by one reader, and the note says what is missing.
- **THE KNOWN LIST IS EMPTY.** Six briefs predated the ladder and still
  disagreed with their own rubric -- `bolt-brand-voice` (300/400),
  `reconcile-wallet-docs` (300/400), `pawpal-emails` (300/350), `tico-logo`
  (none/400), `miratent-translation` (none/100) and `neuragreet-system-spec`
  (none/800). Their prose now states the floor their rubric already
  enforced; **the rubric did not move**, and all 41 reference deliverables
  still score 1.000. The list stays as the gate: a brief that breaks the
  rule again goes back on it.

**Measured.**

`agentkernel/tests/test_v2345_the_review_loop.py` -- **9 of the 12 fail on the
pre-fix tree** (`8460270`), and every one of them is an `AssertionError` that
names the defect -- not an import and not an error:

| test | pre-fix | fixed |
|---|---|---|
| a replacement inherits the file it replaces | FAIL: the piece owns no file | pass |
| a piece with no path owns nothing | FAIL: it owns `alpha.html` | pass |
| a piece that owns a file still owns it | pass | pass |
| the refusal does not claim files on disk are owed | FAIL: "they are still owed" | pass |
| the refusal names the files actually owed | FAIL: `beta.css` is not named | pass |
| a refusal that carries a way out is correctable | FAIL: `correctable` is False | pass |
| a plan with no shippable piece is not complete | FAIL: `plan_complete` is True | pass |
| the note says what the plan is missing | FAIL: no `final: true` in the note | pass |
| a plan with a shippable piece is complete | FAIL: no `has_shipper` | pass |
| a running piece with no file is a stall | FAIL: nothing was reported | pass |
| a piece that just started is not a stall | pass | pass |
| a turn that ran out of budget leaves no zombie | FAIL: the piece is still `running` | pass |

The three that pass on both trees are the ones that must not change: a piece
that owns a file still owns it, a worker that started five seconds ago is not
a dropped worker, and a plan that covers the brief AND names a shippable piece
is still complete.

**THE MEASUREMENT IS WRITTEN BY A SCRIPT, AND THE SCRIPT HAS ITS OWN TESTS.**
`scripts/finalize_review_loop.py` reads the runner's part files and the on-disk
captures and writes the report. It holds the two rules this project keeps
meeting: **A MISSING MEASUREMENT IS NOT A ZERO** -- a brief with no part file
is a gap, and a gap is written as a gap -- and **BOTH NUMBERS TRAVEL
TOGETHER** -- the runner's number, which scores a job only once it has
SHIPPED, and the on-disk number, which scores what the company actually
produced, are different numbers, and a row that states one without the other
hides something. `evals/tests/test_finalize_review_loop.py` runs the script
against a temp directory and reads what it wrote. Its fixture is the RUNNER's
own row shape, so a change in what the runner writes breaks the test instead
of quietly emptying a dimension.

Its own test found a defect in the writer on the first run: the script wrote
the report and then **crashed on the line that said where it put it**, because
it assumed the report always lives inside the repo. A script whose exit code
lies about a write that already happened is a broken script. That is fixed, and
the fix stays covered by the test that found it.

## v2.2.346 -- THE PRIORITY TIER IS A PARAMETER, NOT A MODEL -- 2026-11-25

**THE CHAIN SPENT A REQUEST TO BE TOLD A MODEL DOES NOT EXIST.** Found by
the difficulty ladder, on the v2.2.345 build: the eval company's own log
says

    provider does not serve model MiniMax-M3-priority: Error code: 400 -
    invalid params, unknown model 'minimax-m3-priority' (2013)

**PRIORITY IS NOT A MODEL.** MiniMax's pricing page says it plainly: the
priority tier is a REQUEST PARAMETER for `MiniMax-M3` -- set
`service_tier` to `priority`, it costs 1.5x the standard rate. There is
no model called `MiniMax-M3-priority`.

The kernel had two things wrong and they compounded. **The decorated id
went on the wire**, so the provider was asked for a model it does not
serve. And **the tier was thrown away after it was set**: the thinking
block REPLACES `extra_body` wholesale and runs after the tier is written,
so the M3 links never got the priority admission the v2.1.11 rule was
written to buy them. The rule ran, and the next line undid it.

Every bot's chain has that link as its THIRD fallback, so every chain that
reaches its third link spends a request to be told the model does not
exist -- and the link that was supposed to buy faster admission when the
standard tier is slow bought nothing.

The fix keeps the convention and resolves it in ONE place: the link's
decoration says which TIER is wanted, and the model that goes on the wire
is the one the provider serves. The tier is set LAST, after the thinking
block, because a rule that a later line undoes is not a rule.

**Measured.** `agentkernel/tests/test_v2199_the_provider_serves_and_the_job_does_not_churn.py`
-- 5 new checks, **3 of them fail on the pre-fix tree (v2.2.345)**, every
failure an `AssertionError`: the wire asked for `MiniMax-M3-priority`, the
wire ended in `-priority`, and `service_tier` was `None` where it should
have been `priority`.

**AND THE DEAD-LINK TEST HAD TO CHANGE ITS EXAMPLE -- WHICH IS THE POINT.**
The dead-link machinery was tested with `MiniMax-M3-priority` as its
example of a model the provider does not serve. After this fix the kernel
never puts that id on the wire, so the fixture exercised nothing: the fake
provider was asked for a model the kernel no longer asks for. The example
is now `MiniMax-M3-long` -- a model id that is genuinely not served -- and
the machinery is still tested with the same assertions. The SEEDED chain
is unchanged on purpose: every link in it is a model the provider serves.

**AND THE LADDER'S MEDIUM BRIEF STILL STALLED -- FOR A DIFFERENT REASON.**
The COO's planning turn was handed the job at 06:57:44 and the provider
did not answer for thirteen minutes; the turn's 900 s budget was spent and
the job sat in `coo_assigned` with no pieces. The chain reached the
broken link one minute before the budget was gone, so a working priority
fallback would have had a minute to answer in: **the chain defect cost a
request, the provider's silence cost the brief.** The recovery worked --
the stall watchdog re-asked the COO at 07:16:01, 1097 s after the job
stalled -- and the brief was still not finished inside the runner's
window. Both facts are in the report.

## v2.2.347 -- THE DEAD END MUST END -- 2026-11-25

**THE LADDER MEASURED THE SHIPPING BUILD, AND THE MEDIUM BRIEF SCORED
0.000.** The job was `aaac9fdc` -- Beacon & Form's offline invoice
checker, a brief that declares three files -- and it ran for the full
3600 s and shipped nothing. The SIMPLE brief on the same build scored
1.000.

The hour, in order: the COO planned six pieces for five files; two of
them failed the deterministic check; the COO's re-plan was refused; the
kernel took the job over and planned it ITSELF, naming ONE file of
three; and then the stall watchdog detected the same stall twenty-six
times, published nothing every time, and the job sat there until the
runner gave up.

**THREE DEAD ENDS, AND ONE RULE.** A path that ends without changing
the state of the stuck thing is a dead end.

* **A DETECTION THAT CANNOT ACT IS NOW A STALL OF ITS OWN.** It has
  its own counter (`AGENT_STALL_MAX_NOOPS`), it backs off like any
  other recovery, and reaching the cap **ENDS THE JOB**. The re-ask
  budget could not have stopped it: that budget counts the re-asks that
  HAPPENED, and a recovery that published nothing is not one -- so the
  loop had no cap at all, and a job that could not be recovered hung for
  ever.
* **A PIECE MAY NOT DEPEND ON ITSELF.** The last shipper the job had
  carried its own id in its own `depends_on`, because the resolver falls
  back to the whole candidate list -- which includes the piece being
  resolved. A piece that waits for itself can never be ready.
* **A RUNNING ORPHAN THE PLAN DOES NOT OWN IS SETTLED.** The plan
  filter stopped the watchdog re-asking it, so the recovery published
  nothing; and a piece in `running` blocks the delivery gate for ever.
  The recovery now drops it, the way the reconciler drops the pieces a
  plan dropped.
* **AND THE SETTLE IS NOT A RE-ASK.** Two contracts meet in that one
  place, and they are split where their CONSEQUENCES split. The settle
  changes the STATE of the stuck piece, so the recovery still reports
  `published=False` and the budget is NOT charged -- while the watchdog
  counts the settle as MOVEMENT, so a job that was just unblocked does
  not grow the no-op cap and end in a failed state.

**TWO CHANGES WERE TAKEN BACK OUT.** The reconciler's guard for a
failed piece, and settling the piece on the general end-of-turn path.
Both were measured against the live job, and the measurement did not
support them: the failed pieces DID carry a verdict and a hash, and the
hand-over gate already reads the disk. A fix that cannot be proven is
not a fix -- it is a risk. Section 11.21.3 of the spec says what the
measurement was.

**Measured.** `agentkernel/tests/test_v2347_the_dead_end_must_end.py` --
5 checks, **4 of them fail on the pre-fix tree (v2.2.346)**, every
failure an `AssertionError`.

## v2.2.348 -- THE FINDING HAS AN OWNER -- 2026-11-25

**THE LADDER MEASURED THE v2.2.347 BUILD, AND THE MEDIUM BRIEF SCORED
0.000 AGAIN -- FOR A DIFFERENT REASON.** The SIMPLE brief scored 1.000.

The job was `9e63195d` -- Beacon & Form's offline invoice checker, three
declared files -- and it got much further than the one before it: the
plan was cut off by the provider and the kernel took the job over, the
stylesheet PASSED the QC, the page FAILED it, the COO re-planned, and
**the re-plan was accepted** (in v2.2.346 the same re-plan was refused).
Then the hand-over stopped the job cold.

**ONE RULE, TWO READERS.** The kernel asks whether a deliverable hangs
together on TWO paths. The bus path (v2.2.174) scopes the answer to the
files the PIECE owns; the auto hand-off path (v2.2.68) took EVERY error
in the set. So the rule the kernel already has -- "a finding that names
a file is that file's problem" -- was applied on one path and not on the
other.

The two dead rules were in the STYLESHEET, whose piece had already
PASSED; the piece being handed over was the SCRIPT's. The script's
worker was asked to fix a stylesheet it did not own, so it could not,
so the hand-off was refused for ever, so the piece stayed `running`, so
the delivery gate never opened. **A WORKER THAT CANNOT DO WHAT IT WAS
TOLD WILL NOT DO IT** -- asking the wrong worker is the same dead end
as asking nobody.

**THE FIX, IN THREE PARTS -- THREE DOORS, ONE RULE.** The hand-off's
problems are now the piece's problems, read with the SAME reader the bus
reads -- so a piece is not held hostage to a defect in another file, and
the reviewer stays the judge of the set. The ONE decision
(`set_completion_action`), which is what refuses the worker's OWN
hand-over -- the second refusal in the live log, nine seconds after the
first -- answers for the piece as well. And a worker may not rewrite a
file its piece does not own: the write-once exception listed the WHOLE
declared set, and the proof is in the package -- the page as packaged at
11:46:57 used `app-footer` and `app-title`, and the page a worker that
did not own it rewrote at 11:52:55 uses neither, while the stylesheet
still styles both. The set got DISAGREEER.

**Measured.** `agentkernel/tests/test_v2348_the_finding_has_an_owner.py` --
5 checks, **3 of them fail on the pre-fix tree (v2.2.347)**, every
failure an `AssertionError`. The other two are the invariants that were
KEPT: the piece that owns the set is still refused for the set's
problems, and still told about them.



## v2.2.349 -- THE CAP ENDS IN A STATE, AND THE FILE SET IS FIXED -- 2026-11-25

**THE LADDER MEASURED THE v2.2.348 BUILD: SIMPLE 1.000, MEDIUM 0.700 AND
DELIVERED, HARD 0.000 -- AND HARD DID NOT MOVE BECAUSE THE PRODUCT WAS
STUCK.** The NimbusDesk job (`9a17eb2c`) reached **31 pieces for a six-file
deliverable** and twelve files on disk, and the runner retired it on
timeout with the job still in `working`. Two defects are in that, and they
fed each other.

- **THE CAP ENDED IN A STATE AND THE KERNEL UNDID IT IN THE SAME BREATH.**
  The delivery gate asked the COO to re-plan three times ("ask 1 of 3" ...
  "ask 3 of 3" at 13:32:12, 13:45:47 and 13:50:47), the cap failed the
  job -- and fifteen seconds later the log says "the resume of 9a17eb2c
  starts a new attempt: the re-plan asks are counted from zero again".
  `_fail_stalled_task` gives a job up by RESUMING IT IN PLACE (v2.2.180),
  and that resume zeroes the re-plan counter (v2.2.299). v2.2.299 was
  written for the CUSTOMER's resume, which is a decision; the kernel's own
  revive is a loop, and the loop reset the cap that was meant to end it.
  From 13:51:22 to the runner's timeout at 14:17:58 the company logged
  "auto-deliver: task 9a17eb2c has FAILED subtask; skipping" every
  fifteen seconds with every bot idle. **The cap now ends in a state that
  STICKS: the job that spent its cap is FAILED and stays failed, and the
  customer's resume -- which goes through `_resume_the_job_in_place`
  directly -- still starts a new attempt.**

- **THE PLAN RENAMED THREE OF THE SIX FILES, AND THE KERNEL TOOK IT.** The
  brief declares six files in its `Deliverable contract:` block, and the
  first plan named them. The COO then re-planned three of them as
  `nimbusdesk-schema-r2.sql`, `nimbusdesk-readme-r2.md` and
  `nimbusdesk-api-r2.md`, and the kernel created the pieces at its word.
  Every later FIX landed on the renamed file, so the six files the brief
  asked for kept their broken content -- `nimbusdesk-app.html` was still
  the 209-byte truncated fragment it had been since 11:53 -- and the
  reviewer failed the package for "five extra files". **A plan item may
  not claim a file the brief does not declare: the offending ITEM is
  dropped, the rest of the plan is created, and the dropped item is named
  in the result.** The first plan of a job, the packaging piece, a piece
  that owns a folder, a file the job already owns and every DECLARED file
  are all still allowed.

**AND THE MEASUREMENT FOUND A SECOND BRIEF DEFECT: TWENTY-THREE BRIEFS
GATED ON SHAPES THEIR OWN PROSE NEVER SHOWED.** `reconcile-wallet-docs`
scored 0.750 and said "must match '(?m)^### ' at least 4 time(s), found 0".
The brief asks for six level-2 sections -- and says so -- and for "at
least 4 edge cases"; the rubric gates on four `### ` headings. The worker
wrote exactly what it was told and was failed for it. **A WORKER THAT
FOLLOWS THE BRIEF EXACTLY MUST NOT BE FAILED FOR BREAKING A RULE THE
BRIEF NEVER GAVE IT.**

The v2.2.345 gate checked the WORD FLOORS. It never checked the SHAPE
gates -- the `required_regex` patterns, the `min_counts` shapes and the
plain-substring sections -- and those are exactly the gates a worker can
comply with and still fail. The rule is now GENERAL: every gate a rubric
enforces must be satisfiable from the brief's own prose, and **TWENTY-THREE
BRIEFS NOW SAY IT**: `reconcile-wallet-docs` shows its level-3 edge-case
headings, `pawpal-emails` and `northstar-course-outline` show their bold
labels, `ledgerline-tax-workflow`'s own example used a HYPHEN where its
gate wants an EM DASH, `tico-logo`'s landing page said "the accented
spelling, exactly as written" and then wrote it UNACCENTED,
`harborlight-wordmark` forbade inventing a second typeface without ever
naming one, and `meridian-api-reference` said "Rate Limits must state the
limit" without stating a limit. One gate is left alone on purpose:
`grayling-settlement-reconciliation` gates on the fee and the net, and
those are COMPUTED from the statement the brief ships -- stating them
would hand the worker its own answer -- so `COMPUTED` in the test names
it, with its reason.

**AND A THIRD CLASS OF THE SAME THING: THE PER-FILE GATES, AND THE
`placeholder` BAN.** `beaconform-invoice-checker` scored 0.550 with
"beaconform-checker.html must match '(?i)<table'" and
"beaconform-checker.js must match 'toFixed\(2\)'" -- and the brief says
neither. `per_file_required` is a set of per-FILE regex gates, and the
general gate above did not read them. Eight briefs now say their shapes
(the table, the form, the `:root` block, the `@media` query, the hex
colour, the two decimals, the `viewBox`, the `## Shot 1` headings, the
price list's rows -- and every price is ASSERTED to be in that brief's
own prose before it is written). The same brief also banned the word
`placeholder`, and its deliverable is an HTML page with a textarea, so
the fidelity gate failed the page for using a FILLED attribute whose
whole purpose is to hold the example text. The v2.2.345 test already
stated that rule for the two other briefs that ship markup; this was the
third, and the test names it now. The long form is [11.24.2] in the
spec.

The gate is RED on the old briefs, on an `AssertionError`, and all 41
reference deliverables still score 1.000 -- because the fix moves the
PROSE toward the rubric and never the other way round. The long form is
[11.24] in the spec.

**Measured.** `agentkernel/tests/test_v2349_the_cap_ends_in_a_state.py` --
9 checks, **4 of them fail on the pre-fix tree (v2.2.348)**, every failure
an `AssertionError`.

## v2.2.350 -- A PIECE THAT OWNS A FOLDER IS NOT A PIECE -- 2026-11-25

**THE THIRD DEADLOCK, AND IT WAS NOT A PROMPT.** The NimbusDesk eval job
(`bfbd7daa`), measured on the v2.2.349 build that ships, 2026-11-25. The
file set was fixed and the churn was down, and the job still hung for the
last four minutes of its hour and shipped nothing: the runner scored it
**0.000** while the six declared files sat on disk, complete and correct,
at **0.700**.

**THE PLAN'S PACKAGING PIECE OWNED THE JOB FOLDER.** The kernel's own pin
puts a packaging piece's file at `jobs/<task>/` (v2.2.302: "a packaging
piece owns the JOB FOLDER: it is a check, not a file"). That path is a
DIRECTORY, no worker can produce it, and the kernel refused eleven
attempts over fifty minutes:

```
16:50:36 piece file not written: refusing run_python for Programmer
       (piece 6c36c88c) -- the file is jobs/bfbd7daa-.../ and a script
       cannot produce it
```

The kernel re-dispatched the same impossible piece ("piece not done:
Programmer produced nothing for piece 65d4b619 -- re-dispatching it
(attempt 1/2)"), and then the job HUNG: a piece that is `running` counts
as "still working", so the QC's re-plan ask waited for a piece that can
never be handed over.

```
17:24:50 qc_fail for task bfbd7daa is DEFERRED: 1 piece(s) are still
       working; the re-plan ask waits for them
```

**THE RULE ALREADY EXISTED, IN TWO PLACES, AND NEITHER WAS ON THESE
DOORS** -- and they disagreed: the bus reader used the old proxy ("the
last segment has no dot in it"), so a piece that owned `Dockerfile` was
read as a folder piece. **A PIECE THAT OWNS A FOLDER IS A CHECK, NOT A
WORKER PIECE: it can never be handed over, so it must not block -- not the
ship gate, not the re-plan ask, not the QC's fail ask -- and it must not
be re-dispatched.** There is ONE reader now
(`paths.piece_owns_a_folder`), and four doors ask it: the ship gate, the
re-plan gate, the QC's fail ask, and the v2.2.133 recovery (a folder
piece is FAILED, not re-dispatched). A real file with no extension still
blocks.

**Measured.** `agentkernel/tests/test_v2350_a_piece_that_owns_a_folder_is_not_a_piece.py`
-- 6 checks, **4 of them fail on the pre-fix tree (v2.2.349)**, every
failure an `AssertionError` and no errors. The long form is [11.25] in the
spec.

## v2.2.355 -- THE CHAIN FOLLOWS THE WIRING, AND A DISABLED PROVIDER IS OUT -- 2026-11-29

**THE OWNER ASKED FOR THREE THINGS AND NONE OF THEM WAS TRUE OF THE
PRODUCT.** "Start the project again, and make sure that if both local and
cloud apis are enabled the default one, if it does not work, tries and
loads the local one -- and also respect which one is enabled, so if only
local is enabled that should work, or if only cloud one is enabled that
should work. First study how everything works when it comes to the keys,
and make the proper adjustments." The study found three defects; the
adjustments are one rule.


**THE STUDY.** The key path is four hops: the operator edits a CONNECTION;
the connection becomes the company's ENVIRONMENT at spawn; the company
reads its CHAIN from the Bot table; the kernel WALKS that chain. All four
were read end to end on the deployed build, and the live facts were:

* the `custom` connection (the local wire) was ENABLED, pointed at
  `http://host.docker.internal:61888/v1`, and named the model
  `Ternary-Bonsai-2-27B-Q2_0.gguf`;
* **nothing was listening on 61888** -- the connection was refused from the
  host and from inside the container;
* the `llama-server` that WAS running was on port **58285**, serving
  **Ornith-1.5-9B-Q6_K.gguf**, under a different api-key;
* **the local model was in NO role's chain**: every Bot's chain was
  MiniMax models, and the one Bot that did name the local model had
  sector `local`, which no role maps to.


**THE FOURTEENTH DEFECT -- A DISABLED CONNECTION STILL REACHED THE
COMPANY.** The product's rule was already written down ("a DISABLED
connection contributes nothing to the company's env -- not a key, not an
endpoint"), and the code did not do it: `spawn_env()` can only ADD,
because it only carries what is enabled, but the company's environment was
INHERITED from the control plane, so the deployment's key for a provider
the operator had switched off was in it already and nothing removed it.
The operator switched the cloud off in the product, the product said
"disabled", and the company went on calling MiniMax. **A DISABLED PROVIDER
IS OUT -- NOT A KEY, NOT AN ENDPOINT, NOT THE COMPANY'S OWN KEY EITHER.**
A provider the operator took out of the deployment is out of the
deployment, not only out of the connection; the company's own key still
wins among the keys that ARE wired.


**THE FIFTEENTH DEFECT -- THE CHAIN DID NOT KNOW WHICH CONNECTIONS WERE
ENABLED.** The chain was whatever the operator had typed into a Bot's
`model_chain`, and it never heard which connections were enabled. So a
link to a DISABLED provider stayed in the chain and was asked anyway (the
call could only come back "missing key" -- the company spent a turn
learning what the operator had already said), and **the local wire was in
no chain at all**: "the cloud failed, so use the local model" was not a
property of the product, it was something an operator could get by
hand-editing every Bot's chain.


**THE SIXTEENTH DEFECT -- THE LOCAL MODEL WAS ASKED FOR BY A NAME NOBODY
NAMED.** Even in a chain, the local wire has to be asked for a model. The
control plane held that name -- the connection's `probe_model` -- and
delivered none of it, and the name it held was stale: a port that no
longer answered, a model the server did not serve. **THE MODEL A
CONNECTION SERVES TRAVELS WITH THE CONNECTION**, and the operator can
name it from the panel.


**THE RULE: THE ENVIRONMENT IS THE WIRING.** A provider is wired in a
company exactly when its key is in that company's environment -- because
that is what the control plane delivers for an ENABLED connection and
withholds for a DISABLED one. So the chain a role may use is decided by
the environment, and the three settings an operator can make are three
answers of ONE rule: a link whose provider is not wired is DROPPED; the
links that survive keep the operator's order, so the cloud stays FIRST;
and the local wire is the LAST link, so when the cloud does not answer
the chain walks on to the model the operator runs on their own machine.
The rule lives in ONE place -- `agentkernel/agentkernel/provider_chain.py`
-- and both the kernel's model client and the company runtime ask it. The
prefix tables moved there with it, so `RealModelClient._classify` and the
chain composer read the same facts instead of two copies of one list.

| enabled | the chain a role may use | what the role talks to |
|---|---|---|
| cloud + local | the cloud links, in the operator's order, then the local link | the cloud first; the local model when the cloud does not answer |
| local only | the local link alone | the local model |
| cloud only | the cloud links | the cloud |


**AND THE PROJECT DID NOT START.** The dashboard publishes on
`127.0.0.1:8080`, and the operator's own machine already had 8080: a
`llama-server` of theirs, serving a Qwen3-32B model, running since
2026-11-27 under a PowerShell of their own. `docker compose up -d` could
not bind it, so the dashboard did not come up -- the container was
created and stopped, again and again, while everything else ran. The
bind address was already an env var (`BIND_ADDR`) and the TLS port
already was (`TLS_PORT`); the HTTP port was the one that was not, and it
was the one that was in the way. **THE DASHBOARD'S PORT IS AN ENV VAR
NOW** (`DASHBOARD_PORT`), and its default is still 8080.


**MEASURED -- ON THE DEPLOYED BUILD, AGAINST THE REAL PROVIDERS.**
Every number was produced by the product's own machinery: the
connections are the product's own rows, the environment is built by
`docker_ops`, the chain is composed by `agentkernel.provider_chain`,
and the calls are made by `RealModelClient`. The chain composed is the
operator's own chain, read from the Bot table the company reads.

| configuration | the chain a role may use | who answered |
|---|---|---|
| both enabled | `MiniMax-M3.1-Flash`, `MiniMax-M3`, `MiniMax-M3-priority`, `MiniMax-M2.7`, `custom:<the local model>` | **the cloud**, 3 s |
| only the cloud enabled | the four cloud links, and NO local link | **the cloud**, 1 s |
| only the local enabled | `custom:<the local model>`, the cloud links GONE | **the local model**, 8 s |
| both enabled, the cloud's endpoint dead | the whole chain | **the local model**, 6 s |

The last row is the owner's ask: the cloud was asked first, its
endpoint refused, and the chain walked on to the model on the
operator's own machine -- with no hand-edited chain and no
intervention.

**THE SWITCH, LIVE.** The cloud connection was disabled through
the product's own API and enabled again afterwards, and the
company's environment -- built by the product's own delivery
function -- lost `MINIMAX_API_KEY`, and its chain became the
local link ALONE. So "disabled" now means the provider is OUT, all
the way down to the company. Three live company processes, read out of `/proc` while
they ran, every one of them carrying `MINIMAX_API_KEY`,
`CUSTOM_API_KEY`, `CUSTOM_BASE_URL` and `CUSTOM_PROBE_MODEL`.


**TESTS.** `agentkernel/tests/test_v2355_the_chain_follows_the_wiring.py`
(13 checks), `company-image/tests/test_v2355_the_role_chain_follows_the_wiring.py`
(4) and `control-plane/tests/test_v2355_a_disabled_provider_is_out.py`
(7), plus three checks in the dashboard's own suite. On the old tree:
**13 failed / 0 errors, 3 failed / 1 passed / 0 errors, 4 failed / 3 passed
/ 0 errors, and 3 failed / 202 passed** -- every failure an ASSERTION,
never an import error, because a test that cannot load the thing it is
testing has to say what is missing rather than raise at collection time.
On this tree: all green.

## v2.2.356 -- THE LOCAL WIRE IS A REPLACEMENT, NOT A FALLBACK -- 2026-11-30

**THE OWNER READ THE v2.2.355 RULE AND CHANGED ONE THING ABOUT IT, ON
PURPOSE.** "If both MiniMax and Local LM Studio are enabled, then
MiniMax is the priority and the local will be only if MiniMax is
explicitly disabled." And then: *"if Minimax is disabled keep it
disabled, do not auto enable it -- we use the local model instead."*

v2.2.355 shipped the opposite of that last clause: it made the local
wire the LAST link of EVERY chain, so the local model was what
answered whenever the cloud did not. A 9B model on the operator's own
machine was doing the company's work -- silently, under a job that was
billed as a cloud job -- and the v2.2.355 measurement showed it in the
open (the cloud's endpoint dead -> the local answered in 6 s -> the
product called it a success).


**THE RULE: THE LOCAL WIRE IS A REPLACEMENT, NOT A FALLBACK.** It is
added to a chain only when that chain has NO wired provider left -- no
wired link and no wired primary. So while the cloud is enabled it is
the ONLY provider, and a cloud failure is LOUD: the verdict travels to
the agent, which parks the job on a limit that resets, ends it on a
refused key, and retries and then fails on a transient error. With the
cloud switched OFF the local wire is what the role talks to, exactly as
before. And a chain the OPERATOR wrote that names the local model keeps
it, so a Bot the operator put the local model on keeps running on it
even while the cloud is on.

**THE ROLE'S PROVIDERS ARE ITS LINKS AND ITS PRIMARY.** The primary is
the model the client tries first, so it counts even though it is not in
the chain any more: a role whose chain is empty but whose preferred
model is a wired cloud model has a provider, and must not be handed the
local wire as a backstop. The chain composer takes the primary as well
as the chain -- in the kernel
(`agentkernel.provider_chain.effective_chain`) and in the company
(`company-image/app/main.py::_bot_chain_and_thinking`).

| enabled | the chain a role may use | what the role talks to |
|---|---|---|
| cloud + local | the cloud links, in the operator's order -- and NO local link | the cloud, alone |
| local only | the local link alone | the local model |
| cloud only | the cloud links | the cloud |


**THE LOCAL MODEL, TESTED AS THE OWNER ASKED.** LM Studio's
`llama-server` on port 58285, serving `Ornith-1.5-9B-Q6_K.gguf`:
from the host, a real completion in **11.7 s** with the right words and
a `stop`; from inside the control-plane container -- the path the
company actually uses -- the product's own machinery (the connection
row, `docker_ops`, `provider_chain`, `RealModelClient`) answered in
**3 s**: "ready".

**THE CLOUD CONNECTION STAYS OFF.** The owner asked for that
explicitly, so the live product runs on the local model and the
MiniMax connection is not switched back on.


**MEASURED -- ON THE DEPLOYED v2.2.356 BUILD, AGAINST THE REAL PROVIDERS.**
Every number was produced by the product's own machinery: the
connections are the product's own rows, the environment is built by
`docker_ops`, the chain is composed by `agentkernel.provider_chain`,
and the calls are made by `RealModelClient`. The chain composed is the
operator's own chain, read from the Bot table the company reads.

  both enabled             -> MiniMax-M3.1-Flash, MiniMax-M3,
                               MiniMax-M3-priority, MiniMax-M2.7,
                               and NO LOCAL LINK
                           -> THE CLOUD ANSWERED, 2 s, "ready"

  only the cloud enabled   -> the four cloud links, and NO local link
                           -> THE CLOUD ANSWERED, 1 s, "ready"

  only the local enabled   -> custom:<the local model>, the cloud links
     (THE LIVE STATE)         GONE
                           -> THE LOCAL MODEL ANSWERED, 1 s, "ready"

  both enabled, and the    -> the four cloud links, and NO local link
  cloud's endpoint is dead
                           -> RAISED APIConnectionError IN 0 s: THE LOCAL
                              MODEL WAS NOT ASKED

THE LAST ROW IS THE ROW THAT CHANGED. IN v2.2.355 IT READ "THE LOCAL
MODEL ANSWERED, 6 s". NOW THE FAILURE REACHES THE CALLER, WHERE THE
AGENT'S OWN MACHINERY DECIDES WHAT IT MEANS: A REFUSED KEY ENDS THE
JOB, AN EXHAUSTED WINDOW PARKS IT, A TRANSIENT ERROR IS RETRIED AND
THEN FAILS. THE 9B MODEL ON THE OPERATOR'S OWN MACHINE DID NOT ANSWER A
JOB THAT WAS BILLED AS A CLOUD JOB.

THE CLOUD CONNECTION IS OFF, AND STAYS OFF -- THE OWNER'S INSTRUCTION.
THE PRODUCT'S OWN ROWS SAY `minimax: enabled=False` AND `custom:
enabled=True`. THREE LIVE COMPANY PROCESSES WERE READ OUT OF /proc
WHILE THEY RAN: EVERY ONE OF THEM CARRIES CUSTOM_API_KEY (43 CHARS),
CUSTOM_BASE_URL AND CUSTOM_PROBE_MODEL, AND NO MINIMAX_API_KEY AT ALL.
THE CHAIN EACH OF THEM COMPOSES IS THE LOCAL LINK ALONE.

THE LOCAL MODEL ANSWERS FROM INSIDE THE CONTAINER, ON THE PATH THE
COMPANY USES: 3 s, finish_reason=stop, "ready", THROUGH THE
CONNECTION'S OWN KEY.

**TESTS.** `agentkernel/tests/test_v2356_the_local_wire_is_a_replacement.py`
(13 checks) and
`company-image/tests/test_v2356_the_local_wire_is_a_replacement.py` (5),
plus the two v2.2.355 checks the new rule supersedes. On the old tree:
**6 failed / 0 errors (kernel), 3 failed / 0 errors (company)** --
every failure an ASSERTION. On this tree: all green.

## v2.2.372 -- THE SELECTOR OFFERS ONLY THE COMPANIES THAT CAN TAKE THE WORK -- 2026-11-30

**A dropdown that offers a choice the product will refuse is lying.**

v2.2.371 shipped the "Select Company" dropdown. Verifying the DEPLOYED
stack showed what it had shipped: the dropdown listed EVERY company in
the company's registry -- the superseded ones and the stopped ones
included.

    Local Model Studio           running      port=51947
    Software Developer Corp      running      port=42597
    Northwind Labs               running      port=45651
    Northwind Studio             superseded   port=34507
    ...
    Software Developer Corp      stopped      port=52005

The registry is the company's HISTORY and that is the right list for the
registry. It is the wrong list for a selector: a customer who picked a
superseded company would get the refusal the dispatcher is built to give
-- 409, "the company you selected (Northwind Studio) is not running" --
which is right, and which the customer should never have been offered.
[11.44]

- **The rule.** THE SELECTOR OFFERS ONLY THE COMPANIES THAT CAN TAKE THE
  WORK. One reader of that question --
  `theCompaniesThatCanTakeTheWork` -- keeps the companies whose status
  is `running` or `starting`: the two states the dispatcher's own gate
  accepts. The dispatcher keeps its own gates (the port must answer,
  the spend floor must not be crossed); a browser cannot know those, and
  they are checked where they are checked. The automatic route is
  untouched, and so is the refusal.
- **The tests.**
  `dashboard/tests/v2-select-company.test.ts` gained a check: "the
  selector offers only the companies that can take the work". It renders
  the Home page against a registry holding a running company, a starting
  company, a superseded one and a stopped one, and asks which of them
  the selector shows. **RED on the old tree: 1 failure / 0 errors, on the
  ASSERTION** -- the old Home page took no companies at all, so it
  showed none. GREEN: 5/5. The four checks that were already there pass
  on BOTH trees.
- **Still open.** The spend floor and the port are checked at dispatch,
  not at picking; and the import defect (11.43.2) -- nothing checks
  that a deliverable can be imported -- is still open, and the round-3
  package the customer already has cannot.


## v2.2.383 -- A CHANGE REQUEST IS BUILT ON THE PIECE THAT PRODUCED THE FILE THE CUSTOMER NAMED -- 2026-12-01

**The customer asked about the data layer, and the revision came back carrying the server's
contract.** Found live on the operator's own Northwind Labs job (`48f3ba8f`), round 3,
2026-12-01, measured on the deployed v2.2.382 build.

v2.2.374 made a revision carry the PATH of the file the customer named. The path was right.
The PIECE the revision was built on was not: `changes._deliverable_subtask` picks a PASSED
piece -- the one the customer received -- and a file the QC never passed has no passed
piece. The customer's `data/fetcher.py` is exactly that file (its pieces were all
superseded, so it shipped uncertified), so the fallback handed over a piece for
`server/main.py`.

A change request about `data/fetcher.py` therefore produced a revision that carried the
server's contract (`Exposes /api/quote/{symbol} returning {...}`), the server's output line
(`Output: jobs/<id>/server/main.py`) and the server's chain -- while its own brief said
`WRITE TO THIS ONE PATH ... jobs/<id>/data/fetcher.py`. Two file paths and two contracts in
one work order, and the contract was about another file.

- **The rule.** A change request is built on the piece that produced the file the customer
  named. The revision replaces THAT piece, carries THAT file's contract, and its chain is
  that file's chain. One reader, `paths.the_pieces_that_named` -- the same reader the
  contract of a file is read through (v2.2.379), so the two cannot disagree about which
  pieces are about it. The fallback ("which piece did the customer receive?") is kept for a
  request that names no file.
- **The measurement.** On the live data, the reader answered `942c50ad` (the server's piece)
  for a change about `data/fetcher.py`; the same job's data layer contract -- read through
  the right reader -- was there all along: "Must-have 1: `_extract_quote` reads from the
  documented Yahoo endpoint `/v8/finance/chart/{symbol}` ...". The facts were in the job;
  the revision was built on the wrong piece.
- **The tests.**
  `agentkernel/tests/test_v2383_a_change_request_is_built_on_the_piece_that_produced_the_file.py`
  (7 checks), on the live job's shape: the server has a PASSED piece and the data layer
  does not. **RED on the old tree: 5 failed / 2 passed, every failure an ASSERTION** -- the
  failure text reproduces the live defect verbatim (the revision's `revision_of` is the
  server's piece id). GREEN: 7/7. The two that pass on BOTH trees are the kept
  invariants: a change about a file that HAS a passed piece is unchanged, and the revision
  still writes the path the customer named (v2.2.374).
  [11.55]

## v2.2.382 -- THE DELIVERED VERSION THE CUSTOMER ASKED TO CHANGE IS NOT A DRAFT WORTH KEEPING -- 2026-12-01

**The kernel threw away the customer's fix because it was two words shorter.**
Found live on the operator's own Northwind Labs job (`48f3ba8f`), round 3, 2026-12-01,
measured on the deployed v2.2.381 build.

The customer's quote route answered 500 because the server awaited a data layer that is
not awaitable:

> `rows = await fetch_quotes([clean])` -> `TypeError: object list can't be used in 'await' expression`

The Engineer did exactly what was asked -- it took the `await` off -- and the kernel threw
the fix away:

> kept the best draft for jobs/48f3ba8f-.../server/main.py: the candidate was worse (it
> is shorter than the draft already on disk (1014 words < 1016 words))

Two words. Removing `await` makes a file SHORTER, and the keep-the-best rule -- with no
deterministic checks to compare, the only signal is SIZE -- calls a shorter candidate
strictly worse. The delivered version stayed on disk, the fix was never made, and the
customer's package kept answering 500.

- **The rule.** THE DELIVERED VERSION THE CUSTOMER ASKED TO CHANGE IS NOT A DRAFT WORTH
  KEEPING. It is the BASELINE of the change, not a candidate for it, and a change that
  removes code is SUPPOSED to be shorter. This is the third member of one family:
  v2.2.329 (a file that is not WHOLE), v2.2.331 (a file the QC REJECTED), v2.2.382 (a
  file the CUSTOMER asked to change).
- **The rule.** One reader, `tools._the_file_on_disk_is_the_version_the_customer_asked_to_change`.
  It answers True only on three facts: the piece is a CUSTOMER-CHANGE piece (its `spec`
  carries the `change_request` and that request is still WORKING); the file on disk still
  holds the DELIVERED bytes, byte for byte the file of the base version (read through
  `changes.base_version_of` and `changes.version_files`); and the worker has NOT written
  that path in this turn -- so its own draft is still compared as a draft. A file that
  fails any one of them answers False: do not guess.
- **The tests.**
  `agentkernel/tests/test_v2382_the_delivered_version_the_customer_asked_to_change_is_not_a_draft_worth_keeping.py`
  (6 checks). **RED on the old tree: 5 failed / 1 passed** -- the live case fails on the
  ASSERTION and reproduces the live log line verbatim ("it is shorter than the draft
  already on disk (12 words < 13 words)"); the other four are ImportErrors, because the
  reader did not exist yet. GREEN: 6/6. The check that passes on BOTH trees is the kept
  invariant: a file nobody asked to change is still protected by keep-the-best.
  [11.54]

## v2.2.381 -- A CLAIM NAMES THE FILE BY ITS PATH OR BY ITS NAME -- 2026-12-01

**The kernel handed the job FOLDER to the piece that was supposed to rewrite one
file.** Found live on the operator's own Northwind Labs job (`48f3ba8f`), round 3,
2026-12-01, measured on the deployed v2.2.380 build.

The customer asked for a change in `server/main.py`, so the kernel built a revision
piece for that file. The piece's own brief says, word for word:

> The customer asked for a change in main.py. THAT is the file you write.

`paths.piece_is_a_packaging_piece` called that piece the PACKAGER. It looks for the
declared file's PATH ("server/main.py") inside the ownership sentence, and the
sentence names the file by its NAME ("main.py") -- so no declared file was claimed,
and the reader's other branch ("the claim names a file-like thing, so this piece
ships the package") said yes. The SECOND claim in that same brief is the kernel's
own paragraph, which is appended to EVERY piece ("The kernel builds
deliverable.zip ... NEVER write a zip, an archive, a manifest ..."), and it names two
file-like things, so the answer was true for the wrong reason: the piece did not
claim the archive -- the kernel told it not to write one.

The consequence was not cosmetic. A replacement piece for a packaging piece is
handed the JOB FOLDER, so the way out of the failed revision was:

> The output_path each replacement MUST reuse is: ec25b572 -> jobs/48f3ba8f-.../

-- a folder, not the file the customer asked about.

- **The rule.** A claim names a declared file by its PATH **or by its NAME** -- the
  same rule as v2.2.377's `tools._the_target_rel`. A bare name has to BE the token,
  so "app.json" is not a claim on "app.js", and a claim that names a DIFFERENT path
  with the same name ("tests/main.py") is a claim on that file, not on this one.
- **The rule.** THE KERNEL'S OWN WORDS ARE NOT THE PIECE'S CLAIM. One claim reader,
  `paths.the_claims_of`: the brief AND the assignment, minus the kernel's paragraph,
  minus the sentences that give a file to somebody ELSE ("Another worker owns
  styles.css").
- **The rule.** ONE reader for both questions. `piece_claimed_files` and
  `piece_is_a_packaging_piece` now read the SAME claims through the SAME matcher, so
  they cannot disagree about what a piece owns.
- **The measurement.** On the live data, the way out of round 3's four failed server
  revisions is now `jobs/48f3ba8f-.../server/main.py` -- the FILE. Before this, all
  four were handed `jobs/48f3ba8f-.../`, the job FOLDER. On round 4 the reader now
  says which declared file each piece claims (`f26bcf1a` -> `['server/main.py']`,
  `dd7fdc7d` -> `['data/fetcher.py']`) instead of calling the pieces that name a file
  by its NAME the packager.
- **The tests.**
  `agentkernel/tests/test_v2381_the_claim_names_the_file_by_its_path_or_by_its_name.py`
  (11 checks), on the REAL brief text of the live piece. **RED on the old tree: 5
  failed / 6 passed / 0 errors, every failure an ASSERTION** -- the failure text
  reproduces the live defect verbatim ("'jobs/<id>/' != 'jobs/<id>/server/main.py'").
  GREEN: 11/11. The kept invariants still hold: the customer's LumiGreet packaging
  piece is STILL the packager (v2.2.302), and a file given to another worker is
  still not claimed (v2.2.213). [11.53]

## v2.2.380 -- THE KERNEL RUNS THE FILE BEFORE THE REVIEWER RULES ON IT -- 2026-12-01

**The reviewer rejected a repair that was RIGHT, and the customer kept the version
that does not start.** Found live on the operator's own Northwind Labs job
(`48f3ba8f`), round 3, 2026-12-01.

The Engineer's repair of `server/main.py` imported cleanly. The kernel's own gate,
run on the very bytes the reviewer judged, said:

> IMPORTED OK
> routes: ['/', '/api/quote/{symbol}', '/api/quotes/{symbols}', '/healthz', ...]

The reviewer said:

> server/main.py does not start: the route /api/quotes/{symbols} declares 'symbols'
> as a plain string, but FastAPI 0.115 resolves that name to a path parameter and
> rejects it ...

The reviewer reads BYTES; it cannot know whether they import. The kernel can -- it
runs the file, in a child process, on every tick.

- **The rule.** THE KERNEL RUNS THE FILE BEFORE THE REVIEWER RULES ON IT. The gate
  is the authority on importability. The reader now has THREE states --
  `{"ran": True, "ok": True}`, `{"ran": True, "ok": False, "reason": ...}` and
  `{"ran": False, "ok": None}` -- and the third one matters: **an answer with no
  opinion is not an answer**, and it must never be used to refuse a verdict.
  `the_file_cannot_be_imported` stays as this reader's string form.
- **The rule.** The reviewer is TOLD the fact: `tools.attach_review_input` attaches
  `deliverable_import_check`, so the reviewer rules on a fact instead of guessing it.
- **The rule.** A verdict that CONTRADICTS the gate is REFUSED. `tools._record_qc_verdict`
  compares the verdict against the gate (via
  `verdicts.the_verdict_says_the_file_does_not_start`), records the refusal under
  `fail_contradicting_the_import_check`, and asks the reviewer again -- with the
  fact in hand.
- **The tests.**
  `agentkernel/tests/test_v2380_the_kernel_runs_the_file_before_the_reviewer_does.py`
  (3 checks): the reader's three states, the fact that reaches the reviewer's
  request, and the refusal of a verdict that contradicts the gate. **RED on the
  old tree: 2 failed / 1 passed, both failures an ASSERTION** -- the failure text
  reproduces the live defect verbatim ("the verdict must be REFUSED, not
  recorded"). GREEN: 3/3.
  [11.52]

## v2.2.379 -- THE RESCUE PIECE CARRIES THE CONTRACT OF THE FILE IT REBUILDS -- 2026-12-01

**The worker rebuilt the file blind, because the rescue carried a placeholder where
the contract used to be.** Found live on the operator's own Northwind Labs job
(`0e411279`), round 4, 2026-12-01.

The piece that first owned `server/main.py` carried the contract ("Exposes
/api/quote/{symbol} returning {...}"). Every rescue that replaced it carried the
placeholder the rescue planner writes -- `"server/main.py produced"` -- and a brief
that says "Build it to the job's own requirements -- the brief, the acceptance rules
and the other files of the set" and gives the worker NONE of them. The file was
rebuilt with `/health`, `/api/quotes` and `/favicon.ico` and no
`/api/quote/{symbol}`; the reviewer passed it, because the reviewer judges its own
piece (v2.2.376). The customer's package answers **404** for `/api/quote/AAPL` --
and the front end the customer received calls exactly that.

- **The rule.** THE RESCUE PIECE CARRIES THE CONTRACT OF THE FILE IT REBUILDS. One
  reader, `paths.the_contract_of_a_file(tasks, task_id, name)`: it walks the chain of
  `revision_of` and returns the newest real requirements, skipping the rescue
  planner's placeholder ("`<file> produced") and the revision label
  `REVISION_REQUIREMENTS_LABEL` (the PREVIOUS change's work list -- already done,
  not to be redone). The contract goes into the rescue piece's `requirements` AND
  into its brief, because a brief that names a contract and does not show it names
  nothing. Empty when no piece ever planned the file: then the job has no contract
  for it, and the kernel says so rather than inventing one.
- **The measurement.** On the live data, round 3's `server/main.py` carries a
  6-line contract that names the route ("Exposes /api/quote/{symbol} returning
  {"symbol", "price", "previousClose"}"), and `tests/test_fetcher.py` carries 5
  lines. Before this, the rescue carried one line -- `"server/main.py produced"` --
  which is a statement that a file exists, not what the file IS.
- **The tests.**
  `agentkernel/tests/test_v2379_the_rescue_piece_carries_the_contract.py` (7
  checks). **RED on the old tree: 5 failed / 2 passed** -- four of the five
  failures an ASSERTION, and the fifth an ImportError (the new reader and its
  constant do not exist yet, which is the honest shape of a reader that did not
  exist). The failure text reproduces the live defect verbatim ("it is told
  'server/main.py produced' instead"). GREEN: 7/7. [11.51]

## v2.2.378 -- THE REVIEWER GETS THE CUSTOMER'S CHANGE, NOT THE WORKER'S ASSIGNMENT -- 2026-12-01

**The reviewer refused to rule on a good revision -- because the request's brief was
the WORKER's work order, and the work order names a field the request does not
carry.**

Found live on the operator's own Northwind Labs job (`48f3ba8f`), round 3,
2026-12-01. The reviewer said:

> Cannot judge the revision: this request does not contain `previous_draft` (it is
> empty), so I cannot verify that only the requested change was made and the rest
> of main.py was left intact; also the visible content ends mid-line in the body of
> `fetch_quotes_batch`, so the tail of the file could not be inspected.

**TWO COMPLAINTS, ONE CAUSE.** The review request's `brief` was the piece's own
brief -- and for a revision that brief is the WORK ORDER ("WRITE TO THIS ONE
PATH", "the delivered text is in this message as `previous_draft`"). The review
request carries the before-state as `deliverable_previous_content`, so the
reviewer went looking for a field that is not there. And the work order is 4,728
characters of instructions the reviewer has no use for, charged against the
window the reviewer needed.

- **The rule.** THE REVIEWER GETS THE CUSTOMER'S CHANGE. One reader,
  `changes.the_review_brief(spec)`: for a revision it is the customer's own words
  plus the job's ORIGINAL brief -- the contract the change must keep -- read
  through the ONE reader of the original brief, never an earlier revision's
  assignment. For a FIRST delivery it is the job's own brief, unchanged. The
  brief is set in ONE place -- `tools.attach_review_input`, the ONE builder of
  the reviewer's view -- so the auto hand-over, the worker's own hand-over, the
  stall recovery and the re-ask all show the reviewer the same thing.
- **The rule.** THE FILE UNDER REVIEW'S OWN PREVIOUS VERSION IS NOT CUT BY A
  CAP. The before map capped every file at 8,000 characters. The window is the one
  limit and it says what it cut; a second, smaller cap does not get to, because it
  cuts without saying anything and it cuts the ONE file the revision is about. The
  file under review's before-state now gets the same bound the file under review
  itself gets, and the other files of the set stay context: they give way.
- **The measurement.** The same live request, before and after: the brief 4,728 ->
  1,360 characters, overhead 7,638 -> 4,221, room 17,846 -> 21,263 -- and the
  previous version of the file under review goes from **7,451 of 9,605 characters
  (cut)** to **9,605 of 9,605 (whole)**. The file under review itself stays whole
  at 9,609. The other file of the set is still cut (1,132 of 16,260), which is
  right: it is context, and the cut says so.
- **The tests.**
  `agentkernel/tests/test_v2378_the_reviewer_gets_the_customers_change.py`
  (5 checks), on the real hand-over and the real published body.
  **RED on the old tree: 3 failed / 2 passed / 0 errors, every failure an
  ASSERTION** -- the failure text reproduces the live defect verbatim ("this is
  8000 of 12012 characters of server/main.py"). GREEN: 5/5.

## v2.2.377 -- THE FILE UNDER REVIEW GETS THE ROOM, AND THE CONTEXT GIVES WAY -- 2026-12-01

**The reviewer was asked to judge a file that arrived with no characters -- because
the kernel spent the window on the job's chat log.**

Found live on the operator's own Northwind Labs job (`48f3ba8f`), round 3,
2026-12-01. The customer asked for a change to `server/main.py`; the Engineer
repaired it (9,605 bytes that raise on import -> 9,261 that run) and handed it to
the reviewer. The reviewer said:

> QC request for revision 2: I cannot judge this. The `deliverable_content` in
> the review request is empty ("0 of 9261 characters of main.py"). This is a
> REVISION ...

The company's model is a LOCAL one with a 16,384-token window, and the request
for that revision carried 102,887 characters. The measured numbers on the
deployed build:

- **budget 25,884** -- 16,384 tokens x 0.85 x 2.0 chars per token, less the
  QC's 1,968-character tool schema.
- **overhead 24,732** -- the shell of the body, 17,200 of those characters being
  the "BEFORE" map, charged IN FULL and ahead of the deliverable.
- **room 752** -- what was left for the 9,261-character file the reviewer had to
  judge.

And the "before" map was not the deliverable: it is built by walking the version
snapshot in sorted order, and `conversation.jsonl` sorts FIRST -- so the map held
8,213 characters of the job's CHAT LOG and 8,231 characters of a draft sidecar,
while the previous version of `server/main.py` was not in it at all. (The snapshot
itself carries a 1,046,618-byte `conversation.jsonl`.)

- **The rule.** THE FILE UNDER REVIEW GETS THE ROOM; THE CONTEXT GIVES WAY. The
  trim serves the room in order -- the file under review, then the "before" map
  (a revision is judged as a CHANGE), then the other files of the set (context) --
  and each is cut to what is left, with the cut marked. The before map is no
  longer overhead, and it is no longer passed through whole.
- **The rule.** THE "BEFORE" OF A REVISION IS THE DELIVERABLE'S FILES. One
  reader, `tools._previous_version_files(prev, target)`: the snapshot's own
  manifest names the files that version delivered, and the chat log, the archive,
  the `__pycache__` and the `.revisions` draft sidecars are not the deliverable.
  The file under review's own previous version comes FIRST.
- **The measurement.** The same request, before and after: overhead 24,732 ->
  7,498, room 752 -> 17,986, and the file under review goes from 752 of 9,261
  characters to ALL 9,261 of them.
- **The tests.**
  `agentkernel/tests/test_v2377_a_revision_can_be_reviewed_on_a_small_window.py`
  (7 checks), on the real request shape, with the window taken from the kernel's
  own budget reader and the operator's own 16,384 tokens.
  **RED on the old tree: 6 failed / 1 passed / 0 errors, every failure an
  ASSERTION** -- the failure text reproduces the live defect verbatim ("this is
  3360 of 9261 characters of main.py"). GREEN: 7/7.

## v2.2.376 -- THE REVIEWER JUDGES ITS OWN PIECE -- 2026-12-01

**The kernel failed a good file because another piece's file had not been written
yet -- and then charged the job a full rewrite for the privilege.**

Found live on the operator's own Northwind Labs job (`0e411279`), round 4,
2026-12-01. The deliverable is a SET of six files and the job builds it ONE
PIECE AT A TIME. Two pieces were written and handed over while three of the
others had not been written yet, and the reviewer failed BOTH of them for a
reason that had nothing to do with the file it was shown:

    FAIL -- the deliverable set is still incomplete against the brief's
    required_files contract: only 3 of 6 files are present (data/fetcher.py,
    frontend/index.html, server/main.py). The server itself satisfies its own
    requirements...

    FAIL -- deliverable set is incomplete against the brief: only 2 of the 6
    required files are present (data/fetcher.py, frontend/index.html).

Both pieces were re-planned and rewritten -- two whole document generations
each -- to be failed for exactly the same reason again. [11.48]

- **The rule.** THE REVIEWER JUDGES ITS OWN PIECE, AND THE KERNEL SAYS WHICH OF
  THE TWO IT IS. The review request now carries `set_state` -- `complete` when
  every declared file is on disk and is a deliverable, `incomplete` when other
  pieces are still writing theirs -- and `set_missing`, the names of the files
  that are not there yet. The reader is the SAME one the delivery gate asks, so
  the reviewer and the gate cannot disagree about what is missing.
- **The prompt obeys the fact.** While the set is incomplete, a file another
  piece owns is NOT the piece's failure. The production bar -- the rule that a
  set of static files for a product the brief says runs on a server is a
  picture of the product -- speaks only when the set is complete, because while
  the other pieces are still writing, the server may be the file that has not
  landed yet. What stays: a file that the file under review POINTS AT and that
  does not exist is still a FAIL, because that is a defect in the file.
- **The tests.**
  `agentkernel/tests/test_v2376_the_reviewer_judges_its_own_piece.py`
  (5 checks), on a real temp data root, a real task store and a real bus.
  **RED on the old tree: 5 failed / 0 passed / 0 errors, every failure an
  ASSERTION.** GREEN: 5/5.

## v2.2.375 -- A FILE THAT IS ON DISK BUT NOT DELIVERABLE MAY ALWAYS BE WRITTEN AGAIN -- 2026-12-01

**The kernel refused the repair of a broken file -- and told the worker to write
a file it had just told it not to write.**

Found live on the operator's own Northwind Labs job (`178ad5f5cb64`), round 3,
2026-11-30 -- the job whose package the customer already has. Its
`server/main.py` raises on import (`AssertionError: Cannot use 'Query' for
path param 'symbols'`). The customer asked for the repair, the kernel sent the
Engineer a piece to do it, and the Engineer's `write_file` was refused with a
message that contradicted itself:

    Your deliverable is a SET of 4 files and it is not finished.
    .../data/fetcher.py, .../frontend/index.html, .../packaging/build.py,
    .../server/main.py is already on disk. THE NEXT FILE IS:
    .../server/main.py (that file does not exist yet). Do this now:
    write_file(path=".../server/main.py", content=...)
    Do not write .../data/fetcher.py, .../frontend/index.html,
    .../packaging/build.py, .../server/main.py again -- it is already
    written and was NOT changed.

v2.2.373 made the DELIVERY gate answer NO for a file that cannot be imported,
and the WRITE gate -- whose question is "does this file exist YET?" -- read
that answer as "no, it is not there yet". So the set looked unfinished, the
repair write was refused, the same path was the one action and the one
forbidden file, and the message called a file that is on disk a file that
"does not exist yet". The Engineer answered in prose and the file was never
repaired. [11.47]

- **The rule.** A FILE THAT IS ON DISK BUT NOT DELIVERABLE MAY ALWAYS BE
  WRITTEN AGAIN. It is not a file the worker already has: it is the work the
  job still owes.
- **One reader, three gates.** `tools._the_file_on_disk_is_not_deliverable` is
  the write side's answer, and it is the sum of the two readers that already
  exist (the file is not a WHOLE file, or the file cannot be imported). The
  keep-the-best rule (a file that is not a deliverable is not a DRAFT worth
  keeping), the same-turn duplicate-write guard and the incomplete-set guard
  all ask THAT one, so the write gate and the delivery gate cannot disagree
  about what "on disk" means.
- **The message never contradicts itself.** A path is never both the action
  and a file not to write, and the action is described by what is TRUE: on
  disk but not a deliverable, rewrite it -- or not there yet, write it. The
  declared-set reader now gives THREE answers instead of one (missing, missing
  AND on disk, present), so no caller can get one answer without the others.
- **The tests.**
  `agentkernel/tests/test_v2375_a_file_that_is_on_disk_but_not_deliverable_may_always_be_written_again.py`
  (12 checks), on a real temp data root, a real task store and a real bus,
  with the job's own shape: three Python files in three folders and one of
  them that raises when it is imported. **RED on the old tree: 7 failed / 5
  passed / 0 errors, every failure an ASSERTION.** GREEN: 12/12. The five
  that pass on BOTH trees are the kept invariants: a healthy file on disk in
  an unfinished set is still refused and is left untouched, a file that is
  still missing may still be written, and a complete set may still be
  rewritten.

## v2.2.374 -- A REVISION CARRIES THE PATH OF THE FILE IT IS ABOUT -- 2026-12-01

**A change request that writes one file and is judged on another can never
succeed.**

Found live on the operator's own Northwind Labs job (`48f3ba8f`) -- the job
whose package the customer already has. The customer asks for a change, the
kernel sends a piece to do it, and the piece writes ONE file. The change
request carries that file as a NAME, because the customer's words name a file
by its name -- and every reader that needed the FILE rebuilt the path as
`jobs/<id>/<name>`. That is the wrong path for every file that lives in a
SUBFOLDER, and the round-3 job's data layer is `data/fetcher.py`. Three
readers were wrong at once: the dispatch built the draft path as
`jobs/<id>/fetcher.py` (a file that does not exist, so the worker was handed
NO current content to change); the QC's "has the change been made?" check
looked the before and the after up by NAME, so both came back empty -- and a
file that is not there reads as "unchanged", which judged a revision that had
done the work as work NOT done; and the revision's own `output_path` was the
file of whichever PASSED piece the fallback picked, and `data/fetcher.py` has
none. [11.46]

- **The rule.** A REVISION CARRIES THE PATH OF THE FILE IT IS ABOUT. The path
  is resolved ONCE, against the DECLARED set -- the one list that knows where
  the files live -- and every reader asks the same reader,
  `changes.the_target_path(spec, task_id)`.
- **The tests.**
  `agentkernel/tests/test_v2374_a_revision_carries_the_path_of_the_file_it_is_about.py`
  (8 checks), on the live job's own brief: the six files named in prose, with
  no structured spec. **RED on the old tree: 6 failed / 2 passed / 0 errors,
  every failure an ASSERTION.** GREEN: 8/8. The two that pass on BOTH trees
  are the kept invariants: a change about a file that HAS a passed piece still
  lands on that file, and the assignment still names the exact path to write.

## v2.2.373 -- A FILE THAT CANNOT BE IMPORTED IS NOT A DELIVERABLE -- 2026-12-01

**The customer received a server that cannot start.**

The same brief, the same company, run twice on the operator's own machine, and
BOTH rounds shipped a `server/main.py` that cannot be imported:

    round 3 (the package the customer already has)
        AssertionError: Cannot use `Query` for path param 'symbols'
    round 4
        ImportError: cannot import name 'get_history' from 'data.fetcher'

Both were proven by EXECUTION -- the package was extracted, the server
imported the way the customer imports it -- and the round-3 QC PASSED the file
that raises. Nothing caught it, and the reason was structural: the shipping
gate asked "do the declared files exist", the QC's deterministic checks had no
import check at all (the reviewer is a model that reads bytes and cannot run
them), and nothing asked whether a file still imports its SIBLINGS. There was
no reader of "can this file be imported?" at all -- `complete.py` answers
whether a file is a WHOLE file, and it is not a compiler. [11.45]

- **The rule.** A FILE THAT CANNOT BE IMPORTED IS NOT A DELIVERABLE.
  `agentkernel/agentkernel/importable.py` is the ONE reader of that question:
  it runs the file in a CHILD process, under a name that is not `__main__` so
  the deliverable's own entry point does not start a server inside the kernel.
  The scope is narrow on purpose: a file that is not Python is not its
  business; a file whose bytes do not PARSE is not a module (a reader that
  reports a good file as broken sends the job round the loop for ever -- that
  is how one job reached 1,391 pieces); a third-party module the customer has
  to install is not the job's business; a file that is slow is not broken; and
  SystemExit is a script, not a broken module.
- **One reader, four places.** The QC's deterministic check (the piece fails
  before the reviewer sees it), the owed-file reader (the file is still owed,
  so a replacement piece is planned), the write gate (a passed piece does not
  settle a file that cannot run) and the delivery gate (the package is not
  ready). The operator's off-switch is honoured by that one reader, and says
  so once in the log.
- **The tests.**
  `agentkernel/tests/test_v2373_a_file_that_cannot_be_imported_is_not_a_deliverable.py`
  (21 checks). **RED on the old tree: 17 failed / 4 passed / 0 errors, every
  failure an ASSERTION.** GREEN: 21/21, and the kernel suite is 2,966 passed
  / 6 skipped / 46 subtests with no slowdown against the old tree.
- **The avatar's version was the CLOCK, not the image.** The same CI run went
  red on one shipped test: the avatar's cache-busting version was the file's
  mtime, and the filesystem cannot resolve an mtime finely enough to tell two
  writes apart -- measured on this machine, 146 of 200 rapid writes shared one
  mtime. The image is served with `Cache-Control: immutable` for a YEAR, so a
  replaced avatar could keep showing the OLD portrait for a year. The version
  is now a hash of the image's BYTES, and the map and the upload response use
  ONE reader of it (they used to use two: the file's mtime and `time.time()`).
  The shipped test was also ORDER-DEPENDENT -- it passed only because another
  file left an empty API key in the environment, and on its own 12 of its 22
  tests failed with a 401.
  `control-plane/tests/test_v2373_the_avatar_version_is_the_image_not_the_clock.py`
  (5 checks): **RED on the old tree: 5 failed, every one an ASSERTION**, and
  the RED is forced with `os.utime`, so it cannot come back as a flake.

## v2.2.371 -- THE COMPANY THE CUSTOMER NAMED -- 2026-11-30

**A job is done BY a company, so the customer says which one.**

The operator asked for it in their own words -- "we need a way for us to
know what company is doing the job that is important. A selection dropbox
will work" -- and then said exactly where it goes: "Put it above the
'What would you like done' as 'Select Company'", and for the job record:
"We should also show the company doing the job in the Job record".
[11.42]

- **The defect.** The product ALREADY had the fact a selector needs: a
  thread carries `legacy:<company_id>` in `assigned_bots`, and the
  dashboard, the spend gate, the pollers and the change requests all READ
  it. The dispatcher -- the one place that decides anything -- never read
  it. It picked a company by a name-prefix rule over the Bot's sector
  (`SECTOR_LEGACY`), or by the first candidate in the database. A dropdown
  that does not select is worse than no dropdown: it promises a choice,
  records that choice, and then quietly does something else.
- **The rule.** THE COMPANY THE CUSTOMER NAMED IS THE COMPANY THAT
  WORKS. A thread that names a company MEANS it: the name is honoured, or
  the dispatch is REFUSED with the reason -- 409 "not on file" / "not
  running" / "not answering", 402 "cannot take this work: <reason>". It
  does NOT reroute: a named company that cannot take the work is refused,
  never quietly done somewhere else. A thread that names NO company keeps
  the automatic route, exactly as before. And a thread keeps exactly ONE
  marker -- on the old tree it ended up carrying both the customer's
  company and the dispatcher's own pick.
- **The job record.** The live view carries the company's NAME now
  (`legacy_company_name`): an id is not a thing a person reads.
- **The tests.**
  `control-plane/tests/test_v2371_the_company_the_customer_named.py`
  (5 checks) and `dashboard/tests/v2-select-company.test.ts` (4). Every
  check drives the real dispatcher and the real endpoints, which existed
  before this change -- so on the old tree each one fails on its
  ASSERTION, and not on an import of a module that was not there yet.
  **RED: 4 failures / 0 errors (control-plane), 3 failures (dashboard).**
  GREEN: 5/5 and 4/4, with the whole CI green.
- **The deploy was deferred ON PURPOSE.** `docker compose up` recreates
  the control plane, and that kills the company and the live measurement
  job with it. The release is committed and pushed (`900f37a`); the
  deploy follows the measurement in [11.43].


## The final measurement -- v2.2.371 -- 2026-11-30

**The same job on a 27B, and what the product refused to ship.**

This is the index entry for [11.43]. The spec section is the long form:
both rounds measured side by side, the nine verdicts the reviewer
caught, and the one defect both rounds share.

- **The measurement.** The operator's own brief ("Create a stock
  dashboard using yahoo finance data"), on Northwind Labs, on
  `ternary-bonsai-2.5-27b` (prism-ml/Ternary-Bonsai-2.5-27B-GGUF, 27B,
  Q2_0) with a 16,384-token window and one concurrent call. Job
  `a139735b`, dispatched through the product's own v2 API. The model was
  switched through `PATCH /api/v2/connections/custom` and the company was
  restarted so its environment carried the new model name.
- **THE HEADLINE: BOTH ROUNDS SHIPPED A SERVER THAT CANNOT START.**
  Importing the round-3 package's `server/main.py` raises
  `AssertionError: Cannot use 'Query' for path param 'symbols'` -- both
  its routes declare a PATH parameter and annotate it with `Query`, and
  FastAPI rejects that at route-registration time. **The QC PASSED that
  file.** The round-4 package fails to import for a different reason:
  `ImportError: cannot import name 'get_history' from 'data.fetcher'`,
  because the rewrite of the fetcher replaced the module's public API.
  **Nothing in the product checks that a deliverable can be imported** --
  and that is the next release.
- **What the reviewer caught.** Nine verdicts, every one a REAL defect:
  a data layer torn in half by the output-token limit, a stylesheet that
  shares ONE class with the markup it styles and NO id, a test suite
  whose fixtures were never written, an unused import in the packager, a
  rewritten fetcher with dead code and no price extraction at all, and a
  verification report the reviewer was shown before it existed.
- **The two models, side by side.** 12 pieces / 6 verdicts / 3 passed on
  the 9B; 23 pieces / 9 verdicts / 1 passed on the 27B. 192 plan
  reconciliations against 1. 447 watchdog refusals to ship a broken file
  against 0. The 27B model read 63 files and wrote 35; the 9B read 42
  and wrote 19 -- so the incoherence is NOT a failure of diligence. The
  bigger model wrote shorter code and agreed with itself LESS. The job
  was retired after 4,726 s (78.8 min); it never reached delivered.
- **The model asked a human twice**, in a product whose rule is "ZERO
  HUMAN IN THE LOOP EVER", and one of the asks was "tell me if I should
  mark this task 'delivered' based on best-effort evidence despite the
  open QC failure". The product refused it -- "1 of 1 final subtask(s)
  have not passed QC". That refusal is the good news in this
  measurement.
- **What this corrects.** §11.41 said the round-3 package was "real
  content -- not a description of code". That was true and it was not
  enough: the file is real code that dies on import.


## v2.2.370 -- THE PACKER PACKS THE DELIVERABLE, NOT THE JOB FOLDER -- 2026-11-30

**The customer's zip carries no bytecode.**

Measured on the operator's own live job (48f3ba8f) -- the job that
DELIVERED. [11.41]

- **The measurement.** The delivered package is 37,267 bytes and 15,532
  of them are `data/__pycache__/fetcher.cpython-312.pyc`. The worker ran
  its module, Python wrote the cache, and the packer packed the cache.
  It was in the manifest too -- seven files for six declared ones -- and
  15,529 characters of it were in the reviewer's request, whose whole
  budget is 32,768.
- **The rule.** THE PACKER PACKS THE DELIVERABLE, NOT THE JOB FOLDER.
  Python's compiled cache is left out of the manifest, out of the
  listing and out of the archive: the three readers that decide what
  ships, and ONE reader of what a compiled cache is, so they cannot
  disagree. A DECLARED `.pyc` still ships (v2.2.271) -- that file would
  be the customer's.
- **The tests.**
  `agentkernel/tests/test_v2370_the_packer_does_not_pack_bytecode.py`
  (5 checks) -- **3 of 5 fail on the pre-fix tree**, on the assertion
  and not on an import. The two that pass on both trees are the old
  contracts: the archive and the manifest still agree, and a DECLARED
  `.pyc` still ships.

## The final measurement -- v2.2.366 to v2.2.369 -- 2026-11-30

**The job delivered: six real files, on a local 9B, in 55 minutes.**

This is the index entry for [11.41]. The spec section is the long form:
what the job asked for, what the reviewer caught, what the kernel got
wrong on the way, and what this delivery still shows.

- **The measurement.** The operator's own brief ("Create a stock
  dashboard using yahoo finance data"), on Northwind Labs, on
  `ornith-1.5-9b` with a 16,384-token window and one concurrent call.
  Job `48f3ba8f` reached **delivered** 3,320 s after it was created
  (55.3 min), auto-delivered by the kernel watchdog. The customer gets
  `deliverable.zip` (37,267 bytes) with every file the brief named:
  `data/fetcher.py`, `server/main.py`, `frontend/index.html`,
  `frontend/styles.css`, `tests/test_fetcher.py`, `packaging/build.py`.
- **What the reviewer caught.** A REAL defect, in a file that looked
  finished: `_extract_quote` read flat keys while Yahoo's chart endpoint
  nests them under `quoteResponse.result[0].meta`, so every live quote
  came back `None` and the fetcher silently served its fixtures. That is
  the product working.
- **The four releases that got it there.** **v2.2.366** -- a piece owns
  one file, and the brief says so. **v2.2.367** -- a file has one owner,
  and the assignment is prose. **v2.2.368** -- a comment is not the
  deliverable: the QC failed a CORRECT stylesheet for the word
  "placeholder" in its design notes. **v2.2.369** -- the reviewer rules
  on what it was shown: the file under review was attached twice in
  every review request, and the kernel accepted a verdict on a file the
  reviewer had never been shown.
- **What this delivery still shows.** The package carries
  `data/__pycache__/fetcher.cpython-312.pyc` -- 15,532 of its 37,267
  bytes -- and the job's SHIPPER piece failed while the job shipped
  anyway, so one file in the customer's package was never certified.
  Both are kernel defects, and both are the next release.

## v2.2.365 -- A FACT ABOUT A MODEL IS FILED UNDER THAT MODEL -- 2026-11-30

**THE MEASUREMENT THAT SETTLES THE WINDOW.** The same production request
(the COO's own plan request for the live stock-dashboard job, built by the
deployed kernel with the live company profile and the live 14-role roster)
was replayed on BOTH of the operator's local servers, on 2026-11-30:

| | `:1234` (LM Studio, 4,096) | `:8080` (llama.cpp, 8,192) |
|---|---|---|
| COO plan | 200, `finish_reason=length`, room **299**, 286 of them REASONING, **0 tool calls** | 200, `finish_reason=tool_calls`, room **3,791**, **a complete six-piece plan** |
| COO plan, reasoning forced off | 200, `finish_reason=length`, room 297, 0 reasoning, prose instead of a tool call | -- |
| worker writes a file | never reached | 200, `finish_reason=tool_calls`, room **4,512**, **a real `data/fetcher.py`** (756 chars of runnable Python) |

The 4,096 window cannot host this work, and that is now measured twice
rather than inferred: the planner gets 299 tokens of room and spends 286
of them thinking, and even with the reasoning forced off it writes prose
instead of calling `submit_plan`. The 8,192 window produced the whole
six-piece plan in one call and then a real file.

**THE DEFECT THIS RELEASE FIXES.** The kernel LEARNS the window a provider
names for itself -- the server counts the tokens of a request that did not
fit and says so. That fact was filed under the PROVIDER. But both of the
operator's servers are the same provider (`custom`), so the moment the
operator plugged the 32B in, the 9B's 4,096-token window became the 32B's
window, and the 32B's plan would have been trimmed to fit a window that is
not its own -- and refused. The same went for the reasoning cost.

**THE RULE.** A fact the provider states about ITSELF is a fact about the
MODEL that was running when it said it. The learned window, the learned
chars-per-token ratio and the learned reasoning cost are now filed under
the model. The operator's `<PROVIDER>_CONTEXT_TOKENS` stays where it is:
per provider, because it is the operator's switchboard.

**TESTS.** `agentkernel/tests/test_v2365_a_fact_about_a_model_is_filed_under_that_model.py`
(6 checks). On the old tree: **4 failed / 0 errors** -- every failure an
ASSERTION. On this tree: 6 passed.

Still open, and stated in the spec: which server the company uses is the
operator's call, and the end-to-end run on the 8,192 server has not been
made yet.

## v2.2.364 -- THE GATE SAYS WHAT THE JOB OWES -- 2026-11-30

**THE REFUSAL WAS TRUE AND USELESS.** The v2.2.363 gate is right: it did
not ship the live stock-dashboard job (ba9706e8) with none of its six
files. But every 15 seconds it said only this:

    auto-deliver: task ba9706e8 (Build a stock dashboard) — no subtasks
    and no workspace files; skipping

A job that owes six files and has none of them looks EXACTLY like a job
that owes nothing. The operator's next question is always the same --
"what does it owe?" -- and the gate, which knew the answer, did not say
it. The reader had the contract; the gate had the missing list; the LOG
had neither.

**THE GATE THAT REFUSES TO SHIP NAMES THE FILES IT IS WAITING FOR.** It
now says how many files the job owes, how many of them are missing, and
which ones:

    auto-deliver: task ba9706e8 (Build a stock dashboard) owes 6 file(s)
    and 6 of them are missing (data/fetcher.py, server/main.py,
    frontend/index.html, ...); skipping

**TESTS.** `agentkernel/tests/test_v2364_the_gate_says_what_the_job_owes.py`
(3). On the old tree: **2 failed / 0 errors** -- every failure an
ASSERTION. On this tree: 3 passed.

Still open, and stated in the spec: the plan has still not landed, so
the job is still owed its six files -- and the operator's window and
concurrency choices are still the reason.

## v2.2.363 -- A BRIEF THAT NAMES ITS FILES IN ITS OWN WORDS OWES THOSE FILES -- 2026-11-30

**THE CUSTOMER WAS TOLD THE STOCK DASHBOARD SHIPPED. WHAT SHIPPED WAS A
BLOOD-WORK VISUALISER.** The live company, on the deployed v2.2.362 build,
2026-11-30. The job was "Build a stock dashboard", and the deliverable it
shipped was a single `index.html` whose title is:

    VitaChart - Northwind Labs - Blood Work Visualizer

A different product entirely, at a path the brief never named, delivered
**0.37 seconds** after the Engineer wrote it -- with no piece, no plan and
no QC. The customer got a one-file zip and a state of `delivered`.

**THE KERNEL COULD NOT SEE THE FILES THE CUSTOMER NAMED.** The brief says:

    ... a Python data layer (data/fetcher.py) ...; a FastAPI server
    (server/main.py) ...; a browser front end (frontend/index.html) ...;
    a static stylesheet (frontend/styles.css); a test suite
    (tests/test_fetcher.py) ...; and a packaging script
    (packaging/build.py) ...

Six files. `brief.declared_files` reads a DECLARATION BLOCK -- "Required
files:" or a "Deliverable contract:" block -- and this brief has none, so
the contract was **empty**. An empty contract makes the delivery gate
vacuous: it asks "are the files the customer asked for on disk?", and with
no declared files the answer is "there are none to be missing".

**THE GATE THEN FELL BACK TO "A FILE EXISTS".** With no pieces, the
watchdog counts the job folder's **root**: one `index.html` appeared, so
the job shipped, and the log said exactly what it did:

    auto-delivered by kernel watchdog: deliverable files exist

**THE FIX HAS TWO PARTS, BECAUSE THE GATE HAD TWO BLIND SPOTS.**

1. **THE READER.** A brief that names a file PATH in its own words OWES
   that path. The claim is narrow -- a path, with a code extension, never
   the kernel's own addressing (`jobs/<uuid>/...`), never a file the brief
   says is already there -- and it was **measured over every corpus the
   repo has** (the 41-brief eval corpus, the 360 jobs of the live
   companies, the 11 company profiles and every string in every test
   file): exactly **ONE** brief changes, and it gains exactly the six
   files the customer named. Zero false positives.
2. **THE GATE.** The owed set is asked **once**, and the no-pieces
   fallback counts the job's OWN files rather than the folder's root -- so
   a job whose files live in `frontend/`, `server/` and `tests/` is a job
   that has its files.

**THE FIRST CUT WAS MEASURED BY THE SUITE, NOT BY THE AUTHOR.** It
claimed the kernel's own addressing and an INPUT (the Ledgerline
`data/bank_feed.csv`), and four of the repo's own tests went red on it --
including the e2e, where the bookkeeping company owed its own input and
could not deliver. The last two rules are what that measurement asked
for, and the preposition rule was measured and **rejected**: it threw
away "the server side lives in server/app.js", which names a real
deliverable.

**TESTS.** `agentkernel/tests/test_v2363_the_brief_that_names_its_files_in_its_own_words.py`
(11). On the old tree: **10 failed / 0 errors** -- every
failure an ASSERTION. On this tree: 11 passed.

Still open, and stated in the spec: the false delivery is on the record
and the live job has to be measured again on the new build; the plan
still has to land before the six files can be built at all; the company
is still starved of provider slots; and the window is still 4,096, which
leaves a worker 95 tokens to write a file with.

## v2.2.362 -- A BUSY PROVIDER IS NOT A REFUSED REQUEST -- 2026-11-30

**THE PLANNER'S TURN BLAMED THE PROVIDER FOR A REQUEST THE PROVIDER NEVER
SAW.** The live company, on the deployed v2.2.361 build, 2026-11-30:

    the provider refused the request as invalid (the custom provider is
    over its request rate and the throttle could not get a slot: no
    concurrency slot was free within 90s); retrying it would repeat the
    mistake

The provider refused **nothing**. The KERNEL's own throttle -- the
company waiting for itself -- ran out of time waiting for a concurrency
slot, and that refusal has always been classified as TRANSIENT
(`ProviderThrottleRefused` carries a 429) and retried.

**THE LAST ATTEMPT CHANGED THE VERDICT.** The retry loop fell through to
the permanent path once the retries were spent, and the permanent path
says "the provider refused the request as invalid". So the turn told the
operator that a busy queue was a bad request -- and the operator's next
move would have been to look for a broken request instead of a busy
machine.

**THE CONSEQUENCES SPLIT, SO THE RULE SPLITS.** The error's verdict says
what it is; the retry budget says how long the kernel tries. Running out
of retries does not change what the error was. So a transient error whose
retries are spent now says the provider was **busy** and that the **next
turn picks it up** -- and the request is not failed by a busy provider.

**TESTS.** `agentkernel/tests/test_v2362_a_busy_provider_is_not_a_refused_request.py`
(5). On the old tree: **3 failed / 0 errors** -- every failure an
ASSERTION. On this tree: 5 passed.

Still open, and stated in the spec: the company is still starved -- one
concurrency slot for the local provider and fourteen roles that all wake
up for a new job, so the planner waits 90 seconds for a slot four times
over -- and the window is still 4,096, which leaves a worker 95 tokens to
write a file with.

## v2.2.361 -- THE ANSWER GETS THE ROOM. THE TEACHING GOES FIRST -- 2026-11-30

**THE REQUEST FIT. THE ANSWER NEVER ARRIVED. THE PROVIDER SAID WHY IN EVERY
RESPONSE.** Measured on the owner's own server, 2026-11-30, against the live
build:

    the server's window               4,096 tokens  (the setting says 16,384)
    the COO's fitted request         3,497 prompt tokens
    THE ROOM LEFT FOR THE ANSWER        599 tokens
    the answer's reasoning              692 tokens   <-- out of the 599
    finish_reason                     "length"
    message.content                   ""
    message.tool_calls                 []

**THE REASONING IS PAID OUT OF THE SAME ROOM AS THE ANSWER.** It is output
tokens: the model spent 692 of the 700 tokens it produced on thinking, and
the plan never started. The provider counts those tokens itself
(`usage.completion_tokens_details.reasoning_tokens`) and the kernel read
none of them.

**THE ROOM WAS SMALL BECAUSE THE KERNEL'S OWN OVERHEAD FILLED IT.** The COO's
five tools were 2,853 characters on the wire -- 964 tokens, 28% of a
4,096-token window -- and 1,103 of those characters were DESCRIPTIONS. The
Programmer's seven tools were 3,931 characters, 2,241 of them descriptions.
The contract is the tool's name and its parameter names; the descriptions
only teach.

**THE TEACHING GOES FIRST, ONE STEP AT A TIME.** When the answer does not fit:

1. the REASONING goes -- the kernel asks the provider for no reasoning
   (`reasoning_effort: "none"`, which that server honours: 692 -> 0);
2. then the TEACHING in the tool schema -- the descriptions go, the contract
   (the tool names, the parameter names, what is required) stays;
3. then the TEACHING in the prompt -- the sections that teach go, the rules
   stay, and the prompt says which teaching went.

The provider is the authority all the way down: the window, the
chars-per-token, the reasoning cost and the room are read from what the
provider says about itself, and the operator's setting is a CEILING, never
a floor. And some servers COUNT the reasoning while others only RETURN it
(measured on the operator's second server, llama.cpp with Qwen3-32B: the
usage reports no `reasoning_tokens` at all and the reasoning is in the
response's own `reasoning_content` field) -- the presence of the reasoning
is the same evidence as the count of it, so both are read.

**A PARAMETER THAT IS REFUSED IS DROPPED, AND NEVER SENT AGAIN.** A provider
that does not know `reasoning_effort` says so by name; the kernel goes on
without it and never sends it again.

Counted, and registered so a restart does not reset the counts:
`room_given_back_for_the_reasoning`, `room_given_back_for_the_tool_teaching`,
`room_given_back_for_the_prompt_teaching`.

**TESTS.** `agentkernel/tests/test_v2361_the_answer_gets_the_room.py` (21).
On the old tree: **17 failed / 0 errors** -- every failure an ASSERTION, and
the old tree's own behaviour is in the failure output: the room reads `0`
where the window and the request say 599. On this tree: 21 passed.

## v2.2.360 -- THE CALL CHANGES THE TASK IT NAMES -- 2026-11-30

**THE CEO ASKED TO PARK ONE JOB, AND THE KERNEL PARKED ANOTHER.** The
company's log, 2026-11-30:

    08:32:22 WARNING CEO update_task task_id mismatch: model said 5ba89a57,
    CEO is working on 5804c65b; using the current task.

`5ba89a57` was the **retired** Tico logo job. `5804c65b` was the **live**
dashboard job the CEO was woken for. The live job's record then carried
three notes about the OTHER job's QC defects -- a record that contradicts
itself -- and the job went on to fail with no progress. The same morning
the CEO also named `af9685b2`, `km_17938`, `pending` and `northwin`: ids
that name no job at all, and every one of them was answered by changing
the live job.

**THE CORRECTION WAS RIGHT AND IT WAS APPLIED TO EVERY STATUS.** v2.2.6 put
it there for a reason that is still right: "the CEO's ship step must mark
the task the CEO was woken for, not a stale id picked out of its history.
Delivering the wrong task is worse than delivering none." A **ship** names
"the job I am working on" by definition. A park, a fail and a decline are
not ships -- they name a job, and the kernel changed a different one.

**THE CONSEQUENCES SPLIT, SO THE RULE SPLITS.**

- a ship naming another task keeps the v2.2.6 correction -- it marks the
  job the CEO was woken for;
- every other outcome naming a task that EXISTS changes **that** task, and
  that task's own rules apply to it (the never-decline policy, the phase
  ladder, the delivery gate, the quality budget);
- an outcome naming a task that does NOT exist is **REFUSED**, with the id
  that is not there, the job the CEO is on, and the way out. The current
  job is not touched: there is no job to change.

Counted, and registered so a restart does not reset the counts:
`ceo_task_id_named_another` and `unknown_task_refused`.

**TESTS.** `agentkernel/tests/test_v2360_the_call_changes_the_task_it_names.py`
(7). On the old tree: **5 failed / 0 errors** -- every failure an ASSERTION,
and the old tree's own behaviour is in the failure output: "the live job
moved: TaskState.AWAITING_USER_APPROVAL". On this tree: 7 passed.

## v2.2.359 -- THE REQUEST MUST FIT THE PROVIDER, AND A JOB THAT CANNOT FIT MUST SAY SO -- 2026-11-30

**THE PLANNER NEVER PLANNED. THE PROVIDER SAID WHY, IN PLAIN TEXT, FOR
HOURS.** Northwind Labs was asked to build a stock dashboard (job
`5804c65b`, submitted through the product's own API). The job sat in
`coo_assigned` with 0 files on disk, 122 refused plans and 143 blocked
plans -- and the company's only provider, the owner's own local model
server, refused every single planner turn with this:

    Engine protocol predict request returned 400: {"error":{"code":400,
    "message":"request (4410 tokens) exceeds the available context size
    (4096 tokens), try increasing it","type":"exceed_context_size_error",
    "n_prompt_tokens":4410,"n_ctx":4096}}

**The request was 4,410 tokens. The window was 4,096.** Measured with
the server's own counter on the deployed build: the COO's prompt is
3,446 tokens (14,210 characters), its tool schema another 964, and the
CEO's whole request 2,409 -- which is why the CEO worked and the
planner did not.

**THE KERNEL BUDGETED AGAINST A SERVER THAT WAS NOT THERE.** The
window the kernel trims to comes from the operator's setting
(`CUSTOM_CONTEXT_TOKENS=16384`), and that setting was correct -- for
the server the operator MEANT to use. The server actually serving the
company has a 4,096-token window. The kernel had no way to know, so it
sent 4,410 tokens.

**AND IT CALLED THE REFUSAL AN INVALID REQUEST.** A 400 is "permanent"
(v2.2.342: the status decides), so the turn ended with "the provider
refused the request as invalid; retrying it would repeat the mistake",
the auto-delegation woke the COO again fifteen seconds later, and the
same 4,410 tokens went on the wire again. **The refusal carried
`n_ctx: 4096` in plain text and the kernel read neither number.**

**THE RULE: THE PROVIDER IS THE AUTHORITY ON ITS OWN WINDOW.**

- `model_client.context_overflow_facts(exc)` reads the window and the
  request's size out of the provider's own words. It is a SEPARATE
  question from `classify_provider_error` -- like the rate-limit
  question -- so the classifier's four verdicts do not change, and a
  busy slot (HTTP 500, no size) stays a hiccup.
- `context_budget.provider_window_tokens()` is the REAL window: the
  smaller of what the operator set and what the provider said. The
  operator's setting still caps it.
- The chars-per-token the provider MEASURED (3.87 for this request) is
  used instead of the pessimistic 2.0, because a provider that counted
  the tokens of a real request knows more about it than a constant
  does.
- `prompts.build_system_prompt(..., budget_chars=...)` builds the ROLE
  PROMPT to fit: the ROSTER is rendered COMPACT (the same roles, one
  line each -- the full block is 4,858 characters for seven roles), and
  if that is still not enough the sections that TEACH are dropped and
  the prompt says which ones. **The rules are never dropped.**
- A refusal that does not fit is REFITTED and RETRIED, not the end of
  the turn: measured on the deployed build, the request went from
  13,793 characters to 10,271.
- A job whose request cannot fit even after every refit is PARKED with
  the reason -- "the custom provider's window is 4096 tokens and this
  job's request does not fit it" -- so it stops spinning and the
  customer can read what is wrong.

**MEASURED, ON THE DEPLOYED BUILD (job `e51101dd`).** The kernel was
refused for size twice -- "the request did not fit the provider's
4096-token window (it was 5620 tokens); the prompt was refitted and the
call retried" -- and the third request was ACCEPTED. **The refusal is
gone.** Measured against the server's own counter, the fitted COO
prompt is 2,533 prompt tokens and the fitted request 3,497 -- so the
window leaves **599 tokens for the answer**, and a five-piece plan is
900-1,400 tokens of tool-call JSON: "the model response was cut off by
the output token limit (truncation 1)". The job was retired through the
product's own route.

**THE PLANNER STILL NEEDS MORE ROOM THAN 4,096 TOKENS.** The fitted
request takes 3,497 of the window's 4,096 tokens, which leaves 599 for
an answer that needs 900-1,400. The operator's server is their call; at
8,192 the same request leaves ~4,487 tokens, which is enough.

**TESTS.** `agentkernel/tests/test_v2359_the_request_must_fit_the_provider.py`
(20). On the old tree: **11 failed / 0 errors** -- every failure an
ASSERTION, and the old tree's own behaviour is in the failure output:
the refusal read as "(0, 0)", the request was called once and never
retried, the prompt did not shrink, the job was not parked. On this
tree: 20 passed.

## v2.2.358 -- ONE PIECE OWNS ONE FILE, AND THE PLAN SAYS WHICH FILE -- 2026-11-30

**THE JOB WAS NOT REFUSED. IT WAS ACCEPTED, PLANNED, DISPATCHED -- AND IT
BUILT NOTHING A CUSTOMER COULD USE.** v2.2.357 made Northwind Labs never
decline a job, and the same brief proved it: job `04c16867` (2026-11-30,
02:22 host time) was accepted with a **YELLOW** Sales verdict ("In scope and
clearly product-lead aligned (a dashboard with real data behind it is
exactly our wheelhouse), but the Yahoo Finance data layer is the real risk
worth flagging") and a **$1,200 real / ~$0.05 virtual** CFO quote ("feasible,
single-screen web app, using Yahoo Finance's free query API (no paid key
needed)"). The COO planned five real software pieces. **NOTHING REFUSED
IT.**

**THE PLAN NAMED FOLDERS.** Four of the five pieces were handed a FOLDER as
their file: `jobs/04c16867-.../server`, `.../frontend`, `.../tests`,
`.../packaging`. The kernel is built around one file per piece -- the worker
is told ONE path, the QC rules on ONE file, the hand-over gates ONE file --
so the kernel told the worker the truth in the worst possible way:

    Your piece is ONE FILE and it is NOT on disk yet:
    jobs/04c16867-.../packaging. Nothing you have run so far produced it.

No worker can produce a directory. The one that got through wrote the page's
HTML into a FILE named `frontend` -- and that page loads `styles.css`,
`app.js` and `vendor/plotly.min.js`: three files no piece owned and no
worker would ever write. The QC caught it by name ("Only 1 of 4 required
files is in the set"), and the job still could not move: the four folder
pieces stayed `running`, a running piece counts as "still working", so the
revision the CEO asked for could not be asked for.

**THE RULE: ONE PIECE OWNS ONE FILE, AND THE PLAN SAYS WHICH FILE.** A plan
item whose `output_path` names a FOLDER is REFUSED AT PLAN TIME, before a
single piece is created (`refused: "folder_shaped_piece_path"`, counter
`folder_shaped_piece_refused`). The refusal names EVERY offending piece --
a plan is atomic, so naming only the first would cost a turn per mistake --
and it names the way out: one piece per file, or the files as a LIST in one
piece, which the kernel splits into one piece per file (v2.2.307).

**THE READER IS NEW, ON PURPOSE.** `paths.piece_owns_a_folder` answers "is
this a folder ON DISK"; the new `paths.piece_output_path_names_a_folder`
answers "does this path LOOK like a folder" -- the question a PLAN can be
refused for. Two questions, two readers. A file that carries no extension
is still a file: `Dockerfile`, `Makefile`, `LICENSE`, `Procfile`,
`Caddyfile` and `.gitignore` are named in `paths.EXTENSIONLESS_FILE_NAMES`
and are never caught -- v2.2.350 learned that the hard way, when a rule that
caught `Dockerfile` "dropped the pieces that would have fixed them". The job
folder itself -- the packaging piece's, which the kernel packages itself --
is not caught either.

**THE PROMPT CARRIES THE RULE TOO.** The COO's rule 9 says it out loud, and
the plan example is no longer document-shaped: the old one taught
`jobs/<task_id>/<unique-name>.md`, and every software plan that came back
wanted a document.

**TESTS.** `agentkernel/tests/test_v2358_one_piece_owns_one_file.py` (18).
On the old tree: **12 failed / 0 errors** -- every failure an ASSERTION, and
the old tree's own behaviour is in the failure output: the folder-shaped
plan was accepted and DISPATCHED (`state=RUNNING`,
`output_path: 'jobs/task-1/frontend'`). On this tree: 18 passed.

**MEASURED, ON THE DEPLOYED BUILD (job `04c16867`).** The COO planned five
real software pieces and **four of the five `output_path`s were FOLDERS**:
`.../server`, `.../frontend`, `.../tests`, `.../packaging`. One worker wrote
a 2,244-byte file named `frontend` containing a page that loads
`styles.css`, `app.js` and `vendor/plotly.min.js` -- three files no piece
owned. The kernel packaged it (`deliverable.zip`, one file). **The QC caught
it by name:** "Only 1 of 4 required files is in the set ... styles.css,
app.js, and vendor/plotly.min.js were never written". The four folder
pieces stayed `running`, so the job could not move, and it was retired
through the product's own route.

The end-to-end measurement of the FIX was blocked, and the blocker was
measured: the same brief, run again (`5804c65b`), never got a plan because
the planner's request was 4,410 tokens against a 4,096-token window. That is
v2.2.359.

## v2.2.357 -- A COMPANY THAT NEVER DECLINES -- 2026-11-30

**THE OWNER'S BRIEF: "THE COMPANY NEEDS TO BUILD ANY KIND OF SOFTWARE OR
APP IT CAN NEVER REFUSE A JOB."** And the live company had just refused
one: Northwind Studio was asked for a stock dashboard on Yahoo Finance
data (job `ab245baf`, 2026-11-30 00:06 host time) and DECLINED it --
Sales said RED ("outside Northwind Studio's brand-work offering"), the
CEO said `update_task(status="declined")`, and at 00:20:30 the job was
dead. Zero pieces, zero artifacts.

**THE REFUSAL WAS THREE RULES, NOT ONE.** Sales' verdict vocabulary
says `red` MEANS decline. The CEO's prompt says a red verdict means
`update_task(status="declined")` and STOP. And the kernel has its OWN
gate (`bus._force_complete_barrier`) that declines a task on a red
verdict before the COO is ever asked to plan the work. Widening the
company's personas would have stopped the company WANTING to refuse;
it would not have removed the refusal.

**THE RULE: A COMPANY THAT NEVER DECLINES A JOB.** The policy is a FACT
about the company -- `company.json` carries `policy.never_decline` --
and the KERNEL enforces it wherever a job could be refused:

  * the PROMPTS: the CEO of such a company has no decline step, and
    Sales may not answer "red" at all;
  * the BUS: the kernel's red gate keeps the red as a RISK and lets the
    job go on to the COO (`sales_red_overridden`);
  * the TOOL: `update_task(status="declined")` is REFUSED, with the way
    out (`decline_refused`). **THIS IS THE GUARANTEE** -- no model can
    end a job by refusing it;
  * the DEADLINE WATCHDOG: a job that ran out of time FAILS (it was
    attempted); it is never DECLINED, which means "the company will not
    do it".

ONE READER: `agentkernel/company_policy.py` reads the company's own
`company.json`. The rule is SCOPED -- a company that has not asked for
it keeps its decline step. And the SCOPE stays data: Northwind Studio
is now **Northwind Labs**, a software-and-apps studio, because what a
company BUILDS is its personas, not a rule in the kernel.

**THE SWITCH IS THE PRODUCT'S.** `PATCH /api/companies/{id}` with
`{"never_decline": true}` -- and the company's own name, tagline, type,
personas and guardrails on the same route. The policy is written to
BOTH places that hold it (the database row the operator sees, and the
`company.json` the kernel reads at run time), because if the two could
disagree the switch would be a lie. The dashboard carries a "Never
decline a job" switch on the company page, and the kernel reads the
policy LIVE -- the company does not have to be recreated to pick it up.

**TESTS.** `agentkernel/tests/test_v2357_a_company_that_never_declines.py`
(13), `control-plane/tests/test_v2357_the_never_decline_switch.py` (11),
`dashboard/tests/v2-never-decline-switch.test.ts` (2). On the old tree:
**9 failed / 0 errors (kernel), 10 failed / 0 errors (control plane),
2 failed / 0 errors (dashboard)** -- every failure an ASSERTION. On this
tree: all green.

**MEASURED, ON THE DEPLOYED BUILD (job `04c16867`).** Sales answered
**YELLOW**, not red: "In scope and clearly product-lead aligned (a dashboard
with real data behind it is exactly our wheelhouse), but the Yahoo Finance
data layer is the real risk worth flagging". The CFO quoted **$1,200 real /
~$0.05 virtual**: "feasible, single-screen web app, using Yahoo Finance's
free query API (no paid key needed)". **Nothing refused the job.** The
company was switched through the product's own API -- Northwind Studio became
**Northwind Labs** (`software_studio`, "We build software and apps.") with
`policy.never_decline` on -- and reported healthy.

## v2.2.354 -- A DOCUMENT JOB HAS ONE OWNER, AND A REFUSAL NAMES THE FILE -- 2026-11-25

**ONE MORE BATCH, BECAUSE THE NINTH BRIEF DEADLOCKED IN A SHAPE THE LAST
BATCH DID NOT CLOSE.** The v2.2.353 batch fixed three defects; the Neuragreet
brief -- the one that never shipped, and scored 0.000 for it -- was
deadlocked in a fourth shape, and the fifth shape was inside the same turn.
Both are closed here.

**THE TWELFTH DEFECT -- THE FIRST PLAN STILL SPLIT THE DOCUMENT.** The
Neuragreet job (`34094845`) sat in `qc_review` with NINE pieces for one
document on the v2.2.352 build. The brief declares ONE file
(`neuragreet-system-spec.md`), and the COO's FIRST plan split it into three
side files plus a merge piece. The rule that says a plan may not add a file
the brief never declared EXEMPTS THE FIRST PLAN -- "the first plan is what
the job's file set IS" -- and that is right for a SET (the brief names a
page and its stylesheet, and the plan says which piece writes which) and
wrong for a DOCUMENT (the brief already named the one file). v2.2.353 made
the kernel drop a plan item that claimed an undeclared file, and the first
plan is the one plan the drop never reached. **A DOCUMENT JOB'S FILE SET IS
FIXED BY THE BRIEF, NOT BY THE FIRST PLAN, AND A DOCUMENT JOB HAS ONE
OWNER.** The first-plan exemption no longer applies to a document job; its
plan keeps exactly one piece -- the one that owns the declared file --
every other piece is dropped WITH THE REASON; and a plan that names NO
owner is REFUSED, in the words the rule is written in ("ONE owner"), not
started with nothing to do. A revision of the owner is kept, because the
file it owns is the file of the piece it replaces. The question is asked
once, by `tools.job_is_a_document`, which agrees with the reader the
delegation already uses. A SET job is unchanged.

**THE THIRTEENTH DEFECT -- A REFUSAL THAT ANSWERED ABOUT ANOTHER FILE.**
The Writer asked for `part-b-token-economics-security.md`; the kernel
redirected it onto the piece's own file (right -- a guessed name must not
become a deliverable) and then answered about THAT file, so the worker
learned nothing it could act on, wrote the same name again, and the turn
ended on "the same action was refused twice" with the content it had
written for the name it asked for SILENTLY DISCARDED. **A REFUSAL NAMES THE
FILE THE WORKER ASKED FOR, THE FILE THE PIECE OWNS, AND SAYS THAT THE
CONTENT WAS NOT SAVED.** The asked-for file is added AFTER the "one thing
to do" builder, because that builder REPLACES the note -- which is exactly
how the asked-for file used to disappear. And the worker's own view of the
shape is fixed: the turn that said "Your deliverable is a SET of 1 files"
now says ONE document.

**THE DEADLOCK, IN NUMBERS.** Nine pieces for one document; a Writer that
worked three pieces in one turn and lost the content of two of them; a
revision piece frozen in `running` with nobody on it for 1,491 s; a stall
watchdog re-dispatch at 00:01:01 that hit a provider connection error; a
merge piece blocked throughout; and the run timed out at 3,600 s with a
score of 0.000. The neuragreet row of the v2.2.352 ladder is 0.000 -- the
same shape as tico, and the two of them are the two briefs that declare ONE
file.

**THE TESTS.** `agentkernel/tests/test_v2354_a_document_job_has_one_owner.py`
(7 checks). Against the v2.2.353 tree: **5 failures, 2 passed, 0 errors** --
every failure an `AssertionError`, and the failure message carries the old
kernel's own words ("Your deliverable is a SET of 1 files"). Against the
fixed tree: 7 passed. The two that pass on both trees are the kept
invariants: a revision of the owner is kept, and a SET job's first plan is
still what the set is made of.

The long form is [11.29] in the spec.

## v2.2.353 -- A REVISION NAMES A PIECE, AND A JOB THAT DECLARES ONE FILE IS A DOCUMENT -- 2026-11-25

**THE OWNER ASKED FOR ONE BATCH OF FIXES INSTEAD OF ANOTHER ROUND OF
MEASURE, REPORT, PATCH, RE-MEASURE, AND THIS IS THAT BATCH.** The
nine-brief ladder on the v2.2.352 build measured nine jobs; three of the
nine were wrong in ways the product could fix, and all three are fixed
here, in one build, one deploy and one measurement.

**THE NINTH DEFECT -- A REVISION NAMED A PIECE THAT DID NOT EXIST.**
`spec.revision_of` arrives from the model, and the model writes "null"
when it means "no revision" -- as the STRING `"null"`, as `": null"`, as
`"False"`, and once as the empty dict `{}`. Every reader did
`str(spec.get("revision_of") or "")` and treated a truthy value as a
piece id, so a plan with no revision at all was accepted as a REVISION
plan (and a revision plan is exempt from the plan lock), the pin was
skipped, and the piece was told it had a rejection to answer. The live
table carries it: five of the five Beacon & Form pieces carried
`"null"`, four of the NimbusDesk pieces carried `": null"`, four of the
Bolt pieces carried `"False"`. **A REVISION NAMES A PIECE. IF THE NAME
IS NOT A PIECE, IT IS NOT A REVISION.** The name is checked ONCE, where
the plan enters the kernel, and a name that does not name a piece of
this job becomes `""`.

**THE TENTH DEFECT -- A GATE MEASURED ONE SPELLING OF A FACT.** The Bolt
brand-voice job COMPLETED and scored 0.750, and the guide it failed
carried every one of the ten facts the brief gave it ("The window is 30
days", "Two-year warranty on the frame and fork", "The warranty is two
years"). The gate wanted the strings `30-day` and `two-year`, and the
gate was case-sensitive while the brief's own substring checks are
case-insensitive. **A GATE ON A FACT MUST MEASURE THE FACT, NOT ONE
SPELLING OF IT.** Fifteen prose gates move (case-insensitive, hyphen or
space) and twenty-four token gates do not -- the code identifiers, the
HTTP header, the URL, the CSS declaration, the exact heading and the
exact line are the brief's spelling, and they stay. The ironclad defect
is case-insensitive too, so a defect that changes a fact changes it in
EVERY spelling. **This is a change to the BENCHMARK, and it is reported
as one.** The bar does not move: all 41 references still score 1.000 and
all 41 defects still break a gate.

**THE ELEVENTH DEFECT -- THE KERNEL CALLED A ONE-FILE JOB A SET.** The
Tico Coffee job timed out at 3,600 s with a PERFECT deliverable on disk
(7,439 bytes, 1,239 words, every required section, scored 1.000 against
the rubric) that the QC had PASSED at 23:09:49 -- and the job could not
ship. The brief declares ONE file, and the delegation the COO read said
"REQUIRED deliverable files: tico-logo.md. The deliverable is a SET OF
FILES, not one document ... and report the folder". The COO believed
it: it planned a set of three pieces on files the brief never asked for,
the reviewer judged those side files against the one-file contract and
failed them, and the job made ELEVEN pieces for one file. **A JOB THAT
DECLARES ONE FILE IS A DOCUMENT**, and the delegation now asks the ONE
reader that already knows the shape of a job; **A DOCUMENT JOB OWNS ONE
FILE**, so the final piece's exemption -- which exists for the packaging
piece of a SET job -- no longer smuggles in a second file
(`tico-logo-final.md`); and a revision must name a piece.

**THE TESTS.** `agentkernel/tests/test_v2353_a_document_job_owns_one_file.py`
(9 checks) and `evals/tests/test_the_gate_measures_the_fact.py`
(7 checks, 51 subtests). Against the v2.2.352 tree the two files give
**27 failures and 0 errors** -- every one of them an `AssertionError`,
and the failure message carries the old delegation's own words ("SET OF
FILES ... report the folder"). Against the fixed tree: 16 passed, 51
subtests passed.

The long form is [11.28] in the spec.

## v2.2.352 -- A VERDICT IS ABOUT THE BYTES IT JUDGED, AND A PIECE THAT CANNOT PROGRESS MUST END -- 2026-11-25

**THE LADDER MEASURED ONE JOB THAT COMPLETES, ONE THAT DOES NOT, AND ONE
THAT THE BENCHMARK ITSELF FAILED, AND THE OWNER ASKED FOR ONE BATCH OF
FIXES INSTEAD OF ANOTHER ROUND OF MEASURE, REPORT, PATCH, RE-MEASURE.**
So this release is that batch: the six deadlocks the on-disk evidence
named and the seventh the measurement named -- the benchmark's own rule
failed a correct deliverable -- all fixed at once, in one build and one
measurement.

**SIMPLE COMPLETES.** `ridgeline-standfirst` scored **1.000** on the
v2.2.351 build in three minutes, with no failed gate. **MEDIUM DID NOT.**
The Beacon & Form job (`6fc6d094`) timed out at 3,600 s with the job
still `working`; the delivery gate logged *"a subtask QC has not ruled on
yet"* every fifteen seconds and the re-plan ask logged *"1 piece(s) still
working"* for the same piece, until the runner gave up. **HARD SHIPPED
AND THE BENCHMARK FAILED IT.** `nimbusdesk-saas` scored **0.700**, its
job in state `done`, six files and 85,871 bytes, with the `constraints`
gate the only failure -- on a document the brief asked for. **THE FOURTH
BRIEF REPRODUCED THE MEDIUM DEADLOCK.** `bolt-brand-voice` (`be48a825`)
had its revision fail on the same unappended bytes and then sat in
`qc_review` while the delivery gate skipped it every fifteen seconds.

**THE EIGHT DEADLOCKS, AND THE RULES THAT CLOSE THEM.**

1. **A VERDICT IS NOT ATOMIC.** The verdict recorded the hash of a LATER
   read of the file than the one the reviewer judged, so the hand-over
   gate compared the file with itself and told the worker it had changed
   nothing -- three times, until the Bolt job (`18b30851`) died on the
   re-plan cap. **Read the bytes once, judge those bytes, record the hash
   OF THOSE BYTES.**
2. **THE PIN MOVED A REVISION OFF THE FILE IT REVISES.** Three pieces
   titled *"Revise NimbusDesk stylesheet"* each carried the job's ENTRY
   file (`nimbusdesk-app.html`) and none carried the stylesheet.
   **A REVISION OWNS THE FILE OF THE PIECE IT REVISES.**
3. **THE INHERITANCE RAN AFTER THE PIN**, and it only fills an EMPTY path,
   so it inherited nothing. **THE INHERITANCE RUNS FIRST, AND IT
   OVERRIDES.**
4. **A LOST REVIEW WAS INVISIBLE.** The stall detector's `qc_review`
   branch asked for a `deliverable_path` before it counted a piece in
   `in_qc`, and ended in `continue` -- so the piece the job was waiting
   for was invisible. **A PIECE THAT CANNOT PROGRESS MUST END.**
5. **THE RE-PLAN ASK WAITED FOR A PIECE NOBODY WAS WORKING ON.** A review
   owed for longer than the stall window is LOST. **THE ASK WAITS FOR
   WORK, NOT FOR A LOST REVIEW.**
6. **A MARKUP TOKEN IS NOT AN UNFILLED FIELD.** A correct stylesheet was
   auto-failed for styling `::placeholder`. **THE WORD IS BANNED FOR
   PROSE, NOT FOR MARKUP.**
7. **THE BENCHMARK FAILED A CORRECT DELIVERABLE.** The HARD brief scored
   **0.700** with every gate but `constraints` passing. The app's code
   contains no `fetch(` and no `XMLHttpRequest`; the API DOCUMENT the
   brief asked for mentions them once, in a sentence saying the app does
   NOT use them. **A BAN ON A TECHNOLOGY IN THE CODE IS A BAN ON THE
   CODE** -- and this one is a change to the BENCHMARK, not to the
   product: the same bytes score **1.000** with the ban scoped to the
   three files that are code.
8. **THE BENCHMARK FAILED A CORRECT DELIVERABLE AGAIN.** The MEDIUM
   brief COMPLETED for the first time -- state `done`, 14.5 minutes, where
   v2.2.351 timed out at 3,600 s -- and scored **0.700**. The ONE match was
   a COMMENT in the JavaScript: `* XMLHttpRequest, no web fonts, no
   external assets.` The app made no network call at all. Its prose
   promises "no network **calls** of any kind"; the gate was measuring the
   WORD, and the word was never given to the worker. **A BAN ON A
   TECHNOLOGY IS A BAN ON ITS USE, UNLESS THE PROSE NAMES THE
   TECHNOLOGY** -- the ban becomes call-shaped in the two briefs whose
   prose promises a call, and the brief whose prose says "No fetch, no
   XMLHttpRequest" keeps its token ban. A file that really calls
   `new XMLHttpRequest()` fails under the new rule too: the bar does not
   move.

The story, the rules and the measurement: [11.27].

**MEASURED.** `agentkernel/tests/test_v2352_the_verdict_is_about_the_bytes_it_judged.py`
-- 13 checks, **12 fail on the pre-fix tree (v2.2.351, `f9784a4`)**, every
failure an `AssertionError`, no errors. `evals/tests/test_the_ban_is_scoped_to_the_code.py`
-- **2 of 3 fail on the pre-fix briefs**, every failure an `AssertionError`,
no errors. `evals/tests/test_the_ban_measures_a_call_not_a_word.py` --
**2 of 6 fail on the v2.2.352 briefs**, every failure an `AssertionError`,
no errors. The 41 reference deliverables still score **1.000** (41/41): no
gate moved, the banned-phrase check became LOOSER (never stricter), and the
network-API bans moved from the whole set to the code, and from a WORD to a
CALL.

## v2.2.351 -- A PLAN THAT WENT THROUGH IS A PLAN, AND A BRIEF THAT OWNS ONE FILE SAYS SO -- 2026-11-25

**THE MEASUREMENT FOUND A FOURTH AND A FIFTH DEFECT, AND BOTH WERE THE
KERNEL'S OWN STATE.** The Bolt brand-voice eval job (`18b30851`),
measured on the v2.2.349 build that ships, 2026-11-25. The brief asks
for ONE file. The job reached **EIGHT pieces**, six of them owning the
same file, and it ended on the re-plan cap: "the job could not be
completed: 2 piece(s) of it failed and the plan was never replaced after
3 request(s) to the COO". The cap was spent on the kernel's own
mistakes.

**THE FOURTH DEFECT: THE KERNEL PLANNED THE JOB TWICE.** The kernel
REMEMBERS that a `submit_plan` failed, so a planner whose plan did not
go through can be rescued instead of leaving the job an orphan
(v2.2.139). That rule is right. But the flag recorded "a `submit_plan`
call in THIS turn FAILED" and the force-progress gate read it as "the
job's plan did not go through" -- two different facts, and only the
second is the one the gate needs. **Nothing ever cleared the flag.**

The log says both things in the SAME MILLISECOND:

```
17:32:51,087 INFO  turn ended after stop reason: submit_plan succeeded
                   (COO)
17:32:51,087 WARN  force-progress: COO on task 18b30851 -- the PLAN DID
                   NOT GO THROUGH (submit_plan failed), so the kernel is
                   planning the job itself
```

The plan HAD gone through. A `submit_plan` had failed earlier in the
same turn, the flag was set, and the kernel planned the job a SECOND
time -- on a job that already had a plan. The same contradiction is in
the NimbusDesk job's log (`bfbd7daa`, 16:40:51,109).

**AND THE RESCUE IS FOR THE ORPHAN.** A job whose pieces are still
working is not an orphan -- it is a job in progress -- and planning it
again gives its files a second owner. The Bolt job had three pieces in
flight when the kernel re-planned it.

**THE FIFTH DEFECT: TWENTY-FIVE BRIEFS DECLARED NO FILE SET AT ALL.**
The kernel builds a job's file set by PARSING the brief's own contract
block. A brief with no block -- and whose prose names the file only as a
path, which the heuristic scan does not read as a file name -- gives the
kernel **no file set at all**, and then the kernel holds nothing:

```
declared = [contract.get("required_files") or []]
if not declared:
    # The brief declares no file set: the kernel has no contract to
    # hold the plan to, and it does not invent one.
    return items, [], []
```

**TWENTY-FIVE of the forty-one briefs declared no file set** -- every
document brief but one. And the one that DID declare one
(`ridgeline-standfirst`) is **the only document brief that scored
1.000**. A brief that does not say what file it owes gives the COO
nothing to be held to, and the COO splits one file into three.

**THE RULES.** A plan that went through IS a plan. A job that is already
being worked on is NOT planned again. A brief that owns one file says
so.

**THE FIX.** ONE writer for the plan's state: the flag now tracks the
LATEST outcome, so a plan that goes through clears it (and so does an
idempotent `already_submitted`). ONE reader for the door:
`paths.pieces_still_working` -- a piece that is not over owns its file
(v2.2.337), and a piece that owns a folder owns no file a worker can
produce (v2.2.350), so neither counts -- and the rescue door asks the
JOB, not one tool call. Three log lines instead of one for two
situations, so the line says what the kernel is about to do. And
twenty-five briefs carry the contract block, naming their own file.

**THE RUBRIC DID NOT MOVE.** The rubric reads `rubric.required_files`
and `output_path`, never the prose -- so no gate moved, and all 41
reference deliverables still score **1.000** (41/41).

**THE FIRST PLAN IS STILL FREE.** v2.2.349 holds every plan after the
first to the brief's contract, and its first plan defines the job's file
set. That is a shipped, tested invariant and this release does not
touch it.

**Measured.** `agentkernel/tests/test_v2351_a_plan_that_went_through_is_a_plan.py`
-- 7 checks, **5 of them fail on the pre-fix tree (v2.2.350)**, every
failure an `AssertionError` and no errors. The same gate in
`evals/tests/test_the_brief_says_what_its_rubric_gates_on.py` fails on
the pre-fix briefs, on an `AssertionError`, with twenty-five offenders.
The long form is [11.26] in the spec.

CI: python scripts/ci_run.py -- every step green.

## The difficulty ladder -- three graded briefs, run live -- 2026-11-24

**A BENCHMARK THAT ONLY MEASURES WHETHER THE ANSWER IS CORRECT CANNOT
MEASURE WHETHER THE COMPANY CAN DO THE WORK.** Thirty-eight briefs, and not
one of them asked for a product. So three were added -- a **SIMPLE** one
file job, a **MEDIUM** three file tool with real arithmetic, and a **HARD**
six file SaaS with a schema and two documents -- and they were run through
the **real product path**, one at a time: `POST /api/v2/threads` ->
dispatch -> the company -> the deliverable -> the QC -> the package -> the
score. The report is `evals/live-report-difficulty-ladder.json`, and the
long form is [11.18] in the spec.

**THE THREE BRIEFS ARE IN THE PERMANENT SET.** They carry the same contract
as the rest: a rubric checkable without a model, a reference deliverable
that scores **1.000**, and a defect that **breaks a gate** (0.667, 0.700
and 0.700), so each can still fail. CI's fixture gate now proves all
forty-one are satisfiable, and `scripts/eval_benchmark.py --strict` proves
all forty-one can still fail.

**THE REFERENCE DELIVERABLES ARE EXECUTED, NOT JUST READ.** A rubric that
checks for strings scores a reference whose arithmetic is wrong. So the two
references with logic were **run** -- their own JavaScript, against a DOM
stub, in Node -- and their arithmetic asserted: 1,200.00 + 300.00 =
1,500.00, tax at 8.25% is 123.75, the total is 1,623.75, a total that
disagrees by more than a cent reads as a **Mismatch** naming both figures,
and a malformed invoice number is refused in plain words. Team at five seats
is $145.00, Scale at twenty is $1,980.00, Starter is $0.00, a reload keeps
the data. The SQL schema was **executed against an in-memory SQLite
database** and took a row through each of its three tables. **61 checks, 0
failures.**

**THE LADDER FOUND THREE BRIEFS THAT GATED ON SOMETHING THEIR PROSE NEVER
SAID, AND EVERY ONE OF THEM WAS FIXED BEFORE IT WAS MEASURED AGAIN.**

| brief | what the rubric wanted | what the brief said | the cost |
|---|---|---|---|
| `ridgeline-standfirst` | 120 words | nothing | a good, complete, on-brief standfirst of **114 words was FAILED** |
| `nimbusdesk-saas` | the literal `audit_log` | "three tables" | a table called `audit_entries` would have been failed for a spelling the brief never gave |
| `nimbusdesk-saas` | the literal `/api/customers` | "names the endpoints" | a document that said so, and explained why, was failed for not guessing a prefix |

The first pass of the SIMPLE brief scored **0.9925** and was **FAILED** on
the substance gate for those 114 words. The brief now states the floor.
**The second pass shipped and scored 1.000**, in 4.2 minutes, 244 words,
and the first pass is kept under its own name
(`evals/live-report-difficulty-ladder-firstpass.json`) so the two are never
confused.

**THE MEDIUM BRIEF DEADLOCKED, AND NOTHING IN THE PRODUCT NOTICED.** The
job sat at `coo_assigned` for **four minutes and forty-three seconds**: the
COO woke, its model call answered **200 OK**, and its turn **never ended**
-- there is no `turn ended` line for that COO anywhere in the company's log
and no traceback, because the agent loop logs both when they happen. The
auto-deliver watchdog said *"no subtasks and no workspace files; skipping"*
every fifteen seconds, and the stall watchdog never fired because its rule
is about a piece that is `running`, and **no piece was ever created**.

**THE CUSTOMER'S OWN `resume` RECOVERED IT IN TWENTY SECONDS.**
`POST /api/v2/threads/{id}/resume` -- the route a customer uses for a job
that stopped -- put the task `coo_assigned -> in_progress`, and the
**Programmer**, alive and idle the whole time, wrote the files. The QC then
passed the HTML and the JS and **failed the CSS for a real cross-file
defect**: the JavaScript writes `data-state="good"` while the stylesheet
keyed its colour rules to `[data-state="ok"]`, so **a passing invoice's
field messages never turned green**. A rubric that checks for the string
`8.25` would never have found that; the reviewer did, in one pass, and
named the fix.

**THE PLAN INVENTED A CONTRACT THE CUSTOMER NEVER GAVE, AND THE REVIEWER
ENFORCED IT AGAINST THE WORKER.** The brief specifies no ids and no class
names at all. The COO's plan invented twenty-eight of them and told the
Designer to use them *"EXACTLY"* and *"do not rename any listed one"* --
and the QC failed the HTML for not honouring a contract the customer never
gave, with a fix that renamed the worker's own ids. The HTML was on disk
**before** the plan existed. **The piece count went from three to twelve,
and the HTML and the JavaScript were rewritten after they had already
passed QC.** A requirement that appears after the work, from a plan the
customer never saw, and is enforced as if it were the customer's, is not a
contract -- it is a second brief, written by the company, and enforced
against the company.

**THE HARD BRIEF RAN THE REVIEW LOOP FOR AN HOUR, WITH TWENTY-FIVE PIECES
FOR SIX FILES.** The MEDIUM job went from three pieces to twelve; the HARD
job's piece count reached **twenty-five**. One of those pieces was not a
file at all -- it was dispatched to the Engineer as *"REPORT ONLY. Do not
create, edit, write or delete any file in the job folder"*, because the
`read_file` shim truncates at roughly 8 KB and the worker could not see the
tail of its own stylesheet. **The kernel solved a real problem and paid for
it with a piece.**

**AND THE WORKER'S FILE WAS CUT OFF IN THE MIDDLE.** The Programmer wrote
`nimbusdesk-app.js` and it ended with **four unclosed brackets**. The
whole-file reader saw it at once -- *"declared file nimbusdesk-app.js is on
disk but is not a whole file ... it ends with 4 unclosed bracket(s)"* -- and
the auto-deliver watchdog logged *"task d7cab996 is missing the declared
file(s) ['nimbusdesk-app.js']; skipping"*. **The file was on disk. The
wording was imprecise and the decision was correct:** a truncated file is
not the deliverable, and shipping it would have shipped JavaScript that
cannot parse. The ask was capped -- *"Programmer asked 3 time(s) ... and the
worker never produced them -- failing the piece instead of asking again"* --
and the cap ended in a STATE. The kernel refused the QC-rejected bytes
again: *"hand-off on disk REFUSED ... the version the QC REJECTED (content
hash `b51f580df1cf0b8ffd22875cae9de9c4`)"*.

**THE RUNNER'S NUMBER AND THE ON-DISK NUMBER ARE DIFFERENT NUMBERS, AND
BOTH ARE STATED.** The runner scores a job only once it has **SHIPPED**, so
a job that never closes scores 0.000 and says why; the on-disk diagnostic
scores what the company actually produced, with the same rubric. The MEDIUM
job: **0.000** from the runner, **1.000** on disk -- all three declared
files, 44,583 bytes against a 4,500-byte floor, plus two undeclared extras
the worker shipped for itself. The HARD job's first pass: **0.000** from the
runner, **0.700** on disk -- six files and 93,042 bytes, with the one
failing gate being the unstated `/api` prefix above.

**THE SIX BRIEFS THAT PREDATE THE LADDER AND DISAGREE WITH THEIR OWN
RUBRICS ARE NAMED, NOT FIXED.** `bolt-brand-voice` (prose 300, rubric
400), `reconcile-wallet-docs` (300 against 400), `pawpal-emails` (300
against 350), `tico-logo` (no word count against 400),
`miratent-translation` (none against 100) and `neuragreet-system-spec`
(none against 800). Their prose is what the shipped reports measured --
`neuragreet-system-spec` is in seven of them, the FINAL one among them --
so the fix belongs to a release that re-measures them. **They are listed,
with the number that has to move, in
`evals/tests/test_the_brief_says_what_its_rubric_gates_on.py`, which fails
if the list grows, if a brief is fixed and the list is not updated, or if
any other brief breaks the rule.** That test **fails on the tree before
this release**, on assertions, naming `ridgeline-standfirst` and
`nimbusdesk-saas`.

**THE HARD BRIEF WAS RUN AGAIN WITH THE CORRECTED BRIEF, AND IT FOUND TWO
MORE CHECKS THAT WERE STRICTER THAN THE BRIEF.** The re-run produced the
same six files -- and its API document says `GET /api/customers`,
`POST /api/customers` and `PATCH /api/customers`, so the third unstated
rule was the cause and not the worker. The job still did not close: the
piece count reached **twenty-five for six files** and the job was still
`working` at the timeout. The first scoring of those bytes was **0.550**,
and **both** failing gates were the benchmark's, not the company's:

| the gate | what it said | whose fault |
|---|---|---|
| `fidelity` | *"contains banned phrase: 'placeholder'"* | the benchmark's |
| `constraints` | *"nimbusdesk-readme.md must match '(?i)localStorage'"* | the benchmark's |

The fidelity gate read an HTML attribute -- `<input ... placeholder="Acme
Support">` -- as an unfilled template. The set already says how that is
handled: the **lumigreet** brief, whose deliverable is a real app, does NOT
ban `placeholder`, and neither does the **Programmer's role card**
(`[TODO, FIXME, NotImplementedError]`). The word is banned for prose, where
it means an unfilled field, and not for markup, where it is an attribute
NAME; the kernel's always-on template-slot rule is untouched. The
constraints gate demanded the camelCase token `localStorage` in a README
whose requirement was to say *where the data is kept*, and the worker's
README says *"the browser's local storage"*. **Neither change moves a bar
the brief set; both move a check toward the brief.** The same bytes,
re-scored, are **1.000** -- and **the runner's number did not move, and it
is the one that matters most: the job still did not ship.** The worker also
shipped **three files the brief never named**, one of them a package
builder -- and the kernel builds the package.

**THE MEASUREMENT TOOLING LOST ITS OWN EVIDENCE, AND THAT IS PART OF THE
MEASUREMENT.** The company log is truncated when its runtime restarts, so
the byte offset the driver took pointed past the end of the file and two of
the three windows came back **zero bytes** -- which reads as "nothing
happened" when thirty megabytes happened. The driver now falls back to the
tail of the log and says so in the first line of the file it writes. **A
missing measurement is not a zero, and a missing window is not an empty
job.**

## The final run -- v2.2.343 -- v2.2.344 -- 2026-11-24

**THE FINAL RUN WAS TAKEN. IT FOUND FOUR DEADLOCKS, AND ALL FOUR ARE THE SAME
SHAPE: A PATH THAT ENDS WITHOUT CHANGING THE STATE OF THE THING THAT IS
STUCK.**

The run is six briefs on the deployed **v2.2.343 -- v2.2.344** build -- the
customer's Neuragreet brief FIRST and then the same five standard ones, 2400 s
each, one at a time. Its report is `evals/live-report-stress-v2343.json`, and
the long form is [11.17] in the spec.

**IT TOOK THREE ATTEMPTS, AND THE FIRST TWO WERE KILLED BY THE HOST.**

| attempt | what killed it | the report it left |
|---|---|---|
| #1 | **C: ran out of space.** Docker's data VHD is 200.81 GB and is NOT sparse, so the WSL2 VM could not write; it froze and restarted every four minutes. | `evals/live-report-stress-v2343-interrupted.json` |
| #2 | **The host could not reach the control plane.** Docker's published-port forward was dead after the VM's restart loop: the connection was accepted and closed with **zero bytes**, and nginx -- which logged nothing -- never saw the request. | `evals/live-report-stress-v2343-port-forward-down.json` |
| #3 | **the run** | `evals/live-report-stress-v2343.json` |

Both of the first two are under their OWN names and are their own rows in the
table, because a report that cannot tell an infrastructure zero from a
product zero is not a report. The second one had to be renamed for a second
reason: the final run writes to `evals/live-report-stress-v2343.json`, and an
all-zero report left at the final run's own path would be read as the
measurement of the build that ships.

**THE HOST PATH WAS FIXED BY RE-REGISTERING THE FORWARD.**
`docker compose up -d --force-recreate --no-deps dashboard` re-created the
dashboard container and with it the published port. The control plane and all
three companies were untouched, and the product survived the host on its own:
the control plane rebooted and the supervisor respawned all three companies
(`supervisor: respawned=3 already_running=0 skipped=8 stopped=1`).

**AND THE TWO DEFECTS THE RUN BEFORE IT FOUND ARE GONE.** Measured on the
eval company's own log over the whole measurement window:

| what the log says | v2.2.342 | v2.2.343 -- v2.2.344 |
|---|---|---|
| the QC request reached the model with an EMPTY `deliverable_content` | **8 of 9** | **0** -- two requests carried 30,165 and 51,343 chars |
| "the minimax provider is over its request rate and the throttle could not get a slot" | **195** | **23** |
| "model call timeout (attempt N/4, 900s of 900s turn budget used)" | **103** | **0** |
| the provider REFUSING | 0 | **0** |

**Twenty-three refusals and ZERO dead turns.** (The v2.2.343 column covers
the WHOLE window -- the first attempt's start to the end of the run, all three
attempts and all six briefs -- so the comparison is if anything generous to
the old build.) The reviewer really saw the file,
and the QC really reviewed it: it refused three pieces for unfilled template
slots, one for length, one for a missing token-lifecycle table, one for a
regression, one for two hex values used but not documented -- and two
sections PASSED with concrete notes.

**WHAT THE RUN FOUND INSTEAD -- FOUR DEADLOCKS, AND NONE OF THEM IS SHIPPED.**

- **TWO PIECES OWN THE SAME FILE.** The plan was rolled back THREE times
  (`submit_plan: rolled back 3 subtask(s) -- dependency 'section-01-overview'
  could not be resolved`, and twice more), and each rollback left a file with
  TWO live owners: `b1375a88` and `c1f493bc` both supersede `f70a8c8c` for
  `section-04-05-architecture.md`, and `384c452f` and `fcdd8bb9` both
  supersede `8765d789` for `section-09-13-ops-risk.md`. **The job's own
  pieces show that two is an undercount**: five revisions of the architecture
  section, five pieces of the ops-risk section, and 26 pieces that ended as
  **24 superseded and 2 passed**. The auto-deliver gate
  waits for every piece, so the job sat in `qc_review` for 1,982 s with
  nobody acting -- and the stall watchdog made it worse by creating MORE
  duplicates and re-dispatching pieces that had already PASSED (`Redispatch
  was stale...`).
- **A REFUSED HAND-OFF LEAVES A PIECE `running` FOR EVER.** The Programmer
  wrote `index.html` and stopped without handing it over; the kernel's
  on-disk rescue picked it up and the hand-off was REFUSED three times
  (`the stylesheet has a rule for 'result__tip' but nothing in the page uses
  that class`). The piece stayed `running` -- and a piece that is still
  `running` makes the kernel DEFER the re-plan ask that the stylesheet's
  real QC rejection needs (`qc_fail ... is DEFERRED: 1 piece(s) are still
  working`). The piece waits for a re-plan; the re-plan waits for the piece.
- **A FAILED PIECE THAT OWNS A DECLARED FILE IS KEPT BY THE RECONCILE.** The
  QC refused the Sablewood mark for a real reason (`the deliverable manifest
  contains ONLY sablewood-mark.svg -- two of the three files this subtask
  assigns were never written`), the COO re-planned, and the reconcile said
  `KEPT 3 orphan piece(s) that own a declared file nobody else owns` --
  including the one that had already FAILED -- while superseding the three
  that could have moved the job on. Six pieces sat `blocked` on a piece that
  can never pass.
- **THE LOOP-BREAKER RETURNS AROUND THE PIECE'S OWN RECOVERY.** The Grayling
  Programmer tried to produce its CSV with a script; the kernel refused twice
  (`a script cannot produce it`), which is right; the first turn ended in a
  state and the piece was re-dispatched (`attempt 1/2`). The second turn hit
  the stuck-on-errors guard -- *"Breaking the loop so the next wakeup can
  drive a different action"* -- and **there was no next wakeup**. The guard
  returns early from `think_and_act` (`agent.py:3936`), and the v2.2.133
  recovery that re-dispatches an unfinished piece and fails it at the cap
  lives LATER IN THE SAME FUNCTION (`agent.py:4787`). The piece was left
  `running` with a third of its rescue budget unspent.

**AND THE CAPS END IN A STALL, NOT IN A STATE.** `force-progress: QC on task
35e0fffe has already been taken over 3 time(s) -- the kernel stops taking
over`. The repo's rule is that every retry/watchdog/guidance loop needs a cap
and that the cap must end in a STATE. A cap that leaves the job in
`qc_review` for ever is not that.

**THE RULES THE NEXT RELEASE MUST IMPLEMENT.** A file has exactly one owner,
even after a rollback. A refused hand-off ends in a state. A failed piece that
owns a declared file is superseded by its revision. A guard that ends a turn
must not return around the code that ends the piece. A cap ends in a state. And
a terminal job's work does not run: an event that names a PIECE of a terminal
job is dropped exactly like an event that names the terminal job itself, and a
terminal job's messages leave the agents' queues.

**NONE OF THESE ARE FIXED IN THIS BUILD, AND THIS ENTRY DOES NOT CLAIM THEY
ARE.** A fix needs an image rebuild, a rebuild interrupts a measurement, and
a measurement is only worth taking on the build that ships. They are the next
release's work -- and the next release will need its own measurement, because
a report on a build that no longer ships is not a measurement of what ships.

**AND A NOTE ON WHAT THE OPERATOR DID TO THE MEASUREMENT, BECAUSE A NUMBER
NOBODY MEASURED MUST NOT BE WRITTEN DOWN.** While retiring a stuck job, the
operator cancelled the WRONG thread -- the newest live thread in the eval
company was the NEXT brief's, not the stuck one. Two part reports reading
`the job did not ship (state: cancelled)` were produced by that. **Both were
deleted and both briefs were re-taken.** Their zeros were the operator's, not
the product's.

**AND THE NUMBER THAT MATTERS MOST: THE PRODUCT CAN BUILD A 1.000
DELIVERABLE AND STILL SCORE 0.000.**

The live runner deliberately does NOT score a job that never shipped -- the
deliverable file appears before the QC has ruled on it, and scoring that
would measure a draft. So the report's number is right: a job that does not
deliver scores 0.000. But the report alone cannot tell a reader whether the
WORK was bad or the DELIVERY was, so the files that were on disk were scored
separately with the same rubric, as a diagnostic. It is NOT the report's
number:

| brief | the report's number | the deliverable ON DISK | what that says |
|---|---|---|---|
| `ticoshop-roast-calculator` | **0.000** | **1.000** | **the work was perfect and the DELIVERY failed** |
| `neuragreet-system-spec` | **0.000** | **0.700** | the work was genuinely incomplete -- three of the brief's fourteen sections never landed |
| `sablewood-logo-suite` | **0.000** | **0.470** | the work was incomplete AND the delivery was blocked -- only `sablewood-mark.svg` (1,205 B) of the four declared files was ever written |
| `grayling-settlement-reconciliation` | **0.000** | **0.000** | nothing at all was written -- the job folder holds the conversation and no deliverable file, because the Programmer never got past its own first tool call |

The brew calculator is a PRODUCT failure with nothing wrong with the
deliverable: five files, a package, two pieces passed with real notes, and a
job that could not say so. The neuragreet brief is a BRIEF failure: it asks
for fourteen sections and about 400 KB, only three landed inside the budget,
and 2400 s is not a lot for that. The sablewood brief is BOTH: the work was
short (one of four files) and the delivery was blocked -- so 0.470 is the
honest score of what the customer would have received had the package shipped.
And Grayling is NEITHER the worker's fault nor a brief that is too big: it is a
job whose only two files were never started, because the one worker who owned
the first of them was swallowed by a loop-breaker that returned around the code
that would have re-dispatched it.

**A PRODUCT THAT WRITES BEAUTIFULLY AND CANNOT CLOSE ITS OWN JOB SCORES
ZERO.** That is the correct score for a delivery product, and it is why the
deadlock fixes are the next release's work rather than a nice-to-have.

**AND THE THIRD BRIEF FOUND THE SAME RULE AGAIN, AT A THIRD POINT IN THE
PIPELINE.**

The Sablewood logo suite wrote its mark, built the package, and the QC
refused the primary piece for a real and precise reason: *"Incomplete set:
the deliverable manifest contains ONLY sablewood-mark.svg (1205 bytes) --
two of the three files this subtask assigns were never written."* The COO
re-planned and the kernel inferred the revision. **The revision never became
a piece.** The failed piece was KEPT by the reconcile (*"KEPT 3 orphan
piece(s) that own a declared file nobody else owns"*) while the three pieces
that could have moved the job on were superseded, so six pieces sat `blocked`
on a piece that can never pass, and the auto-deliver gate refused to ship.

**AND THE FOURTH BRIEF FOUND THE SAME RULE AGAIN, AT A FOURTH PLACE: THE
LOOP-BREAKER'S OWN EARLY RETURN.**

The Grayling settlement (`1a6ef5b1`) is the brief the earlier runs kept timing
out **without ever starting**. This time it started: the CEO quoted it, the CFO
quoted it, and the COO's own plan did not go through (`the PLAN DID NOT GO
THROUGH (submit_plan failed), so the kernel is planning the job itself` --
**the same fallback that did not work for brief 2 either**). Three pieces; the
**Programmer** owned `grayling-settlement.csv` and depended on nothing. **It
never wrote it.** The log says why: it tried to produce the file with a script,
and the kernel refused twice (*"a script cannot produce it"*), which is right.
The first turn ended in a state -- the piece was re-dispatched (`attempt
1/2`), and the attempt was recorded on the piece, where it survives the turn.
**The second turn ended in nothing at all:**

```
08:52:57 v3 stuck-on-errors: Programmer got 4 consecutive error results.
         Breaking the loop so the next wakeup can drive a different action.
```

No second re-dispatch. No failure. No wakeup -- every agent's inbox was empty
for the remaining thirty-seven minutes. The piece stayed `running`, the two
pieces behind it stayed `blocked`, and the auto-deliver watchdog said the same
thing every fifteen seconds: *"has a subtask QC has not ruled on yet;
skipping"*.

**THE LOG MESSAGE PROMISES SOMETHING THE CODE DOES NOT DO.** It says the loop is
broken *"so the next wakeup can drive a different action"*. There was no next
wakeup. The guard returns early from `think_and_act`
(`agentkernel/agentkernel/agent.py:3936`), and the code that ends a piece in a
state -- the v2.2.133 recovery that re-dispatches an unfinished piece and
**fails it when the cap is reached** -- lives LATER IN THE SAME FUNCTION
(`agent.py:4787`). Both are inside `think_and_act`, which starts at line 2453.
**The guard returns before the recovery can run**, so the re-dispatch budget
(sitting at *attempt 1 of 2*) was never spent and the piece was left `running`.

**AND THE GUARD FIRED ON THREE OF THE FOUR DEADLOCKED JOBS** -- 07:08:06 on
the neuragreet job's Report Writer (a late symptom; that job had already
timed out at 07:04), 08:30:30 on the sablewood job's COO (it was trying to
RECOVER the job and was refused twice for reading `sablewood-favicon.svg`
*from another job's folder*, so the guard killed the turn that would have
fixed it), and 08:52:57 on the grayling job's Programmer (provably the
proximate cause: the piece was left `running` with `attempts [1]` of 2).

**THE REPO ALREADY KNOWS THIS SHAPE -- IT IS THE RULE v2.2.28 WROTE.** The stall
watchdog's own comment says a worker can *"drop its assignment (the
stuck-on-errors guard used to swallow it) and the subtask stays 'running'
forever"*. So there IS a rescue -- and **IT MISSED BY THREE MINUTES.** The rule
fires at `running_stall_seconds = 2400` after the job entered `in_progress`
(08:52:00), which is 09:32:00 container time; the runner's budget was 2400 s
from the brief's start (08:49:04), which is 09:29:04. **A watchdog threshold of
2400 s and a brief budget of 2400 s means a deadlock that begins at the start of
a brief can NEVER be rescued inside that brief.** The product's watchdog and
the benchmark's budget both have to move.

**FOUR BRIEFS, FOUR PLACES IN THE PIPELINE, ONE RULE.**

| brief | the dead end | why it never ended |
|---|---|---|
| `neuragreet-system-spec` | a file with **two owners** after a plan rollback | the gate waits for every piece, and a duplicate waits on a file the other duplicate owns |
| `ticoshop-roast-calculator` | a **refused hand-off** left a piece `running` | a piece that is still `running` makes the kernel **defer** the re-plan that would fix it -- and the piece waits for the re-plan |
| `sablewood-logo-suite` | a **failed piece that owns a declared file** was KEPT by the reconcile | everything that waits on it waits on a piece that can never pass |
| `grayling-settlement-reconciliation` | the **loop-breaker's early `return`** | it returns before the piece's own recovery can run, and the watchdog that would have rescued it fires three minutes after the budget is spent |

**THE RULE, AND IT IS ONE RULE: A DEAD END MUST END IN A STATE.** A file has
exactly one owner. A refused hand-off ends in a state. A failed piece that
owns a declared file is SUPERSEDED by its revision -- the reconcile must not
keep a piece that has already failed. A guard that ends a turn must not
return around the code that ends the piece. And a cap must end in a state: the
force-progress cap stopped the forcing and left the job in `qc_review` for
ever, which is a stall and not a state.

**AND THE RULE HAS A GENERAL FORM, WHICH IS WHY FOUR DIFFERENT BUGS LOOK LIKE
ONE BUG.** Every one of the four is a path that *ends* without changing the
state of the thing that is stuck:

| the path | what it ends | what it must end |
|---|---|---|
| the plan reconcile | a file with two owners | one owner |
| the hand-over gate | a piece `running` | the piece handed over, re-opened, or failed |
| the reconcile's orphan rule | a failed piece that still owns a file | the file's revision |
| the stuck-on-errors guard | a turn, with the piece untouched | the piece re-dispatched or failed |

**A PATH THAT ENDS WITHOUT CHANGING THE STATE OF THE STUCK THING IS A DEAD
END.** That is the one sentence all four defects obey, and it is what the next
release has to enforce.

## v2.2.342 -- 2026-11-24

**THE STATUS DECIDES FIRST, AND A PHRASE NEVER OVERRULES IT.**

- The story, the rule and the measurement: [10.249].

v2.2.341 shipped a classification that the live server contradicted within the
hour. This is the correction, and it is the second half of the same lesson: a
diagnosis has to be checked against the runtime before it is shipped.

**WHAT HAPPENED.** v2.2.341 read any message containing "Context size has been
exceeded" as `permanent`, and it did so BEFORE the status rule ran. The reason
was the local server's own words. The reason it is WRONG is the same server.

The server is llama.cpp launched as
`--ctx-size 16384 --parallel 4 --kv-unified`: **four slots sharing ONE
16,384-token context**. A request that fits when the server is idle does not
fit when a neighbour is holding part of that context -- and the server says so
with the same words it uses for a prompt that genuinely does not fit.

Measured, live, against the owner's server:

| what was sent | what came back |
|---|---|
| 67,200 chars (20,452 tokens), alone | HTTP **400**, JSON `request (20452 tokens) exceeds the available context size (16384 tokens)` |
| 53,760 chars (16,372 tokens), alone | HTTP **200**, `in=16372 out=12` -- the answer was cut off at 12 tokens |
| 18,240 chars (3,472 tokens), alone | HTTP **200** in 3.1 s |
| 13,650 / 20,774 / 18,246 chars, alone | HTTP **200** |
| **52,800 chars, while slot 1 was decoding** | HTTP **500**, `Context size has been exceeded.` in 2.0 s |

The **400** is the genuine refusal, and the status rule has always called a 400
`permanent` -- the request is wrong, and repeating it repeats the mistake. The
**500** with the plain-text body `Context size has been exceeded.` is the
server's shared context being partly used by a neighbour -- and the very same
request comes back 200 the moment the neighbour is gone.

**AND IT SHOWED UP IN PRODUCTION, IN THIS PRODUCT, ON THIS RUN.** The local
company's Programmer wrote its files into a request that the server refused
with that 500. v2.2.341 filed the refusal as `permanent`, so the turn ended
with *"the provider refused the request as invalid (Error code: 500 - Context
size has been exceeded.); retrying it would repeat the mistake"* -- and the
programmer wrote nothing. The kernel was right about the words and wrong about
the consequence: the words were the server's, and the consequence belonged to
the server's state, not to the request.

**THE RULE. SPLIT IT WHERE THE CONSEQUENCES SPLIT.** A phrase is evidence of
what a server SAID. It is not a verdict, and a verdict may not overrule the
status the server actually sent:

- a **4xx** is `permanent` -- the request is wrong;
- a **5xx** is `transient` -- the server is busy, and it will answer in a
  moment, so the request is worth retrying;
- **no status at all** falls to the phrase, and the phrase is `permanent`.

The consequence is the whole difference. v2.2.341 made a busy slot fatal and
killed work that was only waiting for the server to free up. The kernel's own
throttle says the same thing in its own words -- *"the custom provider is over
its request rate and the throttle could not get a slot: no concurrency slot was
free within 90s"* -- and it retries, because that is exactly what it is.

**Measured.**

`agentkernel/tests/test_v2342_the_status_decides_first.py` -- **1 of the 7
fails on the pre-fix tree** (`f4b12a9`), and it is an `AssertionError`:

| test | pre-fix | fixed |
|---|---|---|
| a busy slot 500 is transient | FAIL: `'permanent' != 'transient'` | pass |
| a real overflow 400 is still permanent | pass | pass |
| a plain 500 is still transient | pass | pass |
| the phrase with no status is permanent | pass | pass |
| a rate limit is still transient | pass | pass |
| a refused key is still dead | pass | pass |
| an empty plan is still periodic | pass | pass |

## v2.2.341 -- 2026-11-24

**THE PROMPT MUST FIT THE PROVIDER, AND THE ROLE PROMPT IS NOT CONTEXT.**

- The story, the rule and the measurement: [10.248].

The owner's own local model server -- llama.cpp, `Ternary-Bonsai-2-27B-Q2_0`,
CPU-only, a **16,384-token window** -- ran the whole crew through the product
for the first time, and the product could not finish a job on it.

**WHAT HAPPENED.** The `custom` connection was filled and the product's own
probe answered it (`ok: true`, `answered: true`, HTTP 200 in 1.3 s). A
company was created whose every role resolved to the local model through an
exact-twin Bot row, and a real work project was submitted to it. The CEO,
Sales and CFO turns all ran on the local model -- 23,455 tokens, four calls,
zero cloud tokens. Then the COO's turn came back:

```
HTTP/1.1 500 Internal Server Error
model call transient error (attempt 1/4): Error code: 500 - Context size has been exceeded.
```

...four times, and the job sat at `coo_assigned` with **no files on disk** and
no reason anybody could see.

**WHY.** The kernel's context ceiling is **60,000 CHARACTERS**, and the
kernel itself estimates that at ~24k tokens (2.5 chars per token) -- half
again the whole window. The ceiling was sized for a 512k-token cloud
provider, and the kernel had no idea that the provider in front of it had a
16k window. The tool schema (2,863 characters for the COO) goes on the wire
*with* the messages and was not counted at all.

**THE RULE. THE KERNEL KNOWS WHICH PROVIDER IT IS TALKING TO, AND A
PROVIDER'S WINDOW IS A FACT ABOUT THAT PROVIDER.** So the window is read
from the environment -- `<PROVIDER>_CONTEXT_TOKENS` -- and the prompt is
trimmed to fit it **before** the request goes on the wire
(`agentkernel/agentkernel/context_budget.py`).

The name is per-PROVIDER on purpose: a budget for `custom` **cannot** touch
MiniMax, because a MiniMax call never asks for the custom provider's
budget. That is what makes it safe to set -- the local server's small window
does not shrink the cloud provider's.

**THE ROLE PROMPT IS NOT CONTEXT.** The compaction drops from the FRONT, and
the system message IS the front. Measured on the pre-fix tree: a context
over the ceiling came back as `['user', 'user']` -- the role prompt gone,
replaced by a "context compacted" note. The model was left with no role at
all. That was survivable on a 512k cloud window, where the ceiling is rarely
reached; it is not survivable on a 16k local one, where it is reached on the
first long turn. The system message now comes out of the compaction and
comes back in front of whatever survives.

**A REQUEST THAT DOES NOT FIT IS NOT A HICCUP -- BUT THE STATUS SAYS WHETHER
IT DOES NOT FIT.** v2.2.341 read llama.cpp's "Context size has been exceeded"
as `permanent` whatever the status was. **That was wrong, and v2.2.342 corrects
it.** The same server sends that exact body with HTTP 500 when its one context
slot is *busy*, and the very same prompt then comes back 200 -- a phrase is
evidence of what the server said, never a verdict that may overrule the status
it actually sent. A 4xx overflow stays `permanent` (the request is wrong);
a 5xx is `transient` (the server is busy, and it will answer in a moment).
See [v2.2.342](#v22342--2026-11-24).

**THE ESTIMATE IS DELIBERATELY PESSIMISTIC.** A token is not a fixed number
of characters. Measured on the owner's server: **2.44** chars/token for a
short prompt, **4.38** for a long one, and the kernel's prompts are a mix of
prose and JSON -- the expensive end. So the budget assumes the FEWEST
characters per token (2.0): the estimate then over-counts tokens, the prompt
is trimmed further than strictly necessary, and the request fits even when
the ratio is at its worst.

**Measured.**

`agentkernel/tests/test_v2341_the_prompt_must_fit_the_provider.py` -- **3 of
the 6 fail on the pre-fix tree** (`c76f2d0`), every one of them an
`AssertionError` and not an import:

| test | pre-fix | fixed |
|---|---|---|
| the role prompt survives the compaction | FAIL: `'system' not found in ['user', 'user']` | pass |
| the prompt fits the window the provider said | FAIL: `60319 not less than or equal to 27852.0` | pass |
| a context overflow is permanent, not transient | FAIL: `'transient' != 'permanent'` | pass (see v2.2.342 -- the classification claim was corrected) |
| a budget for one provider cannot shrink another | pass | pass |
| a provider that did not say keeps the kernel's ceiling | pass | pass |
| a plain 500 is still transient | pass | pass |

## v2.2.338 -- 2026-11-23

**THE GATE MUST SEE WHAT THE PLANNER SEES.**

- The story, the rule and the measurement: [10.245].

v2.2.337 gave the kernel ONE reader of "what does this job owe", and the
reader's answer on the customer's LumiGreet job (`44c4247c`) was **nothing**:
all THIRTY declared files whole on disk, no outstanding rejection anywhere.

And the ship gate **blocked the job anyway**, every fifteen seconds:

```
auto-deliver: task 44c4247c has FAILED subtask; skipping
```

**Why the two readers disagreed.** They read **DIFFERENT DATA**. The gate
builds each piece as a dict with five fields -- `id`, `state`,
`deliverable_path`, `spec`, `title` -- and the reader of "is this piece's
rejection still owed" needs **four more**:

| field | what it answers | what the gate saw without it |
|---|---|---|
| `notes` | has the file spent its chances? (the refusal cap, v2.2.327) | an **exhausted** piece reads as a live debt |
| `last_verdict` | did the REVIEWER fail it? | the reader took the branch *"it was not the reviewer who failed it"* and said the work was still owed |
| `last_notes` | what did the reviewer say? | no rejection to judge |
| `qc_file_hash` | which BYTES did they judge? (v2.2.235) | every rejection looked standing |

Measured on that job, piece `5db1921d` (README.md):

```
THE GATE'S DICT  -> still owed: True   (the job is blocked)
THE REAL OBJECT  -> still owed: False  (the file spent its cap)
```

**The rule.** A piece's **record** carries every fact the readers of a piece
read, and there is **ONE** builder -- `paths.piece_record` -- so the shape of
the record is written down in one place and cannot drift away from the readers
again. The watchdog's hand-built dict is gone, and a test reads the watchdog's
own source to make sure it stays gone.

**Also.**

- `paths.PIECE_RECORD_FIELDS` names the facts, so the shape is a list and not
  a habit.
- `created_at` is carried too: the reader of "was this failed piece replaced by
  a LATER piece" (v2.2.174) could not see it either, so it never found a
  replacement.
- The **refusal rule does not move**: v2.2.338 does not invalidate the debt
  the v2.2.335 rule produced, so the cap is not re-armed and the twelve
  exhausted files are not worked on again.

**Measured.**
`agentkernel/tests/test_v2338_the_gate_must_see_what_the_planner_sees.py`
-- **all 9 fail on the pre-fix tree** (`9d9a88d`), every one of them an
`AssertionError` and not an import.

## v2.2.337 -- 2026-11-23

**A FILE THAT OWES NO WORK IS NOT PLANNED AGAIN.**

- The story, the rule and the measurement: [10.244].

v2.2.333 fixed the ship gate, v2.2.334 fixed the brief and the note, v2.2.335
fixed the hand-over gate and v2.2.336 stopped a blind pass from certifying a
file. With all four in place, the customer's LumiGreet job (`44c4247c`) had
**everything it needed and still could not finish.**

Measured on the deployed v2.2.335 build, 2026-11-23:

```
declared files:                    30
whole on disk:                     30
outstanding rejections:             0
blocking failed pieces:             0
pieces in the job:              1,391  (1,364 superseded, 13 passed, 14 running)
```

**ONE PLAN SUPERSEDED EIGHTEEN PIECES IN A SINGLE SECOND** (`05:42:54`), and
every one of them was a piece for a file that was **already whole**. The new
pieces were told to redo files nobody had complained about; the workers had
nothing to change; the hand-over was refused (*"the worker wrote nothing this
turn"*); the piece failed; and the next round planned it again.

**Why the loop held.** The reader that decides **what the job OWES** said a
file was owed when **no piece owned it**. A file whose every piece was
SUPERSEDED is owned by nobody -- so it was owed, so the plan's completeness
gate told the COO *"the brief still owes N files -- call submit_plan again
with a piece for each of them"*, so the COO planned them, so the new pieces
superseded the failed ones, so the files were owned by nobody again, and the
round repeated.

**The rule.** A file OWES work when **either**

1. its bytes on disk are **not a whole file** -- it is missing, or it was cut
   off, so the work is to write it whole; **or**
2. the reviewer has an **OUTSTANDING rejection** of it -- their own last
   verdict on that file is a fail, the notes name a defect for **that** file,
   and the bytes on disk are **still** the ones they judged.

Anything else is **DONE**: the file is a deliverable, nobody asked for it to
change, and a plan that writes it is work nobody asked for.

**The rule moves in TWO directions, and both matter.**

- **NARROWER** -- a whole file that **no piece owns** is DELIVERED. It used to
  be owed for ever, and that is what produced the 1,391 pieces.
- **WIDER** -- a file that is **NOT on disk** is owed, **whoever owns it**. The
  first draft of this rule said "missing AND unowned", and that let a missing
  **declared** file through: the piece that owned it had failed, the piece was
  over, and nothing planned the file again. The packer does not look for holes
  -- it checks that the archive matches the manifest -- so the job would have
  shipped a set with a file missing and said nothing about it.

The doubt is still resolved in the **safe** direction: a file the kernel cannot
judge is KEPT as owed. An extra plan item costs one worker turn; a hole in the
deliverable costs the customer the whole job.

**Also.**

- **ONE reader** -- `paths.file_owes_work` -- and four consumers ask it:
  `paths.owed_declared_files` (what the job owes, what the plan's
  completeness gate and the batch check read),
  `paths.failed_piece_replacements` (what the planner may plan again, and what
  the COO is told to plan), and
  `tools._plan_items_for_files_that_are_not_owed` (the **enforcement point**,
  in the kernel, where the work is created). A plan item for a file that owes
  nothing is dropped, and the piece it named is **not** superseded either.
- **ONE list** for "a piece that is not over still owns its file" --
  `paths.PIECE_IS_NOT_OVER` = READY, RUNNING, IN_QC, BLOCKED. The kernel's own
  rescue planner read only `"running"` while the model's plan path read all
  four, so the kernel planned a replacement for a file that was already **with
  the reviewer** or **waiting for a worker**.
- The doubt is resolved in the **safe** direction: a file the kernel cannot
  judge is KEPT -- no company, unreadable pieces, a file the reviewer never
  ruled on, a hash that cannot be compared. The work is never dropped on a
  guess.
- The **refusal rule does not move**: v2.2.337 does not invalidate the debt
  the v2.2.335 rule produced, so the cap is not re-armed and the twelve
  exhausted files are not worked on again.
- The counter `plan_dropped_for_a_file_that_is_not_owed` is **registered**.

**Measured.**
`agentkernel/tests/test_v2337_a_file_that_owes_no_work_is_not_planned_again.py`
-- **17 of the 21 fail on the pre-fix tree** (`4001f05`), every one of them an
`AssertionError` and not an import.

**Eight old-case fixtures were re-based, and this is what they said.** The rule
changed what OWED means, so eight fixtures that asserted the OLD meaning no
longer described the kernel. They were not deleted: each was re-based onto the
case the new rule still protects, and the narrowing is written down here and in
[10.244].

- `test_v2322` -- "a whole file with no owner is still owed" became "a file
  that was **never written** is still owed", and the old case is now pinned as
  the narrowing it became: "a whole file with no owner is **delivered**".
- `test_v2312` and `test_v2324` -- the piece failed without writing anything,
  so the file is removed and the file is owed; the brief still may not claim a
  rejection no reviewer ever made, and it still has to say the file is OWED.
- `test_dead_branch_revision` -- the worker died before writing anything, so
  the file is not on disk and the stall path still resumes the job in place.
- `test_v2162` -- the failed piece now writes a file of its own, because the
  harness's own piece is **IN_QC** for the other file: a file that is with the
  reviewer is IN FLIGHT, and a plan that writes it would give one file two
  owners.
- `test_v2318` -- the piece that **PASSED** has its file on disk (the reviewer
  read it), so the file is not owed and the batch check still refuses a plan
  that would give one file two owners.

## v2.2.336 -- 2026-11-23

**A PASS THAT SAYS THE REVIEW DID NOT HAPPEN IS NOT A PASS.**

- The story, the rule and the measurement: [10.243].

v2.2.335 cut the treadmill: a revision with nothing to answer is not owed a
rework, so nothing refuses its hand-over. With that fixed, the customer's
LumiGreet job (`44c4247c`) got far enough for the NEXT defect to show -- a
defect that had been there all along, hidden behind the churn.

**TWO of the THIRTY declared files were PASSED on a verdict that says, in the
reviewer's own words, that no review happened.**

```
backend/src/domain.ts   "No deliverable received to review yet - worker piece
                         (backend/src/domain.ts) is still being written;
                         nothing to evaluate."

package.json            "NOT A FINAL VERDICT - informational only, ignore
                         until the file is confirmed on disk."
```

Both pieces carried `last_verdict: pass` **and** a `qc_file_hash` -- so the
kernel recorded the verdict and the hash of content it had never looked at.
And `backend/src/domain.ts` had been through **FIFTY-SIX pieces**: fifty-five
superseded, and the fifty-sixth passed on a note that says nothing was
evaluated. The job called the file done.

**The rule.** v2.2.280 asked a pass to carry a REASON. v2.2.312 asked a fail
to name a DEFECT. Neither asked the other question: **did a review happen at
all?**

- A **PASS** whose notes name the reviewer's own trouble is **REFUSED** -- the
  piece is not passed, and the reviewer is asked again on the same deliverable
  with the brief and the file attached, because the reason it had nothing to
  say was that it could not SEE the file.
- After three asks the piece fails with the **truth**: nobody was able to
  certify the file.
- The **markers are the ones the fail path already uses** -- one list per
  concept, one reader per contract. A sentence that names the reviewer's own
  trouble names nothing about the deliverable, whichever verdict it is
  attached to.
- Three wordings the reviewer used on this job join the list: *"not a final
  verdict"*, *"nothing to evaluate"* and *"no deliverable received"*.

**Also.**

- Two markers are **not** read on a pass, because a pass note can carry them
  in a harmless way: *"no brief"* ("no brief change was required") and *"did
  not arrive"*. A false refusal costs a re-review; a false acceptance ships
  unreviewed work -- so the doubt is resolved in the safe direction.
- There is **ONE place** in the kernel that transitions a piece to `passed`,
  so the rule covers the tool path and the message path alike.
- The refusal is **counted** (`pass_without_a_review_refused`) and the count is
  **saved with the piece**, so the cap cannot reset on the next save.
- The v2.2.280 rule is unchanged: a pass with no reason at all is still a
  rubber stamp, and a real pass still stands.

**Measured.** `agentkernel/tests/test_v2336_a_pass_that_says_no_review_happened_is_not_a_pass.py`
-- **12 of the 17 fail on the pre-fix tree** (`5962ac7`), every one of them an
`AssertionError` and not an import. The 5 that pass on both trees are the
old-case guards: a real pass is recorded, a pass with no reason is still
refused by the v2.2.280 rule, and a fail that names a real defect still
stands.

## v2.2.335 -- 2026-11-23

**A REVISION WITH NOTHING TO ANSWER IS NOT OWED A REWORK.**

- The story, the rule and the measurement: [10.242].

v2.2.334 gave the BRIEF four states and the NOTE it builds says the truth. But
the HAND-OVER GATE was a **THIRD reader**, and it still held the old rule: it
refused the hand-over of ANY revision whose worker wrote nothing this turn, and
of ANY revision whose file was still the rejected bytes -- even when the
reviewer had named no defect at all.

**FIVE pieces were exhausted by that gate, and NOT ONE of them had a note.**

```
pieces exhausted by the gate:  README.md, the maskable icon, the Caddyfile,
                               compose.production.yaml, the Dockerfile
the company's own log:          hand-off on disk REFUSED for 44c4247c: the
                               piece e0560f67 is a revision and the worker
                               wrote nothing this turn, so the file at
                               .../Dockerfile is the old one.
reviewer's notes on those five:  none
```

The worker was asked to change bytes for a defect nobody had named. It could
not do that, so the piece failed, so the file was planned again -- and the job
reached **1,314 pieces** for one deliverable.

**The rule.** A revision is owed a rework only when the reviewer named a defect
**for its own file**. When there is nothing to answer, **nothing may refuse the
hand-over**: the file on disk is the deliverable, and the reviewer is the one
who decides whether it is good.

**Also.**

- **ONE reader** answers it -- `paths.piece_has_work_to_answer` -- and the brief,
  the auto hand-over gate and the message hand-over gate all ask it, so the
  three cannot disagree about what the worker is being asked to fix.
- **The reader walks the CHAIN**, because a rejection lives on the piece the
  reviewer RULED ON and a revision only NAMES that piece
  (`spec.revision_of`). It reads the notes the way the replacement plan reads
  them (`paths._notes_about_the_file_on_disk`), so a real rejection is never
  read as "nothing to answer" -- that would hand the rejected bytes to the
  reviewer, which is the defect v2.2.129 closed.
- **MEASURED ON THE LIVE JOB, BOTH READINGS AGREE.** The eleven live pieces of
  the customer's job were read both ways -- the piece's own notes and the
  chain -- and the two readings gave the SAME answer for every one of them.
  So the chain adds the ancestor without changing what the live job is told:
  six of the eleven have nothing to answer (README.md, server.ts, domain.ts,
  worker.ts, scheduler.ts, push.ts) and five have a real rejection to answer
  (the maskable icon, main.tsx, manifest.webmanifest, routes.ts, db.ts).
- `tools.rejected_bytes_on_disk` is asked by FOUR gates (the auto hand-over,
  the message hand-over, the QC's refusal to pass the rejected bytes, and the
  keep-the-best rule). They all want the same answer -- "are these bytes a
  reason to refuse?" -- so the answer carries the reason with it: a revision
  with nothing to answer does not hold any of them.
- The v2.2.256 / v2.2.198 rule survives: a revision that HAS something to
  answer is still told to write the file, and its hand-over is still refused
  when the bytes on disk are the ones that were rejected.
- The v2.2.246, v2.2.250, v2.2.279 and v2.2.334 fixtures are **re-based** on
  a piece that carries a REAL rejection of its own file -- a verdict and notes
  that name it -- because the shape they carried (a hash and no notes) is the
  shape of a rejection that named NO defect, and v2.2.335 says such a piece is
  not owed a rework. The rule they guard is still tested; only the case that
  changed moved.
- The refusal rule moves to v2.2.335, so the exhaustion marks the v2.2.334 rule
  left behind are HISTORY and the five files are worked on again. The cap is
  NOT lost: it re-arms under the current rule.

**Measured.** `agentkernel/tests/test_v2335_a_revision_with_nothing_to_answer_is_not_owed.py`
-- **12 of the 20 fail on the pre-fix tree** (`76507e8`), every one of them an
`AssertionError` and not an import. The 8 that pass on both trees are the
old-case guards: a revision with a rejection to answer is still owed a rework,
its hand-over is still refused, a rejection that lives on the piece the
reviewer ruled on is still work, the first draft is unaffected, the rejected
bytes still hold a gate that has a reason, and the current rule's exhaustion
mark is still debt.

## v2.2.334 -- 2026-11-23

**THE BYTES MUST CHANGE ONLY WHEN SOMETHING IS WRONG WITH THEM.**

- The story, the rule and the measurement: [10.241].

v2.2.333 fixed the GATE -- a failed piece holds the job only when it was really
rejected, for its own file, with the file on disk still the one that was
rejected. The WORKER was still told the wrong thing, and on the customer's
LumiGreet job (`44c4247c`) it cost the last file of the deliverable.

**`tests/e2e/flows.spec.ts` was claimed by FIFTY-ONE pieces and none of them
wrote it.**

```
pieces that claimed the file:  51   (50 superseded, 1 failed)
the file on disk:              35,672 bytes, 968 lines
the file ends with:            8 unclosed brackets -- it stops in the middle
                               of an expression:
                                 const pwned = await page.evaluate(
                                   () => (window as unknown as Record<string,
write_file calls on the path:  0
```

The worker never wrote it because the kernel told it two things that cannot
both be true. The brief said *"there is no reviewer's verdict on it that names
a defect, so there is nothing to answer"* -- and the file on disk was a fragment
that was cut off in the middle of an expression. The other owed brief said
*"The file may not exist yet: that is why you are writing it, so do not read it
first"* -- and the file DID exist, and it was not whole, and the brief never
said so. The note said *"the file on disk is the OLD version of the file your
piece owes ... the bytes must CHANGE"* -- true, and saying nothing about the
cut.

So the worker was told to produce a NEW version of a file it had been told did
not exist, spent its turn on reads and scripts the kernel refused (*"a read
cannot produce your file"*, *"a script cannot produce your file"*), and the
turn ended with the file unmoved. The hand-over was refused three times, the
refusal cap was spent, and the file was marked EXHAUSTED: *"Do NOT plan it
again: the refusal cap is spent, and the job will be reported with this file
named if it cannot be produced."*

**The rule.** The state of the file on disk decides what the worker is told,
and it has FOUR states:

1. the file is **not on disk** -- write it;
2. the file is on disk and **INCOMPLETE** -- it was cut off, so it is not a
   deliverable: write it WHOLE, and the brief and the note say so in as many
   words, and say how to finish it (the first `write_file` overwrites what is
   there; every part after it carries `append=true`);
3. the file is on disk, whole, and the reviewer's verdict **names a defect
   for THIS file** -- the bytes must change (v2.2.256, narrowed to a piece
   that has something to answer);
4. the file is on disk, whole, and **nothing was named for it** -- the
   hand-over owns it. The worker is NOT told "the bytes must CHANGE", and
   its reads are NOT refused for "exploring instead of writing", because it
   owes nothing.

**Also.**

- One reader of the file's state -- `paths.file_state_on_disk` /
  `paths.owed_file_state_sentence` -- and the reader of "is this file whole"
  is `complete.file_incomplete_reason`, the SAME reader the delivery gate, the
  write gate and the owed-file reader ask. A file cannot be whole for one of
  them and cut off for another.
- A fragment is **still owed**: `_piece_owes_work` asked "is there a file on
  disk?" and a truncated file IS a file on disk, so the kernel accepted the
  fragment and told the worker it owed nothing. It asks "is there a WHOLE
  file?" now.
- **FOURTEEN live pieces were rewriting files that were already whole, and
  not one of them changed a byte.** They were told "the bytes must CHANGE"
  and they had nothing to change -- and every read and every script they
  tried was refused with "a read cannot produce your file" / "a script cannot
  produce your file", for a file that was already there and already whole.
  The reader of "is there something to answer" is `notes_are_about_this_file`
  -- the SAME reader the brief uses -- so the brief and the note cannot
  disagree about what the worker is being asked to fix.
- The v2.2.256, v2.2.318 and v2.2.330 fixtures are **re-based** on a piece
  that carries a REAL rejection of its own file, so the rule they guard (a
  revision that HAS something to answer is still told to write) is still
  tested, and only the case that changed moved.
- The refusal rule moves to v2.2.334, so the exhaustion marks the v2.2.333
  rule left behind are HISTORY and the file is worked on again. The cap is
  NOT lost: it re-arms under the current rule.

**Measured.** `agentkernel/tests/test_v2334_the_bytes_must_change_only_when_something_is_wrong.py`
-- **13 of the 21 fail on the pre-fix tree** (`b0ad9d0`), every one of them an
`AssertionError` and not an import. The 8 that pass on both trees are the
old-case guards: a rejected whole file is still nagged, a whole file on a
plain piece is not nagged, a script still cannot produce the file, a whole file
is not owed, the current rule's exhaustion mark is still debt, a mark the
kernel cannot attribute to a rule is not history.

## v2.2.333 -- 2026-11-22

**A PIECE IS OWED A REWORK ONLY WHEN IT WAS REALLY REJECTED.**

- The story, the rule and the measurement: [10.240].

v2.2.332 fixed the BRIEF -- the notes a worker is handed now name that
piece's own file. But the piece was still **FAILED** by the same notes,
and the ship gate still held the job for it. The customer's LumiGreet job
(`44c4247c`) could not ship because of it.

**Seven failed pieces held the job, and SIX of the seven had never been
rejected for anything.**

```
99396aae  README.md                            no verdict, no notes
f1f372e3  tests/e2e/flows.spec.ts              the verdict was about vite.config.ts
4757e0df  frontend/src/main.tsx                the verdict was about package-lock.json
78756d62  frontend/public/icons/icon-192.png   the notes say the file was REWRITTEN
3e3d2f6a  .github/workflows/deploy.yml         the notes say the file was REWRITTEN
30cdcdbd  backend/src/worker.ts                the notes are "null"
cfc72419  backend/src/scheduler.ts             there are no notes at all
```

Every one of those files was WHOLE on disk, and the PLANNER -- the reader
that decides what the job owes -- agreed: the only file the job still
owed was `tests/e2e/flows.spec.ts`. So the job had **one file of real
work** to do and **seven pieces it would never finish**, and the two
readers disagreed about what was owed. The gate waited for seven pieces
the planner was never going to plan.

**The rule.** A failed piece holds the job only when ALL of these hold:

1. the notes **name a defect** (`actionable_notes` is not empty);
2. the notes are **about that piece's own file** (`notes_are_about_this_file`
   -- the same reader the brief uses, so the two cannot disagree);
3. the file on disk has **not been rewritten** since the notes were written
   (the kernel's own stale-notes warning says so when it has); and
4. the file on disk is **still the version that was rejected** (the
   v2.2.235 hash test).

A real rejection of a real file still holds the job until the file is
rewritten. What stops holding the job is a rejection that was never
made, a rejection of a DIFFERENT file, and a rejection of a version that
is gone.

**Also.**

- `"null"` joins the notes that name no defect. The kernel's own reader
  knew `"none"` and `"nil"`; the live job produced `"null"`.
- The v2.2.327 guard was re-based on a piece that **was** really rejected.
  Its fixture was a piece with no verdict and no notes -- the exact shape
  that must no longer hold a job for ever -- so the two tests it carries
  (a piece that spent the cap, and one that did not) now differ by the
  cap alone, which is what they were written to test.
- The refusal rule moves to v2.2.333, so the debt the v2.2.332 rule
  produced is history. The cap is NOT lost: it re-arms under the current
  rule.

**Measured.** `agentkernel/tests/test_v2333_a_piece_is_owed_only_when_it_was_really_rejected.py`
-- **11 of the 17 fail on the pre-fix tree** (`6be9e36`), every one of them
an `AssertionError` and not an import. The 6 that pass on both trees are
the old-case guards: a real rejection of this file still holds the job,
a piece with no recorded hash is still owed, a piece the reviewer did not
fail is still owed, a missing file is still owed, and a rewritten file
releases the job.

## v2.2.332 -- 2026-11-22

**THE NEWEST JOB IS ALWAYS ON TOP, AND THE NOTES MUST BE ABOUT THIS PIECE'S OWN FILE.**

- The story, the rule and the measurement: [10.239].

Two rules, and both of them came from the customer.

**1. The job list is sorted by DATE AND TIME, DESCENDING.**

The customer looked at the deployed list and said:

> "when it comes to the threads sorting the most recent jobs should
> always show on top so the 1h and 2h in order of date and time"
>
> "its easier to sort them by date and time descending that would work
> also"

The "1h and 2h" jobs were **not** at the top: five jobs created THIRTY
DAYS EARLIER were, because they are **pinned**. v2.2.177 had made the pin
outrank recency, because the customer asked for that then; they have now
asked for the opposite, and the later instruction is the one the product
follows.

- `created_at` is the PRIMARY key again, in the API and in the dashboard.
  The pin is a **tie-break** between two jobs created in the same second
  -- it still means something, but it cannot put a month-old job above an
  hour-old one. The pin's tooltip said "Pin to the top of the list"; that
  is no longer what it does, so the tooltip now says what it does.
- **The age the list shows is the age the list is sorted by.** The row
  printed `timeAgo(updated_at)` while the order was built on
  `created_at`, so the numbers down the list ran the WRONG WAY -- the
  pinned block read 31d, 31d, 31d, 31d, 27d while it was ordered by
  creation. The row prints the creation age, and the tooltip carries the
  exact date and time, because "1h ago" and "2h ago" do not say WHICH
  hour.

**2. A redo brief carries the reviewer's notes only when they name that piece's own file.**

The customer's LumiGreet job (`44c4247c`) is stuck in a Programmer
treadmill: **twenty-three consecutive pieces**, every one of them
re-working `tests/e2e/flows.spec.ts`, the one file the customer is
waiting for. The file did not move -- 35,672 bytes, 8 unclosed brackets,
twenty-three times.

The piece was handed a verdict about **`frontend/vite.config.ts`** and the
PWA icons -- files the worker owns nothing of and cannot write. It went
to read the file the note named, the kernel refused the read ("a read
cannot produce your file"), it found nothing it could write, and the
hand-over was refused for an UNCHANGED hash. A piece owns ONE file, so a
verdict that names other files is not that piece's verdict.

So the notes go in only when they name this file. Otherwise the brief
takes the branch that says what is TRUE: there are no reviewer's notes
for this file, and the work is to redo it from the deliverable's own
requirements.

**3. The refusal rule moves to v2.2.332**, so the debt the v2.2.331 rule
produced is history. The cap is NOT lost: it re-arms under the current
rule, so a hand-over that is genuinely refused still ends the file's
rework in a state.

**Measured.** On the pre-fix tree (`6b73971`): **12 of the 15 kernel
tests fail**, **8 of the 31 control-plane tests fail** and **9 of the 23
dashboard tests fail** -- every one of them an `AssertionError` and not an
import, a `TypeError` or an `AttributeError`. The ones that pass on both
trees are the old-case guards: a verdict about the right file still
reaches the worker, the pin still breaks a tie, and the oldest order
still puts the oldest job first.

## v2.2.330 -- 2026-11-22

**THE KERNEL MUST NOT CONTRADICT ITS OWN INSTRUCTION.**

- The story, the rule and the measurement: [10.237].

v2.2.329 put the customer's LumiGreet job (`44c4247c`) back on its feet:
the exhausted list was empty, the one broken file was owed again, and
the package verified (`ok=True`). Then the job re-planned, and the
re-plan produced **twenty-one pieces -- every one of them a Programmer,
every one of them re-working a file that was already whole**. All
twenty-one were stuck on the same thing.

- **The kernel tells the worker to READ THE FILE, and then refuses the
  read.** The note says "Read the file FIRST", and the refusal says
  "a read cannot produce it". The worker read the file it was told to
  read, was refused, tried a script, was refused, and the turn ended
  with the file unchanged -- so the hand-over was refused for an
  unchanged content hash, the cap was spent, and the piece failed.
  Twenty-one times.
- **A BINARY FILE IS NOT SCANNED FOR TEMPLATE SLOTS.** The customer's own
  PWA icons -- REAL 512x512 PNGs -- were failed for ever: "contains
  unfilled template slot(s): [WR]". Those are the PNG's bytes, not a
  template.
- **A VERDICT THAT SAYS THE REQUEST CARRIED NO FILE IS NOT A VERDICT.**
  Three new wordings: "there is no file to certify", "NO FILE IN THE
  REQUEST ... it did not arrive", and a reviewer complaining that *it*
  has no `write_file` when it was asked to JUDGE.

**The fix, in four rules.**

1. **A worker may read the file its own piece owes.** The look budget
   still holds for every OTHER file, and the own-file read has its own
   small cap. A BINARY deliverable's own file is still refused -- a
   PNG's bytes teach the worker nothing, and the refusal is what names
   the script that can produce it.
2. **A binary file is not scanned for template slots.** The list of
   binary suffixes MOVES to `drafts` and `agent` imports it -- one list
   for "which files are binary".
3. **A verdict that says the reviewer was shown nothing is refused**, in
   every wording the reviewer used.
4. **The refusal rule moves to v2.2.330, so the debt the v2.2.329 rule
   produced is history.** All three files that spent their cap under
   v2.2.329 spent it on a refusal the kernel caused -- the read refusal,
   the template-slot check, and a review request with no file in it --
   and all three causes are fixed here. The cap is NOT lost: it re-arms
   under the current rule.

**Measured.**
`agentkernel/tests/test_v2330_the_kernel_must_not_contradict_its_own_instruction.py`
-- **9 of the 14 fail on the pre-fix tree** (`8ce9184`), every one of them
an `AssertionError` and not an import. The 5 that pass on both trees are
the old-case guards -- the look budget still holds for the PROJECT, a
TEXT file is still scanned for template slots, a BINARY deliverable's
own file is still refused (and the refusal still names `run_python`),
a real finding still names a defect, and the cap still ends the file's
rework under the CURRENT rule.

## v2.2.326 -- 2026-11-22

**THE PACKER AND THE VERIFIER MUST READ THE SAME TREE.**

- The story, the rule and the measurement: [10.233].

The customer's LumiGreet job (`44c4247c`) had **twenty-nine of its thirty
declared files whole and owned**. The thirtieth (`tests/e2e/flows.spec.ts`)
was still truncated and the two PWA icons were not real files -- but the
PACKAGE would not verify, and a package that does not verify is a package
that cannot ship. The report said:

```
jobs/<job>/frontend/public/icons/icon-512.png is in the deliverable
    folder but not in the package
frontend/public/icons/icon-512.png is in the package but not in the
    deliverable folder
```

Two problems about ONE file -- and the file was in the package.

**Why.** Two readers of the job's own tree, and they disagreed. The
PACKER re-roots a path that names the job folder twice (v2.2.321): the
worker wrote the icon at
`<job folder>/jobs/<job>/frontend/public/icons/icon-512.png`, and the
package ships it as `frontend/public/icons/icon-512.png` -- the path the
job owes. The VERIFIER compared the archive against the RAW folder
listing, which holds the doubled path and not the rerooted one. The
verifier was not wrong about the archive; it was reading a different tree
than the one the archive was built from.

**The fix.** ONE reader for the name a path ships under, and the verifier
reads the folder through the packer's OWN reader.

- `package._the_shipped_name(rel, prefix, plain)` answers "what name does
  this path ship under?" -- and `None` when the path does not ship at all
  (another job's tree) or when the declared path already holds the file
  (the customer gets ONE file).
- `package.verify_package` takes the job's id and reads the folder through
  `package._safe_members` -- the function that builds the archive -- with
  the same exclusions (`package._the_excluded_artifacts`: the archive, its
  manifest sidecar, and every file that HAS a manifest sidecar).
- Both call sites in `tools.py` pass the job's id.

**Measured.**
`agentkernel/tests/test_v2326_the_package_and_its_verifier_read_the_same_tree.py`
-- **6 of the 13 fail on the pre-fix tree** (`72d063d`), every one of them
an `AssertionError`: the reader is looked up at RUN TIME and reported as
missing, and the verifier's new keyword is wrapped so the `TypeError` the
old tree raises is turned into a statement of what the verifier must be
able to do. The 7 that pass on both trees are the old-case guards -- a
good package verifies, a missing file is still caught, a stale package is
still caught, an archive never contains itself, and a package with no job
id is unchanged.

## v2.2.325 -- 2026-11-22

**THE CAP ENDS THE FILE'S REWORK, AND THE WORKER IS TOLD HOW.**

- The story, the rule and the measurement: [10.232].

The customer's LumiGreet job (`44c4247c`) had **859 pieces, 823 of them
superseded**, after eighteen hours, and it was not going to finish. Its
company log holds **203** lines of this:

```
hand-off on disk REFUSED and CAPPED for 44c4247c: the worker did not
redo the work the QC asked for after 3 refusals (the file on disk is
still the version the QC rejected) -- failing the piece so the COO can
re-plan it
```

Measured with `job_file_refusal_count`, **every file of the job sat at the
cap** -- README.md 3, compose.yaml 3, `backend/src/routes.ts` 3,
`frontend/src/App.tsx` 3, `tests/e2e/flows.spec.ts` 3, the icons 6.

**The cap did not end the loop.** It is read across the whole job for the
same file, and the piece the COO re-plans is **born at the cap** -- so it
dies on its FIRST refusal, the COO is asked to re-plan the same file, and
the round repeats. `tests/e2e/flows.spec.ts` was re-planned **thirty-three
times** in eighteen hours.

**And the refusals were the kernel's own.** The sentence that tells a
worker how to write its file said "**in ONE call**" -- and a 35 KB spec
does not fit in one message. The worker wrote it, the provider cut the
answer off, and the piece died. Three refusals of an impossible
instruction are not three refusals of the worker.

**The fix, in three rules.**

1. **Every message that tells a worker to write a file says how to write a
   file that does not fit in one message.** v2.2.324 missed three places:
   the sentence the worker reads when it is refused a read (which said "in
   ONE call", contradicting the parts sentence), the refusal of a **script**
   (which ended with "write the file" and never said WHICH tool), and the
   **OWED-file brief** -- the one these two files were given, over and
   over. `paths.write_it_in_parts` is the ONE builder and every one of
   them uses it.
2. **A refusal is counted under the rule that produced it.** Every refusal
   carries the rule it was made under, and the count only counts refusals
   made under the CURRENT rule.
3. **The cap ends the FILE's rework, not only the piece.** A piece whose
   file spent its cap is marked **EXHAUSTED**; the replacement planner does
   not plan that file again; the plan may not revive it; and the job's
   failure reason names it. The cap ends in a STATE.

**Measured.**
`agentkernel/tests/test_v2325_the_cap_ends_the_file_and_the_worker_is_told_how.py`
-- 12 of the 14 fail on the pre-fix tree (`7b7a0b4`), every one of them an
`AssertionError`. The 2 that pass on both trees are the old-case guards.

## v2.2.324 -- 2026-11-22

**A FILE LONGER THAN ONE MESSAGE IS WRITTEN IN PARTS.**

- The story, the rule and the measurement: [10.231].

The customer's LumiGreet job (`44c4247c`) named thirty files, and the
three biggest of them -- `backend/src/routes.ts` (96,478 bytes),
`backend/src/worker.ts` (47,021 bytes) and `tests/e2e/flows.spec.ts`
(35,672 bytes) -- all failed with the same words: "the worker wrote
nothing this turn".

The kernel is why. A revision piece whose file has not moved is told to
WRITE it, and every other tool is refused first:

```
piece file not written: refusing read_file for Copywriter (piece
8b601ae2) -- the file is jobs/.../frontend/src/App.tsx and a read cannot
produce it
```

So the only way to satisfy the kernel is `write_file` with the whole file
-- and the note said exactly that, in one call. A 96 KB file does not fit
in one message: the worker wrote it, the provider cut the answer off, the
kernel refused the cut-off write, the worker tried again, and the piece
died.

**The mechanism was already there.** `write_file` takes an `append` flag
and its own description says "to write a file that is longer than one
message can carry, write the first part with this tool and every part
after it with `append=true`". The note the kernel sends when the provider
CUTS THE ANSWER OFF says it too. The note that asks the worker to REDO
the reviewer's rejected work -- the one the worker reads when it is about
to write the file -- did not, and neither did the piece's brief.

**The fix.** `paths.write_it_in_parts` is the ONE builder of the sentence,
and every message that tells a worker to write a file says it: both
variants of the redo note and both variants of the piece's brief.

**Measured.**
`agentkernel/tests/test_v2324_a_long_file_is_written_in_parts.py` -- 5 of
the 6 fail on the pre-fix tree (`e440612`), every one of them an
`AssertionError`. The 1 that passes on both trees is the old-case guard.

## v2.2.323 -- 2026-11-22

**A PLAN MAY NOT TAKE WORK IN FLIGHT.**

- The story, the rule and the measurement: [10.230].

The customer's LumiGreet job (`44c4247c`) had 734 pieces -- **696 of them
superseded**, 26 failed -- after nine hours, and its owed list had grown
from TWO files to SEVEN. The company's own log shows the round:

```
submit_plan: superseded subtask af4dc971 (replaced by a revision)
...
turn complete: Programmer's subtask af4dc971 is superseded; ending turn.

hand-off on disk REFUSED for 44c4247c: the piece e858c669 is a revision and
the worker wrote nothing this turn ... Telling the worker to redo the work.
```

The file was never written, the piece failed, the file was owed again, and
the next plan took the next piece's work away too.

**Why.** v2.2.202 said the rule -- "a file a RUNNING piece owns is IN
FLIGHT" -- and v2.2.313 applied it to the model's plan, but the filter
counted only `running` and `in_qc`. A piece that is READY is not over
either. And the v2.2.263 path already refused to supersede a piece that
was still working: **the two paths disagreed about one contract, and the
disagreeing one is the one that threw the work away.**

**The fix.** Three rules, and the same rule in the two places that used to
disagree:

- a piece that is not over (`ready`, `running`, `in_qc`, `blocked`) owns
  its file: the plan may not replace it and the supersede path may not take
  it;
- **a file with no extension is still a file** -- the "no worker can write"
  rule tested for a dot in the path, and it dropped `Dockerfile` and
  `infra/Caddyfile` (two of the thirty files the customer named) out of
  every replacement plan;
- **the nested job tree is not part of the job** -- `job_relative_name` now
  reads `jobs/<job>/jobs/<job>/x` as NOTHING, and the rule lives in
  `paths`, the one module that answers questions about paths, with
  `manifestcheck` asking it.

**Measured.**
`agentkernel/tests/test_v2323_a_plan_may_not_take_work_in_flight.py` --
**9 of the 14 fail on the pre-fix tree** (`7a989a2`), every one of them an
`AssertionError` (a missing rule is looked up at RUN TIME, so it is never
an import error). The 5 that pass on both trees are the old-case guards.

## v2.2.322 -- 2026-11-22

**A FILE THAT STOPS IN THE MIDDLE OF A LINE IS NOT A DELIVERABLE.**

- The story, the rule and the measurement: [10.228], [10.229].

The customer's LumiGreet job (`44c4247c`), on the deployed v2.2.321 build.
The provider cut two of the thirty files the customer named off in the
middle of an expression -- `frontend/src/App.tsx` ended at `value={token`
-- and the QC PASSED those exact bytes:

```
ON DISK  sha256=4a22ac3aaa8a60dc417ec174f6b5a3551c8c7e228b8fc8a4b1ef3064d4b6fa22
passed  qc_file_hash=4a22ac3aaa8a60dc417ec174f6b5a3551c8c7e228b8fc8a4b1ef3064d4b6fa22
```

Nothing in the kernel reads a TypeScript file: `static_check` reads HTML
and CSS, `drafts` reads prose and CSV, `imagecheck` reads pictures. The
reviewer cannot compile it either, so a file that stops mid-expression
reads like a file that ends a little early -- and the customer would have
received a file that does not compile.

**The fix.** `agentkernel/agentkernel/complete.py` is the ONE reader of
"is this a whole file?", and three places ask it: the QC may not PASS a
file that is not whole, a file that is not whole is still OWED (so a
replacement piece is planned for it), and a PASSED piece does not SETTLE a
file that is not whole (so the replacement piece may write it).

The reader is about the LANGUAGE, not about the text. Measured on this
repository's own 532 source files, the first three versions reported 10
files as broken and every report was the scanner's fault: `//` is floor
division in Python and a comment in JavaScript, `#` is a comment in
Python, a `/` after an `=` opens a regex only in JavaScript, and `<`, `>`
and `}` are the JSX characters -- `</p>` and `/>` put a `/` exactly where
a reader looking for a regex literal does not expect one. The last of
those was measured on the customer's own `App.tsx`.

**The second defect.** The closure reader resolved an asset to a file
inside the NESTED job tree, so the job owed `icon-512.png` at a path
that named the job folder TWICE, wrote it there, found it there again,
and looped for ever -- while the declared file was never written at all.
The package is the job's OWN tree: a member under `jobs/` is not part of
it, so the manifest reader may not resolve an asset to one and the
existence check may not be satisfied by one.

**Measured.**
`agentkernel/tests/test_v2322_a_file_that_stops_mid_line_is_not_a_deliverable.py`
and `agentkernel/tests/test_v2322_a_nested_job_tree_is_not_part_of_the_job.py`
-- **26 of 29 fail on the pre-fix tree**, every one of them an
`AssertionError` (the reader module is looked up at RUN TIME, and the one
call the old tree cannot make is converted into an `AssertionError` inside
the test). The 3 that pass are the old-case guards, and they pass on both
trees. The corpus test reads **every source file in this repository** and
asserts that none of them is reported as broken: 532 files, 0 reported.

## v2.2.321 -- 2026-11-22

**A SCRIPT'S PATH IS RELATIVE TO THE JOB FOLDER.**

- The story, the rule and the measurement: [10.227].

The customer's LumiGreet job (`44c4247c`), on the deployed v2.2.320 build.
The job owes three PWA icons, and a PNG is binary, so an icon is written by
a SCRIPT -- and a script runs with the JOB FOLDER as its working directory.

The kernel's own brief said "write the real bytes to that exact path", and
"that exact path" was the canonical one,
`jobs/44c4247c-.../frontend/public/icons/icon-512.png`. The worker put that
string in its script, and the file landed at

```
<job folder>/jobs/44c4247c-.../frontend/public/icons/icon-512.png
```

-- a path that names the job folder TWICE. The customer would have
received a package whose icon sat inside a nested `jobs/` tree while the
DECLARED file was not there at all.

**The fix, in two halves.** The binary guidance now names the
job-relative path and says it is RELATIVE to the job's own folder; and
the packer treats a path that names the job folder twice as the same
file, so it ships at the path the job owes (and a nested `jobs/` tree
never ships).

**Measured.**
`agentkernel/tests/test_v2321_a_scripts_path_is_relative_to_the_job_folder.py`
-- **11 of 14 fail on the pre-fix tree**, every one of them an
`AssertionError`. The 3 that pass are the old-case guards, and they pass
on both trees.

## v2.2.320 -- 2026-11-22

**A FILE THE DELIVERABLE POINTS AT IS A FILE THE JOB OWES.**

- The story, the rule and the measurement: [10.226].

The customer's LumiGreet job (`44c4247c`), on the deployed v2.2.319 build.
The customer's brief names thirty files and one of them is
`playwright.config.ts`. The Programmer wrote it, and line 216 of the file
says:

```ts
return 'npx vite --config frontend/vite.config.ts';
```

So the deliverable POINTS AT `frontend/vite.config.ts` -- the Playwright
web server is told to read it -- and the package does not hold it. The QC
failed the job on exactly that (`frontend/vite.config.ts DOES NOT EXIST on
disk`), and the job could not fix it: the write gate did not allow the
path, no piece was planned for it, and the QC could not pass a job whose
own test config names a file that is not there.

**The rule.** A file the deliverable POINTS AT is a file the job owes --
v2.2.314's rule one pointer further (a manifest's assets were the first
kind of pointer; a tool's `--config` flag is the second). The pointer is
read out of the deliverable's OWN bytes, so it is data and not a model's
opinion.

**Not a pointer:** a value that is not a config file
(`--project=desktop-chrome` names a Playwright project), a path outside
the package, a glob, and a mention in prose -- only the CONFIG files are
read, because a README is documentation and documentation may mention
anything.

**One reader.** `paths.closure_owed_files` carries the manifest assets and
the pointed-at config files, and the write gate, the plan and the batch
check all read it.

**Measured.**
`agentkernel/tests/test_v2320_a_file_the_deliverable_points_at_is_a_file_the_job_owes.py`
-- **13 of 19 fail on the pre-fix tree**, every one of them an
`AssertionError`. The 6 that pass are the old-case guards, and they pass
on both trees.

## v2.2.319 -- 2026-11-22

**A RESPONSE THE PROVIDER CUT OFF NEVER PRODUCES THE DELIVERABLE.**

- The story, the rule and the measurement: [10.225].

The customer's LumiGreet job (`44c4247c`), on the deployed v2.2.318
build. Two of the thirty files the customer named do not compile:
`frontend/src/App.tsx` (932 lines) ends mid-JSX -- the last characters
on disk are `value={token` -- and `tests/e2e/flows.spec.ts` (968 lines)
ends mid-expression -- `... as unknown as Record<string,`. The project's
own typecheck reports 6 errors in the first and 1 in the second.

The cause is in the job's own record: the Programmer's `write_file`
carried **35 648 bytes** and stopped mid-line, because the provider's
stream ended **without a finish reason**. The kernel's truncation guard
only knew the words `length` / `max_tokens` / `max_output_tokens`, so a
cut-off it was never told about looked exactly like a finished answer.
The file went to disk, the package check saw it THERE, and nothing could
see that it stopped in the middle of a line.

**The kernel now sees the cut-off** (`finish_reason = "incomplete"` when
a stream ends with no finish reason), **refuses a cut-off write** (a
READ from a cut-off response still runs -- v2.2.156 -- but the arguments
of a cut-off call are exactly what the cut damaged), and **can write a
long file in parts** (`write_file(..., append=true)`: the same gates, no
draft-scoring, and NO QC hand-off on a part).

**The wording is honest about the cause**, because "you hit the output
limit" is a lie that sends a worker to make the file shorter when it
did not.

**Measured.**
`agentkernel/tests/test_v2319_a_cut_off_response_never_produces_the_deliverable.py`
-- **6 of 11 fail on the pre-fix tree**, every one of them an
`AssertionError`. The 5 that pass are the old-case guards, and they pass
on both trees.

## v2.2.318 -- 2026-11-22

**A FILE THE DELIVERABLE NAMES IS A FILE THE JOB OWES.**

- The story, the rule and the measurement: [10.222], [10.223] and [10.224].

The customer's LumiGreet job (`44c4247c`), on the deployed v2.2.317 build.
All **thirty** of the files the customer named were on disk -- and the job
could not ship, because `frontend/public/manifest.webmanifest` is one of
them and it names three icons:

```
"icons": [
  {"src": "/icons/icon-192.png",         "sizes": "192x192"},
  {"src": "/icons/icon-512.png",         "sizes": "512x512"},
  {"src": "/icons/icon-maskable-512.png","sizes": "512x512"}
]
```

None of the three was in the package. The worker had written
`frontend/vite/generate-icons.mjs` -- a rasteriser it never ran -- and a
370 KB `image-0.png` at the job root, unreferenced by anything. So the PWA
the customer installs has no icon at all.

**And the job could not fix it.** The contract was closed over the
customer's words ONLY, and the contract is what the kernel enforces:

- the WRITE GATE (`tools._declared_set`) allows the paths the contract
  names, so the three icons were outside the set and every attempt to
  write one was REFUSED as "not one of this deliverable's files";
- the OWED reader (`paths.owed_declared_files`) knew only the customer's
  words, so no piece owned the icons and NO PIECE WAS PLANNED for them;
- the PACKAGE CHECK (v2.2.314) failed the package for exactly those
  three, and the failure reached a piece that could not act on it.

The refusal is the proof that the contract was not closed: the kernel told
a worker to write a file it had already decided did not exist, and then
refused the write.

**The fix.** The contract is closed under the deliverable's own
references. A file the manifest names is a file the job owes.

- `manifestcheck.referenced_asset_paths` -- where a referenced asset
  belongs. A manifest is served from its own folder, so
  `/icons/icon-192.png` in `frontend/public/manifest.webmanifest` is
  `frontend/public/icons/icon-192.png` in the package.
- `paths.manifest_owed_files` -- the ONE reader of the files a job's own
  manifests name. Only the DECLARED manifests are read, so the contract
  stays bounded, and only LOCAL assets count: a remote icon is the
  browser's problem, not the package's.
- `tools._declared_set` -- the write gate now allows those files, so a
  worker can write what the job owes.
- `agent._owed_file_plan_items` -- the plan now has a PIECE for them, so
  somebody is on the hook.
- `tools._batch_items_for_a_job` -- the plan lock asks "does this plan add
  files the brief still owes?". If it reads only the customer's words, a
  plan that adds the icon is refused as a DUPLICATE of the locked plan and
  the piece is never created. The check and the plan now read the SAME
  owed set.
- `bus` -- the resume path passes the company id, so the reader can find
  the job's folder.

**And a binary deliverable is written by the tool that can write it.**
`write_file` writes TEXT. For a PNG it writes text under a `.png` name
-- so the customer receives a file that is not an image, and **nothing
can see it**: the package check asks whether the file is THERE, and it
IS there.

The kernel had a rule that refuses a script which cannot produce the
file a piece owes, and the refusal pointed at `write_file`. For a TEXT
deliverable that rule is right. For a BINARY one its premise is FALSE --
`write_file` cannot produce a PNG either -- and the worker that follows
the instruction writes the wrong bytes.

Live proof, from the job's own conversation, on the Programmer's attempts
at `package-lock.json`:

```
ERROR: A script cannot produce your file, so this script did not run.
The file on disk is the version the QC REJECTED:
jobs/44c4247c-.../package-lock.json ...
```

Forty pieces tried to produce that lockfile. The kernel refused the tool
that could produce it and pointed at the one that cannot.

So: a TEXT deliverable is still written by `write_file` (and the script
that cannot produce it is still refused -- twenty-five scripts is not a
turn of work), and a BINARY deliverable is written by `run_python`, which
runs in the job's own folder and can write real bytes. The file still has
to MOVE: a script that prints and does not write has produced nothing.

**And a lockfile is written by the RESOLVER.**

The QC's verdict on the customer's `package-lock.json` was exactly right:

```
FAIL -- the lockfile is hand-written and not installable: it lists only the
direct deps, with no transitive closure and no integrity hashes, so the
exact command a reviewer would run (`npm ci`) aborts.
```

And "write it with `write_file`" is a dead end. Measured in the deployed
container, on this very `package.json`:

| | the hand-written file | what npm produces |
|---|---|---|
| bytes | 13 176 | **184 893** |
| packages in the closure | 26 (the direct deps) | **382** |
| packages with an integrity hash | **0** | **381** |

A model cannot type 184 893 bytes of resolved closure, and it cannot fake
it: an integrity hash is the registry's SHA-512 of a tarball, so it is
either the real one or it is wrong.

So the same rule, one step further: a deliverable is written by the tool
that can **PRODUCE** it. A text deliverable is written by `write_file`, a
binary one by `run_python`, and a **lockfile by the resolver** -- because
its content is not authored at all, it is computed from the dependency
tree and the registry.

**The kernel does not invent the lockfile.** It runs the resolver over the
job's OWN `package.json` and writes npm's own output to the path the job
owes -- the same relationship `write_file` has with the model: a tool
that writes, on the worker's behalf, the thing the worker asked for.

- `agentkernel/npmlock.py` -- the resolver. The image has no node and no
  npm, and the container cannot install one; but node is a download, and
  the node distribution **ships npm with it**. The resolver fetches node
  once into a shared cache folder under the data root and runs npm from
  there.
- `tools.npm_lockfile` -- the tool the worker calls. The gates are the
  gates `write_file` has, read by the same readers: inside this job's
  folder, not another job's, not already shipped, and one of the
  deliverable's own files.
- `agent._how_to_write_the_file` and `agent._lockfile_note` -- the
  guidance names the resolver instead of `write_file`.
- `prompts` -- every role that can write a deliverable file can also
  resolve one, because v2.2.286's rule is that a piece is never owned by
  a role that cannot change the file it owes.
- `role_cards/*.yaml` -- **the card and the allowlist are ONE list.** A
  card that does not name a tool the kernel grants is a capability
  nobody uses, and the kernel's own test says so: "a tool in the
  allowlist that the card does not mention is a capability nobody uses".
  All seven cards now advertise `npm_lockfile`.

Measured live in the deployed container, 2026-11-22, on the customer's own
`package.json`:

```
node v22.14.0 fetched in 1.5 s
$ npm install --package-lock-only --ignore-scripts
up to date in 15s
-> package-lock.json: 184 893 bytes, lockfileVersion 3,
   382 packages, 381 with an integrity hash
```

`--package-lock-only` writes the lockfile and **nothing else**: no
`node_modules`, no lifecycle scripts, no audit, no funding prompt. And
npm runs in a temporary folder, so the deliverable gains exactly one
file -- the one it was owed.

**The old cases still hold.** A contract with no manifest is unchanged. A
remote icon is not owed. A source file is still written as text, with no
talk of binary bytes. A file that is already in the package is still
WRITABLE, because a QC rejection means it has to be rewritten. A plan
that adds a file a live piece already owns is still refused -- one file,
one owner.

**Measured.**
`agentkernel/tests/test_v2318_the_contract_is_closed_under_the_deliverables_own_references.py`
-- **16 of 19 fail on the pre-fix tree**, every one of them on the
assertion and not on an import. The 3 that pass are the old-case guards,
and they pass on both trees.
`agentkernel/tests/test_v2318_a_binary_deliverable_is_written_as_binary.py`
-- **3 of 6 fail on the pre-fix tree**, every one of them on the
assertion and not on an import. The 3 that pass are the old-case guards,
and they pass on both trees.
`agentkernel/tests/test_v2318_a_lockfile_is_resolved_not_typed.py`
-- **9 of 11 fail on the pre-fix tree**, every one of them on the
assertion and not on an import. The 2 that pass are the old-case guards,
and they pass on both trees.

All three together: **28 of 36 fail on the pre-fix tree** (`72834c5`),
every one of them an `AssertionError`.

**No measurement changed.** Not one of the 38 eval briefs ships a web
manifest, so the closure has nothing to close over there.

## v2.2.317 -- 2026-11-22

**A FILE THE CUSTOMER NAMED IS A FILE THE JOB OWES.**

- The story, the rule and the measurement: [10.221].

The customer's LumiGreet job (`44c4247c`), on the deployed v2.2.315
build. The brief carries the customer's own contract -- **THIRTY**
files, including `infra/Caddyfile` and `Dockerfile` -- and the kernel's
parser reads all thirty. But the spec also carried a STRUCTURED
`deliverable_spec` with **TWENTY-EIGHT**, and `contract_for` let it
overwrite the parsed one:

```
PARSED from the customer's text : 30
STRUCTURED on the spec          : 28
contract_for(spec) -- THE ONE   : 28
```

The structured copy was not explicit: it was the same list, parsed by an
older parser that did not know `Dockerfile` and `Caddyfile` were file
names (v2.2.257 put them on the closed list). A stale guess won. And
the reviewer, who reads the customer's BRIEF, failed every package for
exactly that -- "(B) PACKAGE -- six contract files are still missing
from deliverable.zip.manifest.json and from disk: infra/Caddyfile,
...". The reviewer was right, the kernel was wrong, and the job could
not ship.

**The fix.** `brief.contract_for` -- the ONE reader -- takes the
**union** of the two lists for `required_files`: the structured
contract may ADD a file, and it may not DROP one the customer's own
words name. Delivering a file the customer named is what they asked
for; not delivering one is a job that cannot ship.

**The old cases still hold.** A job with only a structured contract, a
job with only a text contract, and a brief that declares no contract
are all unchanged; a scoped contract (a piece's own file list) is not
widened; and the `entry` and `package_format` still come from the
structured contract.

**No measurement changed.** The eval corpus carries no structured
`deliverable_spec` on any of its 38 briefs, and the `lumigreet-web-app`
brief already parsed to 30 -- the live job's 28 was the outlier.

**Measured.**
`agentkernel/tests/test_v2317_a_file_the_customer_named_is_a_file_the_job_owes.py`
-- **2 of 10 fail on the pre-fix tree**, on the assertion and not on an
import. The 8 that pass are the old-case guards, and they pass on both
trees.

## v2.2.316 -- 2026-11-22

**A HOLLOW VERDICT CANNOT COME BACK WRAPPED.**

- The story, the rule and the measurement: [10.220].

The customer's LumiGreet job (`44c4247c`), on the deployed v2.2.315
build. **25 of 28 files on disk** and the job could not ship: seven
pieces had failed, and three of them had been handed feedback that
named **no defect at all** -- `placeholder - not a real review`,
`Not a deliverable review - placeholder pending file write.`, `Not yet
written - I have not received the brief for job 44c4247c-...`. Two more
were handed the same hollow verdict **wrapped** in the kernel's own
sentence. The brief said "the notes below say why" and the notes below
were a placeholder, so the worker rewrote the file, the kernel saw the
same bytes, refused the hand-off, and the piece failed.

**Why it came back.** v2.2.312 refused a hollow FAIL where it is
*recorded*, but the notes a worker is finally handed are not the notes
the reviewer wrote -- they are the kernel's own sentence with the
reviewer's notes under it, and the refused verdict came back wrapped.

**And the unwrapping that should have exposed it was dead code.** The
recovered batch `ed436f0` ("v2.2.174 to v2.2.276") re-inserted an older
copy of five module-level readers into `paths.py`. Python keeps the
LAST definition, so the copy that ran was the one *without* the v2.2.258
unwrapping and the v2.2.258 fix never executed.

**The fix.** One module, `agentkernel/verdicts.py`, holds the ONE reader
of "do these notes name a defect the worker can repair?" --
`fail_names_no_defect` and `actionable_notes`. It is applied to the note
the **worker** gets: the plan payload, the brief, the `qc_fail` event
and the COO's revision request. A verdict that names no defect is not
wrapped around the kernel's sentence either, so the next round reads
"no reviewer's notes" instead of reading a verdict nobody made. `""` is
the honest answer, and it is what makes the brief say the file is OWED.
And `paths.py` now has ONE copy of each reader.

**The old cases still hold.** A real defect reaches the worker intact
in the plan payload, in the brief and in the `qc_fail` event; the
reviewer's notes are still the reviewer's notes and not the kernel's
wrapper; and a hollow verdict is still refused where it is recorded.

**Measured.**
`agentkernel/tests/test_v2316_a_hollow_verdict_cannot_come_back_wrapped.py`
-- **13 of 15 fail on the pre-fix tree** (`d823ace`), on the assertion
and not on an import. The 2 that pass are the old-case guards, and they
pass on both trees.

## v2.2.315 -- 2026-11-22

**A FILE THAT CONTAINS AN `<svg>` IS NOT AN SVG DOCUMENT.**

- The story, the rule and the measurement: [10.219].

The customer's LumiGreet job (`44c4247c`), on the deployed v2.2.314
build. The company's log repeated, every watchdog tick:

```
declared file frontend/src/main.tsx is on disk but its bytes are a SVG
image: the name claims text and the contents are a picture, so the
declared file is still owed
```

`frontend/src/main.tsx` is **21,019 bytes of TypeScript** whose 7,442nd
byte opens a JSX template literal (`<svg className="lg-mark__svg" ...>`).
`imagecheck` decided what a file was by SEARCHING its bytes for `<svg`,
so a file that merely *contained* an `<svg` tag was an SVG document --
and the declared-file check then said the file was owed. The worker was
told to write a file it had already written, and the job could not ship.

**The fix.** An SVG is an XML **document**: its root element is `<svg`,
and the only things that may come before it are an XML declaration, a
comment, a DOCTYPE and whitespace. Anything else -- a JavaScript
comment, an `import`, a brace -- means the bytes are not an SVG
document. `imagecheck._svg_document_start` is the one reader of that
question, and both the format sniff and the size reader go through it.

**The old cases still hold.** A real SVG is still an SVG and its size is
still read; an SVG with an XML declaration, a leading comment or a
DOCTYPE is still an SVG; a PNG is still a PNG; and a file whose name
claims text and whose bytes really are a picture is still OWED -- the
v2.2.297 rule keeps catching the photograph delivered as the job's
`compose.yaml`.

**Measured.**
`agentkernel/tests/test_v2315_a_file_that_contains_an_svg_is_not_an_svg.py`
-- **2 of 9 fail on the pre-fix tree**, on the assertion and not on an
import. The 7 that pass are the old-case guards, and they pass on both
trees.

## v2.2.314 -- 2026-11-22

**A JOB THAT IS STILL WORKING IS NOT ASKED TO RE-PLAN, AND A MANIFEST MUST POINT AT FILES THE PACKAGE HOLDS.**

- The story, the rule and the measurement: [10.218].

**The other path that asked for a new plan was still open.** v2.2.313
gated the delivery gate's ask. When a piece fails the QC,
`_emit_qc_failed` ALSO wakes the CEO and tells the COO **directly** --
and both happened while the rest of the job was still working. A plan
REPLACES the pieces it names, so every one of those asks was a fresh
round of work thrown away: the customer's LumiGreet job reached **377
superseded pieces** and stopped moving, its revisions superseding the
revision that was already working on the same file.

**The fix.** The rule lives in the method that asks: a job with a piece
in `running` or `in_qc` is not woken and not told to re-plan. The reason
is logged and counted (`qc_fail_deferred_until_quiet`). The ask is not
lost -- the delivery gate asks for it when the job is quiet, counts the
asks, and ends the job with the truth if nobody re-plans.

**The QC could not see a file that is not there.** The LumiGreet
package declares 28 files, and `frontend/public/manifest.webmanifest`
names three icons -- `/icons/icon-192.png`, `/icons/icon-512.png` and
`/icons/icon-maskable-512.png` -- and **none of the three is in the
package**. The QC passed it: the static checker bans the word
"placeholder", looks for unfilled template slots and reads the required
sections, and none of those can see a missing file. The customer
receives a zip, so an icon that is not in the zip does not exist.

**The fix.** A new module, `agentkernel.manifestcheck`, is the ONE
reader of what a manifest means: only the `icons` and `screenshots`
lists are read (`start_url` and `scope` are routes, not files), only a
local ASSET reference is checked, the file must be in the package, and a
file a live piece still owes is late rather than missing.

**The old cases still hold.** A quiet job is still asked to re-plan, a
package that holds the files its manifest names still passes, a manifest
with no icons still passes, and a manifest that is not JSON is not a
kernel failure.

**Measured.**
`agentkernel/tests/test_v2314_a_quiet_job_and_a_complete_package.py`
-- **6 of 11 fail on the pre-fix tree**, on the assertion and not on an
import. The 5 that pass are the old-case guards, and they pass on both
trees.

## v2.2.313 -- 2026-11-22

**A PLAN MAY NOT TAKE A FILE AWAY FROM A PIECE THAT IS WORKING ON IT.**

- The story, the rule and the measurement: [10.217].

The customer's LumiGreet job (`44c4247c`), resumed in place on the
v2.2.312 build: twenty pieces went to work on the files the job still
owed. At 01:51:38 the delivery gate asked the COO to re-plan the job, and
at 01:52:12 the plan superseded **twenty running pieces** -- and every
one of those workers was told "your subtask is superseded; there is
nothing left to do on it". The job's file count did not move for fifteen
minutes, and the round repeated.

**The fix.** The re-plan ask waits for the job to be **quiet**: a job with
a piece in `running` or `in_qc` is not asked, because the plan the COO
writes REPLACES the pieces it names. And a plan may not plan a file that
a working piece owns -- the item is dropped and the working piece keeps
its file, which is what v2.2.202 already said and what the kernel's own
rescue plan already did.

**The old cases still hold.** A job with a failed piece and nothing in
flight is still asked to re-plan, the work a failed piece owes is still
planned, and a file nobody was working on is still planned.

**Measured.**
`agentkernel/tests/test_v2313_a_plan_may_not_take_a_file_from_a_working_piece.py`
-- **3 of 7 fail on the pre-fix tree**, on the assertion and not on an
import. The 4 that pass are the old-case guards, and they pass on both
trees.

## v2.2.312 -- 2026-11-22

**A VERDICT THAT NAMES NO DEFECT IS NOT A VERDICT.**

- The story, the rule and the measurement: [10.216].

The customer's LumiGreet job (`44c4247c`), measured on the deployed
v2.2.311 build: seven FAIL verdicts, and **three of them named no defect
at all** --

```
placeholder - not a real review

Not ready to submit: my working context was compacted and I no longer hold
the literal job brief or the verbatim README head text; I am re-requesting
them from the assigning agents ...

Not yet written -- I have not received the brief for job 44c4247c-...
```

A FAIL is a CORRECTION: it is what the worker is given to repair the
file. Each of those three produced a revision, **seventeen of the twenty
running revisions carried no feedback at all**, and every one of their
briefs opened with "The reviewer rejected the last version of this file"
-- for a file no reviewer had ever ruled on. The job walked in a circle
until the kernel's cap ended it: **217 superseded pieces, 18 of 28 files,
FAILED**.

**The fix.** A FAIL that names no defect is REFUSED: the piece is not
failed, the worker is not sent back, and the job is not told to re-plan.
The **reviewer is asked again**, on the same deliverable, with the brief,
the requirements and the file attached -- because the reason it had
nothing to say was that it had lost them. After three asks the piece
fails with the truth. And a revision brief with no reviewer's notes now
says what is true: the file is OWED, no verdict names a defect, and the
work is to write it from the deliverable's own requirements.

**The old cases still hold.** A fail that names a real defect is recorded
and the piece fails; a deterministic-check fail is recorded; a pass is
judged by the v2.2.280 rule; and a revision brief that DOES carry the
reviewer's notes still says the reviewer rejected the file.

**Measured.**
`agentkernel/tests/test_v2312_a_verdict_that_names_no_defect_is_not_a_verdict.py`
-- **12 of 18 fail on the pre-fix tree**, on the assertion and not on an
import. The 6 that pass are the old-case guards, and they pass on both
trees.

## v2.2.302 -- 2026-11-12

**THE JOB'S ENTRY WAS OWNED BY THE ONE PIECE THAT WAS FORBIDDEN TO
WRITE IT.**

- The story, the rule and the measurement: [10.206].

The customer's LumiGreet job (`8d350c8a`), measured on the deployed
v2.2.301 build, declared **28** files. **27** of them were on disk and
correct. The 28th -- the **ENTRY**, `compose.yaml` -- was a 96,114-byte
JPEG (1024 x 1024), and no one could write it.

The owner was the **packaging** piece. Its assignment said:

```
Deliverables you own (you may write these, and only these):
- deliverable.zip at the job root (rebuilt from the real tree).
- deliverable.zip.manifest.json at the job root (regenerated FROM the
  zip you just built).
- a package report md at jobs/<task>/package-report.md.
```

and its brief said: *"Do not rewrite another piece's source file. If you
find a defect in one (for example a non-YAML compose.yaml, ...), list it
with its path and what it should be -- defects are listed, not papered
over."*

So the kernel told it "you own `compose.yaml`" and "do not rewrite
another piece's source file" in the same breath. It asked **three**
times, the piece failed, and the job could not ship.

**Where it came from.** `tools._pin_deliverable_filename` (v2.2.9) pins
the job's declared deliverable onto the FINAL piece, so the COO cannot
name the wrong file. It **overwrote** the packaging piece's path with
the job's entry.

**The fix.** A piece that delivers the **package** owns the archive and
the manifest -- and **the kernel builds the package at delivery** -- so
it owns **no file** of the set the customer asked for, and the entry
belongs to the piece that **writes** it. A packaging piece owns the
**JOB FOLDER** (v2.2.182): a check, not a file.

* `paths.piece_is_a_packaging_piece` -- the ONE reader that tells a
  packaging piece from a piece that writes a file. It reads the
  **assignment** as well as the brief, and it reads a claim as **the
  line plus the list items under it**, because "Deliverables you own:"
  and the three bullets under it are one thought written on four lines.
* `paths.owed_declared_files` -- it now continues past a packaging
  piece, so the entry is **OWED** (v2.2.224) and the kernel plans a
  piece that writes it.

**The old cases still hold.** A plain final piece still gets the entry;
a final piece that claims a declared file still gets it; a file a real
piece writes is still not owed.

**Measured.**
`agentkernel/tests/test_v2302_the_shipper_of_a_packaged_job_does_not_own_the_entry.py`
-- **5 of 8 fail on the pre-fix tree**, on the assertion and not on an
import.

## v2.2.301 -- 2026-11-12

**THE READER TOLD THE MODEL TO RUIN A GOOD FILE.**

v2.2.298 made the reader stop crashing on a file that is not text. The
note it wrote said the same thing for **every** file that is not text:

```
compose.yaml is NOT text -- it is a JPEG image (96 x 96). It cannot be
read as a text file, and it is not the file the job declared. If the job
declared this path as code, the file has to be WRITTEN again as the file
the job declared.
```

Read the middle sentence against a job that **declared a picture**:

```
icon.png is NOT text -- it is a PNG image (1024 x 1024). ... it is not
the file the job declared ... the file has to be WRITTEN again
```

That is a **false instruction**. The file IS the file the job declared,
it is correct, and the model is being told to write over it -- with
text, because text is all the model can write.

The name is the claim and the bytes are the truth (v2.2.297). So the
note now asks **one** reader -- does the NAME promise text? -- and only
a file whose name promised text is told to be written again. A file that
is simply not text is described, and nothing more is owed: the kernel
does not invent a contract the brief did not ask for.

- `_name_claims_text` is the **one** reader of the text-claiming
  extensions, and the check that looks at a file's bytes uses it too,
  so the reader and the note cannot disagree about what a name claims.
- A picture wearing a **text** name is still owed -- that is the
  defect v2.2.298 was built for, and it is unchanged.
- A binary file under a **text** name is still owed: the name promised
  text and the bytes are not text.

`agentkernel/tests/test_v2301_the_reader_does_not_tell_the_model_to_ruin_a_good_file.py`
-- **1 of 4 fail on the pre-fix tree**, on the assertion and not on an
import. The three that pass on both trees are the old cases: a picture
wearing a text name is still owed, a binary file under a text name is
still owed, and the note still says what the file is and names it.

## The measurement -- v2.2.145 to v2.2.277 -- 2026-10-26

**Six briefs, twenty runs, and the number the product actually earns.**

This is the index entry for [11.16]. The spec section is the long form:
what each run found, which defect it was, which fix it produced, and what
still does not work. This file is the measurement in one place.

<!-- measurement:summary START -->
| run | briefs | passed | mean | spread |
|---|---|---|---|---|
| v2.2.145 | 1 | 0 | 0.000 | 0.000 |
| v2.2.146 | 5 | 3 | 0.880 | 0.300 |
| v2.2.148 | 5 | 3 | 0.600 | 1.000 |
| v2.2.152 | 3 | 1 | 0.333 | 1.000 |
| v2.2.153 | 3 | 2 | 0.667 | 1.000 |
| v2.2.154 | 1 | 0 | 0.000 | 0.000 |
| v2.2.155 | 2 | 0 | 0.000 | 0.000 |
| v2.2.156 | 2 | 0 | 0.000 | 0.000 |
| v2.2.157 | -- | -- | -- | -- |
| v2.2.158 | 1 | 0 | 0.000 | 0.000 |
| v2.2.159 | -- | -- | -- | -- |
| v2.2.160 | 5 | 0 | 0.000 | 0.000 |
| v2.2.161 | 5 | 2 | 0.400 | 1.000 |
| v2.2.165 | 1 | 0 | 0.000 | 0.000 |
| v2.2.170 | 1 | 0 | 0.000 | 0.000 |
| v2.2.171 | 1 | 0 | 0.000 | 0.000 |
| v2.2.172 | 1 | 0 | 0.000 | 0.000 |
| v2.2.287 | 1 | 0 | 0.000 | 0.000 |
| v2.2.297 | 1 | 0 | 0.950 | 0.000 |
| v2.2.301 | -- | -- | -- | -- |
| v2.2.302 | -- | -- | -- | -- |
| v2.2.303 | 1 | 0 | 0.000 | 0.000 |
| v2.2.304 | -- | -- | -- | -- |
| v2.2.305 | -- | -- | -- | -- |
| v2.2.306 | -- | -- | -- | -- |
| v2.2.313 | 4 | 0 | 0.000 | 0.000 |
| v2.2.314 | -- | -- | -- | -- |
| v2.2.317 | -- | -- | -- | -- |
| v2.2.318 | -- | -- | -- | -- |
| v2.2.319 | -- | -- | -- | -- |
| v2.2.320 | -- | -- | -- | -- |
| v2.2.321 | -- | -- | -- | -- |
| v2.2.322 | -- | -- | -- | -- |
| v2.2.323 | -- | -- | -- | -- |
| v2.2.324 | 0 | 0 | 0.000 | 0.000 |
| v2.2.325 | 0 | 0 | 0.000 | 0.000 |
| v2.2.327 | 0 | 0 | 0.000 | 0.000 |
| v2.2.328 | 0 | 0 | 0.000 | 0.000 |
| v2.2.329 | 0 | 0 | 0.000 | 0.000 |
| v2.2.330 | 0 | 0 | 0.000 | 0.000 |
| v2.2.331 | 0 | 0 | 0.000 | 0.000 |
| v2.2.332 | 0 | 0 | 0.000 | 0.000 |
| v2.2.333 | 0 | 0 | 0.000 | 0.000 |
| v2.2.334 | 0 | 0 | 0.000 | 0.000 |
| v2.2.335 | 0 | 0 | 0.000 | 0.000 |
| v2.2.336 | 0 | 0 | 0.000 | 0.000 |
| v2.2.337 | 0 | 0 | 0.000 | 0.000 |
| v2.2.338 | 0 | 0 | 0.000 | 0.000 |
| v2.2.339 | 0 | 0 | 0.000 | 0.000 |
| v2.2.340 | 0 | 0 | 0.000 | 0.000 |
| v2.2.341 | 0 | 0 | 0.000 | 0.000 |
| v2.2.342 | 2 | 0 | 0.000 | 0.000 |
| v2.2.343 | 6 | 2 | 0.333 | 1.000 |
| v2.2.343a (host disk) | 6 | 0 | 0.000 | 0.000 |
| v2.2.343b (port forward) | 6 | 0 | 0.000 | 0.000 |
<!-- measurement:summary END -->

The v2.2.154, v2.2.287 and v2.2.324 rows are here and their report
files are not: those runs were stopped before the runner wrote the report,
and a number nobody measured is not invented to fill a cell. The v2.2.324
run scored **no brief at all** -- it was stopped with its first brief
still going, because the build it was measuring was about to change -- so
its briefs column is **0**, which is not the same as a brief that scored
zero. The v2.2.297 row used to be a third such row -- and it is not any
more: the job that cancelled run had started had already **shipped**, and
re-scoring that job with the same rubric on the same build gives **0.950**
(see [10.204]).

<!-- measurement:status START -->
The v2.2.157, v2.2.159, v2.2.301, v2.2.302, v2.2.304, v2.2.305,
v2.2.306, v2.2.314, v2.2.317, v2.2.318, v2.2.319, v2.2.320, v2.2.321,
v2.2.322, v2.2.323 rows are empty because that run was never taken. The
v2.2.343 row is the final run: taken on 2026-11-24 against the deployed
**v2.2.343 -- v2.2.344** build -- 6 briefs, 2 passed, mean 0.333, spread
1.000.
<!-- measurement:status END -->

<!-- measurement:final START -->
| brief | score | what happened |
|---|---|---|
| `neuragreet-system-spec` | **0.000 TIMEOUT** | the job did not ship before the 2400s timeout; last state: working |
| `ticoshop-roast-calculator` | **0.000 TIMEOUT** | the job did not ship before the 2400s timeout; last state: working |
| `ticoshop-drip-arcade` | **1.000** | shipped |
| `saltcreek-teaser-package` | **1.000** | shipped |
| `sablewood-logo-suite` | **0.000 TIMEOUT** | the job did not ship before the 2400s timeout; last state: working |
| `grayling-settlement-reconciliation` | **0.000 TIMEOUT** | the job did not ship before the 2400s timeout; last state: working |

**6 briefs, 2 passed, mean 0.333, spread 1.000.**
<!-- measurement:final END -->

<!-- measurement:comparison START -->
**All 20 runs, brief by brief.**

| brief | v2.2.145 | v2.2.146 | v2.2.148 | v2.2.152 | v2.2.153 | v2.2.155 | v2.2.156 | v2.2.158 | v2.2.160 | v2.2.161 | v2.2.165 | v2.2.170 | v2.2.171 | v2.2.297 | v2.2.303 | v2.2.313 | v2.2.342 | v2.2.343 | v2.2.343a (host disk) | v2.2.343b (port forward) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `ticoshop-roast-calculator` | 0.000 TIMEOUT | 1.000 | 1.000 | 1.000 | 0.000 TIMEOUT | 0.000 FAIL | 0.000 TIMEOUT | 0.000 TIMEOUT | 0.000 FAIL | 0.000 TIMEOUT | 0.000 TIMEOUT | 0.000 TIMEOUT | 0.000 TIMEOUT | - | - | 0.000 TIMEOUT | 0.000 TIMEOUT | 0.000 TIMEOUT | 0.000 FAIL | 0.000 FAIL |
| `ticoshop-drip-arcade` | - | 1.000 | 1.000 | 0.000 TIMEOUT | 1.000 | 0.000 FAIL | 0.000 TIMEOUT | - | 0.000 FAIL | 1.000 | - | - | - | - | - | 0.000 TIMEOUT | - | 1.000 | 0.000 FAIL | 0.000 FAIL |
| `saltcreek-teaser-package` | - | 1.000 | 0.000 TIMEOUT | 0.000 TIMEOUT | 1.000 | - | - | - | 0.000 FAIL | 1.000 | - | - | - | - | - | 0.000 TIMEOUT | - | 1.000 | 0.000 FAIL | 0.000 FAIL |
| `sablewood-logo-suite` | - | 0.700 FAIL | 0.000 TIMEOUT | - | - | - | - | - | 0.000 FAIL | 0.000 TIMEOUT | - | - | - | - | - | - | - | 0.000 TIMEOUT | 0.000 FAIL | 0.000 FAIL |
| `grayling-settlement-reconciliation` | - | 0.700 FAIL | 1.000 | - | - | - | - | - | 0.000 FAIL | 0.000 TIMEOUT | - | - | - | - | - | - | - | 0.000 TIMEOUT | 0.000 FAIL | 0.000 FAIL |
| `neuragreet-system-spec` | - | - | - | - | - | - | - | - | - | - | - | - | - | 0.950 FAIL | 0.000 TIMEOUT | 0.000 TIMEOUT | 0.000 TIMEOUT | 0.000 TIMEOUT | 0.000 TIMEOUT | 0.000 FAIL |
<!-- measurement:comparison END -->

**What each run found, and what it shipped as.**

- **v2.2.145** -- one brief, and it failed the hardest way a job can fail:
  0.000, because the job never shipped, because the kernel told the worker
  to write a file whose NAME WAS A SENTENCE, 229 times over. That is
  [10.150] and [10.151].
- **v2.2.146** -- 3 of 5, mean 0.880. Two of the failures were the RUBRIC's
  and not the product's: one demanded an SVG element mix the brief never
  mentioned, the other demanded a TOTAL row that contradicted the
  assignment the worker was given. Both rubrics are fixed, and the same
  live deliverables re-score at 4 of 5, mean 0.940.
- **v2.2.148** -- 3 of 5, mean 0.600, spread 1.000. A WORSE mean on a
  BETTER benchmark: the two timeouts are the two defects this run found --
  the reviewer's view was two different things ([10.153]), the review body
  was cut by the window it was rendered into ([10.154]), a declared file was
  refused as "already shipped" when it had never been written ([10.155]),
  and a dead plan locked the CEO out of its own recovery ([10.156]).
- **v2.2.152** -- 3 briefs, 1 passed, mean 0.333. The Drip Dash brief
  timed out, and the job's own notes say why: the Copywriter AND the
  Designer were each asked for `styles.css` and `game.js`, because every
  reader in the kernel looked for a piece's path in only one of the two
  places a plan puts it. The Salt Creek brief was parked by MiniMax's own
  Token Plan window and did not ship inside the timeout -- a provider
  event, not a product one, and the report says so. That is [10.157].
- **v2.2.153** -- three briefs, before the run was stopped on purpose. The
  drip-arcade brief went from 0.000 to **1.000** -- the SAME brief, on the
  same product, after the fix that made a piece's file visible to the
  kernel -- and the saltcreek brief went from 0.000 (parked by the
  provider's own quota window) to **1.000**. The roast-calculator brief
  went the other way, and the reason was NOT the product's plan: the
  Programmer's pieces were **BLOCKED**, because every model call that
  failed on that job failed at exactly 60.4 seconds -- the provider's
  gateway dropping a request that had not answered inside its window. That
  is v2.2.154.
- **v2.2.154** -- the run that found the NEXT defect, and the run with
  the cleanest transport numbers in the whole series: **0 failed calls in
  116 calls, then 0 in 109**, against 58.5 percent on v2.2.153. The
  chat path rides the stream now, and the dead link was asked ONCE in the
  whole company instead of once per chain walk. Then the planner ran out
  of output tokens: `finish_reason: length`, 15,998 tokens out, a
  **152-character answer**, **43,599 characters of reasoning**, and a
  `submit_plan` whose arguments arrived as `{}`. The chain accepted the
  cut-off answer as the answer, the plan was not there, and the turn went
  hunting for files. One brief started, none finished, and the run was
  stopped there.
- **v2.2.155** -- the run that found the defect AFTER the cut-off rule,
  and it is the same roast calculator again. The chain did its job: the
  COO's planning answer was cut off at the 16,000-token cap (135.5 s,
  `usage out: 16000`) and it carried a **complete** `submit_plan`, so
  the chain kept it. And then the AGENT threw it away -- the truncation
  branch ended the model iteration BEFORE the block that executes tool
  calls, so the plan was never submitted. The turn went looking for the
  thing it had just produced (`read_file README.md` -> file not found,
  `jobs/` -> is a directory, and two more the same way), four errors in a
  row ended it, and the job died in `coo_assigned` with **no pieces at
  all**. One brief started, none finished, and the run was stopped there.
- **v2.2.156** -- two briefs, and the fix FIRED IN THE PRODUCT: the counter
  `cut_off_action_executed` went from 0 to 1 during the roast-calculator
  brief, on the Programmer's turn, whose answer was cut off at the
  16,000-token cap (147.5 s) while it was carrying a COMPLETE
  `write_file` call. The kernel RAN the call and asked for the
  continuation after the tool result -- on v2.2.155 that same shape
  killed the job with no pieces at all. The brief then did what the
  v2.2.155 build could not do at all: the plan landed, the Programmer
  wrote files, the QC failed the piece for an honest reason ("the
  handoff manifest lists exactly one file (index.html, file_count 1)"),
  the CEO asked for a revision, the COO's first two revision plans were
  refused WITH THE FIX IN THE NOTE, the model applied the correction on
  its next attempt, three revisions were accepted and dispatched,
  `app.js` (7,671 B) landed and `index.html` was revised three times --
  and it still scored **0.000, a timeout**, because the deliverable did
  not converge inside 2,400 s. The second brief, Drip Dash, got its
  plan and its pieces and was then stopped by the PROVIDER: the account
  ran out of quota mid-review and the job parked itself ("the minimax
  account is out of quota for now; the job is parked and resumes by
  itself when the provider's window resets"). It scored **0.000** too,
  and the report says whose zero it was.
- **v2.2.157** -- the run was never taken: the provider's window was closed
  when it was due to start and it did not reopen inside the release. The fix
  it measures is the one the v2.2.156 run found: an answer that carries
  neither text nor a call is not an answer, so the chain moves on. The
  build is deployed, the live proof is 17/17, and the report file for that
  run does not exist -- so the writer prints `--` for it and never a number.
- **v2.2.165** -- one brief, and it was stopped on purpose. The Tico Coffee
  job was left owing `index.html` with NOBODY owning it: the plan reconcile
  had superseded the piece that owned it, so the piece that happened to be
  working was asked to write a file it had never been given. That is the
  v2.2.160 disaster in a path v2.2.160 did not cover, because v2.2.160
  fixed who SHIPS and not who may be ORPHANED. The run is recorded with one
  brief and one zero, because a short run is recorded rather than hidden.
  That is [10.173].
- **v2.2.170** -- one brief, and it was stopped on purpose for the same
  reason. The same shape, one version later: the plan was revised, the
  reconcile superseded the PROGRAMMER in the same moment, and the
  INTEGRATOR -- the last owner of `index.html`, kept alive by v2.2.169 --
  still waited for it. A superseded piece is not PASSED and never will be,
  so the integrator waited for a corpse for ever and the job could neither
  ship nor fail. That is [10.175].
- **v2.2.171** -- one brief, and it was stopped on purpose for the same
  reason again. The Designer's visual spec was auto-failed by the
  **deterministic check** at 13:20:18 -- "contains banned phrase:
  'placeholder'; missing required section: 'dimensions'; missing required
  section: 'on-asset text'" -- and the piece carried **no fingerprint of the
  content it had judged**. The reader that asks "did the worker redo the
  work?" had nothing to compare, said "I cannot tell", and let the
  hand-over gate hand the **rejected bytes** straight back to the QC at
  13:23:07 -- unchanged, 23972 bytes, mtime still 13:20:18. The second
  revision was handed the same bytes at 13:27:37. That is [10.176]. The
  same log also showed the gate working correctly for the MODEL QC,
  minutes apart, and showed the refusal was a LOOP: `cf04de83` was refused
  **734 times** over 38 minutes, `be537754` 121 times, `a1c9c5c8` 77 times.
  That is [10.177].
  The numbers in this block are written by `scripts/finalize_measurement.py`,
  which reads them out of the report files: a run with no report is `--`,
  never a number, and the CI checks that this file and the spec still carry
  the reports' numbers.

<!-- measurement:findings START -->
**What the last complete run found.** The last COMPLETE run -- the five
briefs on the deployed **v2.2.161** build -- was taken on 2026-10-26: **5
briefs, 2 passed, mean 0.400, spread 1.000.** It is the first honest
spread since v2.2.148, and it found the defect that v2.2.162 fixes.

- **The FIRST brief found the defect that is now [10.167].** The Tico
  Coffee brew calculator timed out at 2400 s with a COMPLETE and correct
  deliverable on disk -- `index.html` (5237 B), `styles.css` (3996 B),
  `app.js` (8386 B), `deliverable.zip` + manifest -- and the job still
  sitting in `qc_review`. The QC's verdict had been thrown away by the
  turn-stop guard, and the plan had never been asked for. The work was
  DONE and the job could not say so.
- **TWO of the three zeros are that same shape.** `sablewood-logo-suite`
  also timed out at `working:delivered`. A timeout with the work finished
  is not a failure to work; it is a failure to SHIP, and the report says
  which one it was.
- **The THIRD zero never started.** `grayling-settlement-reconciliation`
  timed out at state `open`. It is the brief that STRADDLED the v2.2.161
  -> v2.2.162 deploy (resumed by boot recovery, so it ran on both
  builds), and it ran in the same company as the customer's own live
  Neuragreet job, which was working the whole time. The measurement and
  the customer's job were competing for one company, one agent pool and
  one provider window. The report says so.
- **The two briefs that DID ship are the evidence the product works.**
  `ticoshop-drip-arcade` and `saltcreek-teaser-package` scored 1.000
  each: a plan, pieces, files on disk, a QC verdict, a hand-off and a
  shipped job. A spread of 1.000 means the set RANKS the good outcomes
  above the bad ones, which is what a benchmark is for.

**The run AFTER it found another defect, and it was stopped on purpose.**
The **v2.2.165** run -- the same five briefs on the deployed v2.2.165
build -- got ONE brief and was stopped, because that one brief found the
defect that is now [10.173]: the plan reconcile superseded the piece that
owned `index.html`, so the Tico Coffee job was left owing a file that
NOBODY owned, and the piece that happened to be working was asked to
write a file it had never been given. That is the v2.2.160 disaster in a
path v2.2.160 did not cover, because v2.2.160 fixed who SHIPS and not who
may be ORPHANED. The run is recorded with one brief and one zero, because
a short run is recorded rather than hidden.

**And the v2.2.171 run found ANOTHER one, and it was stopped on purpose.**
The same five briefs on the deployed v2.2.171 build got ONE brief, and
the reason was in the PIECES. The Designer's visual spec was auto-failed
by the **deterministic check** at 13:20:18 -- "contains banned phrase:
'placeholder'; missing required section: 'dimensions'; missing required
section: 'on-asset text'" -- and the piece carried **no fingerprint of
the content it had judged**. The reader that asks "did the worker redo
the work?" had nothing to compare, said "I cannot tell", and let the
hand-over gate hand the **rejected bytes** straight back to the QC at
13:23:07 -- unchanged, 23972 bytes, mtime still 13:20:18. The second
revision was handed the same bytes at 13:27:37. That is [10.176].

The same log showed the gate working correctly for the MODEL QC,
minutes apart -- "hand-off on disk REFUSED for be537754: the file at
jobs/be537754-.../index.html is the version the QC REJECTED (content
hash b552da428ec69f51a2ff35bceb53d674)" -- and it showed the refusal
was a LOOP: `cf04de83` was refused **734 times** over 38 minutes,
`be537754` 121 times, `a1c9c5c8` 77 times. That is [10.177].

**What it did not measure.** The last complete run measured the
**v2.2.161** build, and this release ships **v2.2.164** through
**v2.2.173** on top of it -- the job list, the README, the readable
conversation, the orphan sweep that caused the v2.2.165 zero, the NULL
pin that put a seam in the middle of the list, the dead-edge repair
that caused the v2.2.170 zero, the fingerprint the QC now records, and
the cap on the refusal that followed. All of
them land AFTER it, so the run that closes the release is taken on the
deployed **v2.2.172** build, and it is the one the tables above are
waiting for.

**And the brief that was never scored, DELIVERED.** The v2.2.159
run's first brief kept running inside the container after the runner was
stopped, and it shipped at 06:37:13 -- twenty-nine minutes after it
was submitted, well inside the 2400 s budget: `index.html` (5,886 B),
`styles.css` (4,325 B), `app.js` (8,434 B), a `deliverable.zip`
(6,508 B) and its manifest. That is the SAME brief that timed out on
the v2.2.158 build. It was never scored, so it is not in the report
and not in the table; it is recorded here as an observation, not a
measurement.
<!-- measurement:findings END -->

**The fixes, and the proof that each one is the one that was needed.**

- `saltcreek-teaser-package` -- the SAME job, the SAME piece, the SAME file,
  before and after v2.2.151. Before: the write was refused. After: the file
  is on disk and the manifest went from `file_count: 1` to `file_count: 2`.
- `ticoshop-drip-arcade` -- the reviewer's request is now ONE body, built in
  ONE place, and it FITS: the body that was 25,924 chars against a 24,000
  window is now inside the window, and a file that is cut says so on its
  face instead of pretending to be whole.
- `cfc2db7b` -- the job whose recovery was refused twice ("plan already
  locked", "already_exists") can now recover: a lock on a dead plan is not a
  lock, and a duplicate guard does not fire against a corpse.
- `ticoshop-roast-calculator` -- the brief that scored 1.000 on v2.2.152 and
  0.000 on v2.2.153, because the pieces that write the app were BLOCKED by
  the gateway's sixty-second limit. On v2.2.154, with the chat path riding
  the stream, the answer came back and was cut off mid-call. On v2.2.156,
  with the agent EXECUTING a call carried by a cut-off answer: **0.000, a
  timeout** -- and it is a different zero from every other zero this brief
  has scored. The plan landed, the Programmer wrote files, the QC failed the
  piece for an honest reason ("the handoff manifest lists exactly one file
  (index.html, file_count 1)"), the CEO asked for a revision, the COO's
  first two revision plans were malformed and were refused WITH THE FIX IN
  THE NOTE, the model applied the correction on its next attempt, three
  revisions were accepted and dispatched, `app.js` (7,671 B) landed and
  `index.html` was revised three times -- all inside the window, and not
  shipped inside it. The work got FURTHER and still did not ship.
- `agentkernel/tests/` -- every fix carries a test that FAILS on the tree
  before it: 5 of 6 (v2.2.149), 6 of 8 (v2.2.150), 2 of 4 (v2.2.151), 3 of 5
  (v2.2.152), 7 of 15 (v2.2.153), 10 of 12 (v2.2.154), 2 of 4 (v2.2.155),
  3 of 5 (v2.2.156), 1 of 4 (v2.2.157), 4 of 8 (v2.2.172), 4 of 7
  (v2.2.173), on the assertions and not on an import.

**And what the measurement still does not say.**

- **THE FINAL RUN MEASURED THE v2.2.161 BUILD.** It was taken on 2026-10-26:
  5 briefs, 2 passed, mean 0.400, spread 1.000. This release also ships
  **v2.2.164** (the job list) and **v2.2.165** (a result that answered the
  wrong call), and both land after it -- so the run that closes THIS release
  is the one that follows, and its numbers are the ones this file keeps.
  The command that takes the run is in [11.16].
- **Six briefs out of thirty-six have been run against the live
  product.** The other thirty have been scored in fixture mode only
  -- the reference deliverable against its own rubric. A spread over six
  briefs is a spread, but it is not the whole set.
- **A plan that puts several large files in ONE piece still runs into
  the output cap.** The Programmer was asked for three files of working
  code and was cut off twice at the 16,000-token cap. The TRANSPORT is
  fixed (v2.2.154); the PLAN is not.
- **A job that does not converge is a timeout, and nobody is told.** It
  sits in `qc_review` waiting for a revision that is still coming.
  **A job that is stuck should say so to the owner.**
- **A measurement is only as clean as the machine that took it.** The
  v2.2.156 run's first brief was contaminated by a runner from the
  previous measurement that had never been stopped; it was found and
  stopped, and the number is reported as it came out.
- **The model chain is still four links to ONE provider.** Every link is
  MiniMax and every link shares one key, so a bad minute takes all four.
  A real fallback needs a second provider, and the owner's standing
  decision is that the OpenAI key is out of resources and will not be
  funded.
- The story, the rule and the tally: [11.16], and the sections it names.

## v2.2.152 -- 2026-10-25

**A GUARD AGAINST DUPLICATES MUST NOT FIRE AGAINST A CORPSE.**

Found by the stress run, on the Tico Coffee brew calculator (task
`cfc2db7b`). The job never shipped.

The QC failed the Copywriter for a real content defect -- the copy
contradicted the app it sat next to -- and the job never recovered. The
CEO did exactly what the workflow says to do:

    Revision needed.
    Please call submit_plan ONCE with a replacement subtask per failed
    subtask: same role (Copywriter), spec.revision_of=cf15f583-...,
    spec.qc_feedback=<QC notes verbatim below>

and the kernel answered:

    plan already locked for task cfc2db7b: 2 subtasks.
    Do NOT delegate to COO again.

The job sat in `qc_review` with a **complete** deliverable on disk --
app.js, index.html, styles.css and tips-copy.md, all four present -- one
failed piece, one blocked piece, and no way forward. The eval scored it
0.000.

The Salt Creek teaser package died of the same thing by the other door:
the COO asked for a replacement piece and the kernel answered
"already_exists" -- the replacement's title overlapped the failed
piece's title by 50% -- and then the turn ended.

Two guards against DUPLICATES could not tell a duplicate from a
REPLACEMENT. Both are right about a LIVE piece and wrong about a corpse:
a piece that has FAILED owns nothing (v2.2.148), will never run again,
and leaves its file behind for somebody else to write.

- **A locked plan on a dead piece is not a lock.** `send_message` lets
  the delegation through when the CURRENT plan holds a piece that has
  failed. Only the pieces the current plan names count: after a
  revision the failed piece is SUPERSEDED and drops out of the plan, so
  the lock binds again.
- **The duplicate guard does not fire against a corpse.** A piece that
  has FAILED or been SUPERSEDED is skipped by the (role, title) check. A
  duplicate of a LIVE piece is still refused.
- **The recovery is a loop, so it is capped.** One file may be handed
  to at most three replacement pieces in one job
  (`MAX_REPLACEMENTS_PER_FILE`). The cap is on the FILE, because the
  file is what is being re-made.
- `agentkernel/tests/test_v2152_a_guard_does_not_fire_against_a_corpse.py`
  -- **3 of 5 checks fail on v2.2.151**, on the assertions and not on an
  import. The two that pass on both trees are the old cases: a live
  plan still locks the CEO out, and a duplicate of a live piece is still
  refused.
- The story and the rule: [10.156], [11.16].

## v2.2.140 -- 2026-10-24

**ONLY THE OWNER OF A FILE MAY BE TOLD TO WRITE IT.**

A scoping correction to v2.2.138, caught by reading that section again
with the reviewer's eyes open.

v2.2.138 taught the kernel to say "you have not written it yet -- WRITE
it" when a worker reads the deliverable it was told to write. Right for
a worker. WRONG for the reviewer: the reviewer reads the file it is
judging, it does not own that file, and telling it "you have not
written it yet, write it" is an invitation to write the very work it
is supposed to judge. A self-review is not a review.

- The answer is ROLE-SCOPED. A role that owns a deliverable gets the
  v2.2.138 answer; every other role -- the reviewer, the CEO, the CFO,
  the COO, Sales -- gets the v2.2.137 answer unchanged (what is really
  there, and where the workspace root is).
- The list of roles that own a deliverable now lives in ONE place,
  `tools.DELIVERABLE_OWNING_ROLES`, because the hand-over needs it and
  the reader needs it. Two copies of a list is how the data root went
  wrong in the first place (v2.2.137): the second copy is the one that
  goes stale. `agent.py::_DELIVERABLE_ROLES` now IS that list.
- `agentkernel/tests/test_v2140_only_the_owner_writes.py` -- 8 of its 10
  checks fail on v2.2.139.
- The story and the rule: [10.144].

**And the company now runs on MiniMax only.** The OpenAI key is
depleted: the Writer's chain (`[gpt-4o, MiniMax-M3]`) answered 1,835
calls and then every call was a 429, and the spread was measuring the
result of that. So the OpenAI key is out of `config/secrets.env`, out of
the container's environment, and out of every bot chain; the Writer's
chain is now the house chain (`MiniMax-M3.1-Flash` -> `MiniMax-M3` ->
`MiniMax-M3-priority` -> `MiniMax-M2.7`), the same as the other nine
bots. The product cannot spend a depleted key on a retry loop that does
not know it is depleted. The owner's backup of the key is untouched.
The live proof grows an eleventh check: "the reviewer is never told to
write" -- the v2.2.140 rule, proven in the deployed container.

## v2.2.136 -- 2026-10-24

**A RESCUE THAT REPEATS FOR EVER IS NOT A RESCUE.**

This is the worst defect this project has found: an **infinite loop
inside the kernel**, on a live customer job, that the product could not
get out of.

The northgate job (`493db010`) was 40 minutes into a turn and getting
nowhere. The log, repeating:

```
turn complete: Programmer's subtask 8769ebf8 is passed; ending turn.
force-progress: Programmer on task 493db010 iterated 1516 times with no
                real work -- taking over on the agent's behalf
```

- **1516 iterations and climbing**, **9564 messages** on that one job,
  **1976 of them re-dispatches of the worker** -- and the job sat in
  `qc_review`, able to neither finish nor fail.
- The cause: **two gates that disagreed**. The settled check (v2.2.71)
  ends the turn when the agent's own piece has been ruled on -- the work
  is DONE. The force-progress gate (v2.1.7) then fired anyway: it saw
  "no real work" (of course there was none) and took over on the
  worker's behalf, re-asking a worker whose piece the QC had already
  ruled on. The worker woke, ended its turn for the same reason, and
  the gate fired again. The loop was self-sustaining because
  `_model_iters_on_task` only resets when the agent picks up a
  *different* task, so it only ever grew.
- **The fix, in two parts.** A settled piece is FINISHED, not stuck: the
  gate asks the settled check before it fires. And a **job gets a budget
  of rescues** -- the takeover is capped PER JOB, counted on the **task**
  (`Task.takeover_count`), with the policy in `budgets.max_job_takeovers()`
  (default 3, `AGENT_MAX_JOB_TAKEOVERS`). The counter is on the task
  because the agent is recreated every turn and the task is not: a
  counter on the agent would reset every turn and be no cap at all, the
  mistake v2.2.130 already paid for once.
- When the budget is spent the kernel stops taking over and records
  `force_progress_cap_reached` -- a **deliverable-risk** counter, because
  the kernel ran out of rescues and the job is still not right. It is
  counted **once per job** (a note on the task is the marker): the gate
  fires on every turn of a stuck job, and a counter that moved each time
  would report dozens of risk events for one fact. That is the v2.2.54
  inflation again, in a new place.
- **A third defect, found on the way.** The Programmer branch of the
  gate incremented `force_progress_takeover` a *second* time -- once at
  the gate, once in the branch -- so every Programmer takeover cost
  double and a code worker ran out of rescue budget twice as fast as any
  other role. The counter is now moved once, where the takeover happens.
- `agentkernel/tests/test_v2136_force_progress_settled.py`: 6 tests, **5
  fail on the old code**. The sixth is the case that did not change: a
  worker with a **RUNNING** piece is still taken over, because the
  rescue that unsticks a live job must keep working.

## v2.2.127 -- 2026-10-23

- **The kernel runs where the kernel runs.** Pillow was needed where
  the render is saved and the company image did not have it, so a
  render could not be made to agree with the name it was given. [10.128]
- **A job that has not been PLANNED cannot ship itself.** A file in the
  job folder is not a deliverable until the job has a plan, and a job
  with no plan was sailing straight past the QC. [10.127]
- **A render must not lie about its format**, and a barrier must not
  expire before the call it waits for. The provider returns JPEG; the
  job declared a PNG; the kernel saved one under the other's name and
  its own reviewer refused the file. [10.125, 10.126]

## v2.2.119 -- v2.2.124 -- 2026-10-23

- **The dashboard's key is the file's key.** Nothing to paste, ever:
  the dashboard reads the API key out of the ONE secrets file and
  sends it with every call. [10.119]
- **The quality score reaches the customer** -- the score panel was
  decorative. [10.120]
- **A verdict covers the WHOLE set**, and **a score says what it
  measured**: the rubric now reports, per dimension, what the brief
  did NOT ask for. [10.121, 10.122]
- **A render that was rendered and then lost** is now retried: a
  download that fails once is not a failed download. [10.123]
- **A measurement that is lost measures nothing**: the eval spread
  report is written after every brief, and atomically. [10.124]

## v2.2.104 -- v2.2.118 -- 2026-10-22

- **The kernel says ONE thing to do, and names it.** [10.104]
- **A deliverable SET has ONE instruction**, and a failed change never
  strands the job. [10.103]
- **A cancelled TURN is not a dead agent.** [10.102]
- **A revision is judged against the version it changes**, and the
  base version comes from the CHANGE REQUEST. [10.101, 10.109]
- **The version number counts deliveries**; the customer's words are
  DATA, never a format string. [10.099, 10.100]
- **The hand-over is about the FILES ON DISK**, and a revision never
  nests a revision. [10.116, 10.118]

## v2.2.90 -- v2.2.103 -- 2026-10-22

- **One path: the kernel and the worker mean the same folder**, and the
  hand-off gate lives where the hand-off happens. [10.90, 10.91]
- **An image is a deliverable the reviewer can SEE.** The image
  deliverable is checked as an image -- real bytes, not a name -- and
  the bytes travel to the reviewing model as image parts. [10.92]
- **The dashboard was down and nobody noticed**: nginx resolves the
  upstream PER REQUEST, so the dashboard starts whether or not the
  control plane is up. [10.93]
- **The provider surface is VISIBLE**, and the CI runs the dashboard.
  [10.95, 10.96]
- **The eval set can RANK**, and the reviewer sees the BEFORE. [10.97,
  10.98]

## v2.2.55 -- v2.2.87 -- 2026-10-22

- **A deliverable is a PACKAGE, not a file**, and the scorer must see
  the WHOLE deliverable. [10.16, 10.73]
- **The API was open** -- and it is behind a key when one is
  configured, which is the fix: authentication by default, not by
  configuration. [10.24]
- **The quality budget must measure the DELIVERABLE**, not the number
  of interventions. [10.15]
- **A shipped job can be CHANGED**: the CHANGES area, end to end.
  [10.78, 10.79]
- **A job must never hang because nobody was told**, and a dispatch
  that was LOST must be re-dispatched. [10.80, 10.81]

## v2.2.34 -- v2.2.54 -- 2026-10-21

- **An eval set, a rubric, a runner, and CI.** [W5]
- **The crutch counters become a per-job quality budget**, and a QC
  pool of its own so reviews run in parallel. [W3, W4]
- **A deliverable may not be an unfilled template**: a word list cannot
  see a template, so the check can. [10.38]
- **A truncated response and a half-written file** are both failures,
  not noise. [10.52, 10.53]
- **The brief's contract beats the role card's default.** [10.11]

## v0.2.0 -- v0.8.17 -- 2026-10-12 to 2026-10-17

The first line of releases, before the hardening work above:

- **v0.2.0** (2026-10-12) -- data jobs and the per-company report.
- **v0.3.0** (2026-10-13) -- the production agent loop, with
  reasoning preserved.
- **v0.5.0** (2026-10-14) -- MiniMax-M3 kernel hardening: the
  lazy-model guard, stuck-on-errors, auto-delegate, the force-complete
  barrier and the per-agent wake-up queues.
- **v0.8.0** (2026-10-14) -- the report, and the live test results.
- **v0.8.17** (2026-10-17) -- drop events on terminal-state tasks, so
  the agents stop when the job is delivered.

## The first day -- 2026-10-12

The first commit: an in-house agent runtime with a ReAct loop, a
message bus, state persistence, a meter and a five-provider model
client. Then the control plane, the per-company container with seven
agents, the dashboard, and the end-to-end test that drives those seven
agents through a complete job lifecycle.

---

*This file is maintained by hand. If a release is not listed here, it
is not released: the commit is the release, and the spec is the
story.*
## v2.2.384 -- THE ENDPOINT THE CUSTOMER NAMED IS CALLED BEFORE THE PACKAGE IS DELIVERED -- 2026-12-01

**Nothing in the product ever RAN the deliverable.** Found live on the operator's own
Northwind Labs job (`178ad5f5cb64`), BOTH rounds of it, 2026-12-01, measured on the
deployed v2.2.383 build.

Every reader the kernel had looked at BYTES: is the file a WHOLE file (`complete.py`), can it
be IMPORTED (`importable.py`), does it carry a banned phrase (`drafts.py`). None of them ever
ran the deliverable, so the two packages the customer received were wrong in a way no check
could see -- round 3's `GET /api/quote/AAPL` answered **422** (`no valid quote`), and round
4's deliverable had no `/api/quote/{symbol}` at all and called `await fetch_quotes()` with
no arguments, so the route raised `TypeError` and answered **502**.

The evidence was already inside the job: round 3 ships `tests/test_fetcher.py`, and the
customer's own brief asks for it -- "a test suite (tests/test_fetcher.py) that checks the
fetcher against recorded fixtures". That file asserts the `chart` shape and the shipped
`data/fetcher.py` reads `quoteResponse`, so the crew's own suite would have failed against the
crew's own data layer. The harness never ran it.

- **The rule.** The endpoint the customer named is CALLED, against the delivered files, before
  the package is delivered. The answer is a FACT about the deliverable, in the same way "the
  file imports" is a fact: the kernel runs it and reports what happened. Two readers, and only
  two -- `endpoint.the_endpoints_the_customer_named` (which endpoint did the customer name?)
  and `endpoint.the_endpoint_answers` (does the delivered app answer it?). The kernel never
  invents an endpoint: only the brief and the change requests are read, and only a path the
  customer introduced ("GET /api/quote/AAPL", "the endpoint /api/quote/{symbol}") counts.
- **No opinion is not an answer.** A deliverable with no application, one that cannot be
  loaded, a machine with no network: the reader says "I could not tell" and the piece is NOT
  failed. A check that never ran must never be the reason a good deliverable is refused. The
  call is made in a child process, against the delivered files, and speaks raw ASGI -- the
  kernel does not need FastAPI or starlette installed to check a customer's deliverable.
- **A deliverable that cannot be LOADED is not a deliverable.** This is the narrow taken one
  step further, and it is the round-3 defect: the worker wrote a `data/fetcher.py` whose
  quotes were all backslash-escaped, so the file did not parse, the server that imports it
  could not be loaded, and the customer got that package. So a file of the job's own that
  cannot be imported is a BROKEN deliverable and the worker is told:
  "the deliverable could not be loaded: server/main.py: SyntaxError: unexpected character
  after line continuation character". A THIRD-PARTY package the customer has to install is not
  the job's business -- the customer's environment is not the kernel's -- and it is not
  counted as a problem.
- **The check sits in the hand-over**, next to the other deterministic checks, and it belongs
  to the piece that owns the file the customer named WITH the endpoint -- the piece whose work
  can change the answer. The worker is told exactly what happened: "the customer named
  GET /api/quote/AAPL and the deliverable did not answer it: the endpoint answered 422: ..."
- **The measurement.** Against the live round-4 deliverable, the reader found no endpoint to
  call at all -- the customer's brief named six FILES and not one URL. With the endpoint named
  in the customer's own words, it finds it and the call answers with the three live shapes:
  `the endpoint answered 422: {"detail": {"error": "no valid quote", "symbol": "AAPL"}}`,
  `the deliverable has no endpoint at /api/quote/AAPL (it serves: /api/quotes, /health)`, and
  `the endpoint raised TypeError: fetch_quotes() missing 1 required positional argument:
  'symbols'`.
- **The tests.**
  `agentkernel/tests/test_v2384_the_endpoint_the_customer_named_is_called_before_the_package_is_delivered.py`
  (16 checks). **RED on the old tree: 16 failed, every failure an ASSERTION** -- the module
  did not exist there and every check says so in words. GREEN: 16/16. The kept invariant that
  passes on BOTH trees is the narrow: the live job's brief names six files and NO endpoint,
  and the reader must not invent one.
  [11.56]


## v2.2.385 -- v2.2.386 -- 2026-12-01

**The kernel proved the deliverable was correct and the review could not see it.** Found live on
the operator's own Northwind Labs job (`178ad5f5cb64`), round 3, 2026-12-01, measured on the
deployed v2.2.384 build.

The crew wrote a CORRECT `data/fetcher.py` -- 8,478 bytes, reading Yahoo's answer where Yahoo
puts it (`chart.result[0].meta.regularMarketPrice`) -- and the kernel's own endpoint check called
the delivered files and answered **200 with a real price**. The reviewer REFUSED to rule on it,
for two reasons, and neither was about the file: *"the request carried only 7245 of 16858
characters of data/fetcher.py"*, and *"`_extract_quote` reads from `payload["chart"]["result"][0]
["meta"]`, but requirement Must-have 1 requires nesting under `.get("quoteResponse", {})...`"*.

- **The kernel guessed how many characters a token is.** The review request is trimmed to the
  provider's window before it goes on the wire, and the window used the kernel's own constant --
  `16,384 x 0.85 x 2.0 = 27,852` chars, minus the schema, the overhead, the replay and the
  marker room, leaving **7,245 chars for the file**. The provider had said, in the same session,
  that 120,000 characters were 24,056 tokens -- **5.0 chars a token, not 2.0** -- and it reports
  the token count of every request it takes. The kernel kept its guess, and a guess that is half
  the truth costs half the window: a deliverable of ordinary size could never be reviewed.
- **The reviewer was given TWO contracts.** The revision carries the file's contract (v2.2.383),
  and that contract is the CREW's statement of what the file must be. The requirement that said
  "read `quoteResponse`" was the crew's own note about the bug the customer had just described.
  The reviewer picked it and failed the file for following the CUSTOMER.
- **The rule.** *The reviewer must be able to rule on the deliverable.* Two parts: the room is
  the PROVIDER's room and the ratio is MEASURED, not guessed
  (`context_budget.remember_provider_ratio`, called right after the meter records the provider's
  own token count; the DENSEST text seen wins, because trimming further than necessary still
  fits) -- and the CUSTOMER'S CHANGE IS THE CONTRACT for the file it names, so a requirement that
  names a thing the customer forbade is stale: it is dropped from the requirements, kept under
  `requirements_superseded_by_the_change`, and shown to the reviewer under its own heading with
  the precedence stated. The reader is narrow on purpose: only a QUOTED LITERAL in a NEGATED
  sentence is a forbidden thing, so a path in prose and a file name never are.
- **The measurement.** The room the reviewer has: **7,245 chars for the file before, 49,025
  after** -- the whole 16,858-character file fits with room to spare. The requirements the
  revision carries: the stale `quoteResponse` requirement is set aside as superseded, and the
  requirement the customer did not contradict stays.
- **The tests.**
  `agentkernel/tests/test_v2385_the_reviewer_must_be_able_to_rule_on_the_deliverable.py`
  (7 checks). **RED on the old tree: 6 failed, 1 passed, every failure an ASSERTION** -- 0
  `AttributeError`, 0 `ImportError`, because the checks that need a reader the old tree does not
  have say so in words instead of blowing up on an attribute. GREEN: 7/7. The kept invariant
  that passes on BOTH trees is the narrow: a change that forbids nothing drops nothing, and a
  path in prose is never a forbidden thing.
  [11.57]
**A 200 that carries a number and not the value is not an answer.** Found live on the operator's own
Northwind Labs job (`178ad5f5cb64`), round 3, 2026-12-01, measured on the deployed v2.2.384 build.

v2.2.384 made the kernel CALL the endpoint the customer named, and the answer it looked for afterwards
was "does the body carry a NUMBER?". That is the wrong question, because a body can carry a number and
still not carry the thing the customer asked for:

    {"symbol": "AAPL", "price": null, "previousClose": 351.1}

That answers **200**, it carries a number, and the price -- the thing the customer wrote down -- is
**null**. The harness took it. The customer's own words were precise: *"GET /api/quote/AAPL must
answer 200 with a real price"*. The harness read "200" and "a number" and threw away "a real price".

- **The rule.** *The answer must carry the value the customer named, and it must not be null.*
  `endpoint.the_values_the_customer_named(text)` reads WHAT the answer must carry out of the
  customer's own words, and the endpoint CARRIES it (`Endpoint.values`), so the check knows the
  difference between "a number" and "the price".
- **The narrow.** Only "with a/an/the &lt;value&gt;" counts. A QUOTED LITERAL is masked first, so a
  customer quoting an ERROR ("it answers 422 with \"no valid quote\"") is not naming something the
  answer must carry, and a word that names the SHAPE of the answer ("json", "body", "error") never
  counts. A MISS costs a check that does not run; a FALSE POSITIVE fails a piece for a reason that
  has nothing to do with the work.
- **A key that is NOT there means the deliverable calls the value something else.** A key whose name
  carries the named value ("price", "regularMarketPrice") must hold a number; when there is no such
  key the answer stands on the number it does carry, because the customer asked for a price, not for
  a key called "price".
- **The measurement.** `{"symbol":"AAPL","price":354.0,...}` -> ok=True. `{"symbol":"AAPL","price":
  null,"previousClose":351.1}` -> ok=False, *"the endpoint answered 200 but carried no price"*.
  `{"symbol":"AAPL","last":354.0}` -> ok=True. The middle one is the hole: before this rule it
  answered **ok=True**, because the body carried `previousClose`.
- **The tests.**
  `agentkernel/tests/test_v2386_the_answer_must_carry_the_value_the_customer_named.py`
  (9 checks). **RED on the old tree: 8 failed, 1 passed, every failure an ASSERTION** -- the checks
  that need a reader the old tree does not have say so in words instead of blowing up on an
  attribute, and the check that needs the new argument catches the `TypeError` and turns it into an
  assertion. GREEN: 9/9. The kept invariant that passes on BOTH trees is the narrow: a customer who
  named no value gets the answer they asked for.
  [11.58]


## v2.2.387 -- THE VALUE THE CUSTOMER NAMED MUST BE THERE, NOT A NUMBER -- 2026-12-01

**A 200 with the live price in it was refused.** Found live on the operator's own Northwind Labs job
(`178ad5f5cb64`), round 3, 2026-12-01, measured on the deployed v2.2.386 build.

The crew wrote a CORRECT `data/fetcher.py` (5,595 bytes) that reads Yahoo's answer where Yahoo puts
it. The kernel's own endpoint check called the delivered files and the app answered **200 with a real
price** -- `{"symbol": "AAPL", "price": 354.0, "previousClose": 358.54}` -- and the harness REFUSED
it: *"the customer named GET /api/quote/AAPL and the deliverable did not answer it: the endpoint
answered 200 but carried no symbol"*.

- **Two rules were wrong at once.** *THE TYPE:* v2.2.386 demanded that every value the customer
  named be a NUMBER, but the customer had asked for "a symbol" in an EARLIER change request, and a
  symbol is the string "AAPL" -- so the answer was refused for carrying a symbol where the harness
  wanted a price. *THE ACCUMULATION:* the customer names the same endpoint more than once, in the
  brief and in every change request after it, and everything they said about it counts -- the
  harness kept each request's values with that request and threw the others away, so an old word
  ("symbol") was applied to a new answer ("price").
- **The mistake in both is the same one: THE HARNESS DECIDED WHAT THE CUSTOMER'S WORDS MEAN.** The
  customer asked for a price and for a symbol. The harness decided a symbol has to be a number, and
  that one request's word is the only word that counts.
- **The rule.** *The value the customer named must be THERE, and it must not be null.* Its TYPE is
  the customer's business, not the harness's. `endpoint._a_value_is_there` says "is there
  something?": null is nothing, and a blank string is nothing. And `endpoint._the_values_accumulated`
  gives **one endpoint one list of values** -- everything the customer said the answer must carry
  for it, across every place they said it -- while the FILE stays where the customer put it, because
  the merge is about the values and not about which piece the check belongs to.
- **The hole v2.2.386 closed stays closed.** A null price is still refused, a blank price is still
  refused, and the floor that says "the answer carries a number somewhere" still stands.
- **The measurement.** `{"symbol":"AAPL","price":354.0,"previousClose":358.54}` with the named value
  ("symbol",) -> **ok=True** (v2.2.386: ok=False). `{"symbol":"AAPL","price":null,"previousClose":
  351.1}` with the named value ("price",) -> ok=False, "carried no price". `{"symbol":"AAPL","price":
  "   ",...}` -> ok=False. `{"symbol":"AAPL","price":null}` with no named value -> ok=False, the
  floor.
- **The tests.**
  `agentkernel/tests/test_v2387_the_value_the_customer_named_must_be_there_not_a_number.py`
  (6 checks). **RED on the old tree: 3 failed, 3 passed, every failure an ASSERTION** -- the check
  that needs the new reader says so in words instead of blowing up on an attribute. GREEN: 6/6. The
  three kept invariants that pass on BOTH trees are the ones that must not move: a null price is
  still refused, a blank price is still refused, and a body with no number in it is still not an
  answer.
  [11.59]

## v2.2.388 -- A CHANGE REQUEST IS A NEW ATTEMPT, AND A SPENT COUNTER MUST NOT MAKE A JOB MUTE -- 2026-12-01

**A live job could not ship and could not be asked about.** Found live on the operator's own Northwind Labs job
(`178ad5f5cb64`), round 3, 2026-12-01, measured on the deployed v2.2.387 build.

The kernel asked the COO to re-plan three times ("ask 1 of 3" at 09:51:58, "ask 2 of 3" at 09:57:00, "ask 3 of 3"
at 10:02:02), the cap failed the job with the truth in a note, and the customer asked for a change. The job came
back to life -- and the NEXT failure of a piece produced NO ask at all. The job was alive and mute: it could not
ship and it could not be asked about.

- **THE COUNTER BELONGS TO THE ATTEMPT, AND A CHANGE REQUEST IS AN ATTEMPT.** `changes.open_change_request` now
  calls `bus._start_a_new_attempt` -- the same reset the customer's resume does -- so the re-plan asks of the new
  attempt are counted from zero again, and the give-up marker is cleared with them.
- **A SPENT COUNTER MUST NOT MAKE A LIVE JOB MUTE.** A job that is ALIVE, QUIET and still owes a failed piece now
  ENDS IN A STATE, with the truth in a note, instead of sitting there for ever. The give-up happens ONCE per
  attempt (`bus._replan_give_up`), because the cap ends a job once -- the v2.2.290 invariant still holds. The ask
  and the giving-up now share ONE reader of "still working" (`bus._the_pieces_still_working`).
- **THE MARKERS ARE WORDS.** `changes.the_terms_the_customer_forbids` used to look for its negation markers as
  SUBSTRINGS, so "nothing" contained "not" and the customer's own words -- *"Reading chart.result[0].regularMarketPrice
  finds nothing, because the number is one level deeper, under the "meta" key"* -- were read as a NEGATION.
  "meta" was marked as a thing the customer forbids: the key the customer was telling the crew to USE became a
  key the crew must not use. The markers are matched on word boundaries now, and the list of markers is still ONE
  list.
- **The tests.**
  `agentkernel/tests/test_v2388_a_change_request_is_a_new_attempt.py` (13 checks). **RED on the old tree: 6 failed,
  7 passed, every failure an ASSERTION** -- zero attribute errors, zero import errors. GREEN: 13/13. The kept
  invariants that pass on BOTH trees are the ones that must not move: a job with nothing failed is left alone, a
  job with a worker still writing is left alone, a real negation is still a negation, and a path in prose is
  still not a forbidden thing.
  [11.60]

## v2.2.389 -- THE ANSWER MUST FIT, AND A WRITE THAT CHANGES NOTHING IS NOT WORK -- 2026-12-01

**The room the provider leaves behind is a room the kernel already knows
about.**

Found live on the operator's own Northwind Labs job (company
`178ad5f5cb64`, job `48f3ba8f`), round 3, measured on the deployed
v2.2.387 build on 2026-12-01. The Engineer's answer was cut off after
**8,847 tokens of reasoning** and never reached the call; the answer
that came next wrote the file byte for byte as it already was; the
hand-over was refused; the file's rework was ENDED; and the crutch
shipped the broken file to the customer.

- The kernel REMEMBERS what a model spends on reasoning
  (`context_budget.provider_reasoning_tokens`) and never READ it -- so
  the ladder of sacrifices always started at step 0, the FULL reasoning
  room, on every turn of every job. The ladder now starts where the
  provider left it: a provider that has been SEEN to reason is asked
  for NO reasoning from the FIRST answer, because the reasoning is paid
  out of the same room as the answer. The seed lives in
  `Agent.__post_init__`, so the ladder exists from the moment the agent
  does, and it only ever goes up.
- A WRITE THAT CHANGES NOTHING is now refused AT THE WRITE, where the
  worker can still be told what to do. When the file on disk is the
  version the QC REJECTED and the content says the same thing as the
  bytes already there, the write is refused with the reason in the note
  -- and the file does not move, so the rejected bytes keep holding the
  job and the crutch cannot ship them. The rule is narrow on purpose: a
  write of DIFFERENT bytes to the same file is real work, and it still
  lands.
- RED on the old tree: 2 failed, 3 passed, every failure an ASSERTION
  (zero attribute errors, zero import errors). GREEN: 5/5.
  [11.61]

## The report -- v2.2.389 -- 2026-12-02

**Two rounds of the operator's own Northwind Labs job, both shipped
broken, and what the fix was worth.**

The long story is [11.62](docs/specs/mvp-hardening.md). The short one:

- **v2.2.389 shipped** (`66addae`): the room ladder starts where the
  provider left it, and a write that changes NOTHING is refused at the
  write. CI green end to end (kernel 3085 passed / 6 skipped / 46
  subtests, control-plane 474, company 39, evals 41/41 + 137, dashboard
  212, deploy manifest 67 files, backup 27, ops 40, measurement 27),
  built in 70 s, deployed, and verified inside the container with zero
  problems.
- **Round 3 now answers with a REAL price.** The crew rewrote
  `data/fetcher.py` (3,837 bytes, a genuinely new file), and the
  container measured `GET /api/quote/AAPL` -> 200 with
  `{"symbol":"AAPL","price":351.19,"previousClose":354.0}` against
  Yahoo's live `price=351.19 previousClose=354.0` -- an exact match.
- **Round 4's data layer is done and PASSED.** It calls the chart
  endpoint only, reads `chart.result[0].meta.regularMarketPrice` and
  `.chartPreviousClose`, and returns one entry per symbol carrying
  `"symbol"`, `"price"` and `"previousClose"`. Its server change
  request fired the moment the job shipped.
- **The gap this measurement found, and did not close:** the remembered
  reasoning cost lives in PROCESS memory, so a deploy resets the ladder's
  seed and the first answer of every job spends the reasoning room
  again. The ladder recovers on its own -- the round-3 revision was cut
  off once and handed the file over twenty seconds later -- but the
  seed does not survive a restart, and it should.

## v2.2.390 -- ZERO HUMAN IN THE LOOP EVER: NO BUTTON, NO ENDPOINT, NO PARK -- 2026-12-01

**The decider is the CEO. The CEO may not hand the job to a person, and
the product offers no button for one.**

The customer ruled on this in v2.2.244: "all jobs and decisions are to be
fully automated and decisions made by the bots", "ZERO HUMAN IN THE LOOP
EVER", "even though he is the decider he does not get to stop the
completion of the project, that is the ultimate goal, to deliver a
complete and working project, nothing else matters more than that".

The kernel obeyed -- it stopped parking jobs for a person. But the loop
still had a human in it, in three places, and both of the operator's own
Northwind Labs rounds walked straight into the first one: BOTH rounds
ended in `awaiting_user_approval` on 2026-12-01, and both sat there until
a person carried them on by hand.

- **THE CEO MAY NOT PARK A JOB.** `awaiting_user_approval` is out of
  `MODEL_SETTABLE_STATES`, whose four outcomes are now exactly
  `delivered`, `declined`, `failed`, `retired`. The tool no longer offers
  the park, and a model that names it anyway is refused with
  `refused: parked_for_a_human` -- and the refusal NAMES the four
  outcomes, because a refusal that names the way out ends the turn and
  one that only says "no" costs another one. The count is a STATISTIC
  (`parked_for_a_human`): the kernel caught it before the customer did.
- **NO PATH FROM THE KERNEL TO A PARKED JOB.** The branch that parked
  the task and woke the decider is gone from `_update_task`. Dead code
  that asks a human to decide is the thing this release removes.
- **NO BUTTON.** "Approve & ship" and the `needsRelease` reader are gone
  from the threads view -- in EVERY state, not only a parked one.
- **NO ENDPOINT.** `POST /api/v2/threads/{id}/release` is gone from the
  control plane and `releaseThread` is gone from the API client: hiding a
  button and leaving the door open is the same product twice.
- **NO CARD MAY HOLD A DELIVERABLE FOR A PERSON.** The Report Writer's
  card no longer says `approval: human_before_delivery`, and the prompt
  no longer says "held for human approval".

A job that IS parked -- an old record, or the operator's own manual write
-- is judged like any other job: the auto-deliver watchdog ships it if
its deliverable is ready (v2.2.244). Nothing waits for a person.

- **The tests.** `agentkernel/tests/test_v2390_no_human_in_the_loop_ever.py`
  (8 checks). **RED on the old tree: 7 failed, 1 passed, every failure an
  ASSERTION** -- zero attribute errors, zero import errors. GREEN: 8/8. The
  rewritten `control-plane/tests/test_release_endpoint.py` asserts the endpoint
  is GONE (404, the job did not move, the route is not even registered) --
  RED on the old tree: 2 failed, 1 passed, every failure an assertion -- and
  the rewritten `dashboard/tests/v2-parked-state.test.ts` asserts there is no
  Release button in any state and that the API client cannot release a job by
  hand -- RED on the old tree: 3 assertions, 0 errors. The tests that encoded
  the OLD contract were rewritten too: `test_phase_ownership.py`,
  `test_task_context.py` and `test_v2360_the_call_changes_the_task_it_names.py`.
  [11.63]

## The report -- v2.2.390 -- 2026-12-01

**Both rounds are proven, and the button is gone.**

The report of v2.2.389 said what was still unfinished. Here is what
happened next, measured on the packages the customer downloads.

- **BOTH ROUNDS ANSWER WITH THE LIVE PRICE.** Round 3's `deliverable.zip`
  (53,258 bytes), extracted clean and started with `uvicorn
  server.main:app`, answers `GET /api/quote/AAPL` with **200** and
  `{"symbol":"AAPL","price":351.19,"previousClose":354.0}` -- an exact
  match to Yahoo at that minute. Round 4's package (18,665 bytes) answers
  the same route with 200, the same price, and
  `"source":"yahoo_finance_live"`. Both jobs are `delivered`.
- **TWO DEFECTS MEASURED, NOT GUESSED.** Yahoo answers **429** to a
  browser User-Agent and **200** to a plain one -- same URL, same minute
  -- and the data layer's `USER_AGENT = "NorthwindDashboard/1.0"` is the
  one-line fix. And `httpx.Response` has no `.ok` (that is `requests`),
  so the fetcher's failure branch raised an `AttributeError` that the
  server reported as a 502 "No quote available for AAPL".
- **THE CUSTOMER'S OWN SUITE, RUN FOR REAL: 7 passed, 6 failed.** The
  harness had never run it -- which is how a QC passed a suite that fails.
  Three of the six are in the suite itself (it patches
  `urllib_request.urlopen` when the code uses `urllib.request.urlopen`,
  it patches `fetch_quote` when the server has `fetch_quotes`, and one
  check forbids a word its own file contains). The fourth is a real
  defect in the deliverable: the page fetched
  `const ENDPOINT = "../server/main.py"` -- the server's SOURCE FILE
  instead of a route -- so the dashboard could not work at all.
- **ZERO HUMAN IN THE LOOP EVER (v2.2.390).** The "Approve & ship"
  button is gone, the `POST /api/v2/threads/{id}/release` endpoint is
  gone, the API client cannot release a job by hand, and the CEO may not
  park a job for a person: `awaiting_user_approval` is out of
  `MODEL_SETTABLE_STATES` and a model that names it is refused with
  `refused: parked_for_a_human`, naming the four outcomes it MAY set.
  Verified in the deployed container: **PROBLEMS: 0**, and the live
  control plane answers **404** for the release route with the operator's
  key sent.
- **WHAT IS STILL OPEN.** The harness does not run the customer's suite
  (the most expensive item: every other defect here is one a test would
  have found). The packer still ships `_cur/`, `_test_full.txt`,
  `.revisions/` and `__pycache__/` beside the six files the brief names
  (round 4's package is clean, so the packer is the cause). The
  change-request panel lists the raw snapshot. The remembered reasoning
  cost does not survive a restart. The auto-deliver crutch's own gate
  still ships a job with a failed piece.
  [11.62.6]


## v2.2.391 -- THE HISTORY GIVES WAY, NOT THE FILE UNDER REVIEW -- 2026-12-01

**The product was run on its own and it failed: the reviewer was asked
to judge a file that was not in the request.** This release is the cause
and the fix.

The customer's own brief was run again from scratch -- same company,
same quality bar, no change request, no hint, no rescue -- on the
deployed v2.2.390 build. The ladder climbed itself (submitted, quoting,
coo_assigned, in_progress, qc_review), thirteen pieces came and went
(four passed, eight superseded, one failed), and the job reached
**`failed` at 1560 seconds**. The package it would have shipped answers
`GET /api/quote/AAPL` with **404**.

- **THE REVIEWER'S OWN WORDS.** "Cannot review: the CSS file content
  for jobs/0fafa94f/.../frontend/styles.css was not included in this
  review request. The message body contained only the assignment text,
  no deliverable_content field, so there is nothing to judge against
  the brief." It said that three times; the refusal cap fired; the piece
  failed; the job died. **The same message appeared 28 times on round 3
  and 7 times on round 4.**
- **THE CAUSE WAS ONE LINE OF ARITHMETIC.** The room left for the file
  under review was the window MINUS the reviewer's own history
  (`room = limit - _history_chars(others) - overhead - 400`), so the room
  for the file was whatever the history did not use. Reproduced: a
  160,144-char history against a 120,000 window collapsed the whole
  review request to **440 characters**, and the file arrived as **"0 of
  7712 characters"** -- the kernel cut a file it was holding, because the
  history was counted first.
- **THE RULE: THE HISTORY GIVES WAY, NOT THE FILE UNDER REVIEW.** The
  history is context; the file under review is the job. The file's room
  is taken first, and the history is compacted by the kernel's OWN
  `_compact_history` -- one mechanism, one rule -- until the file fits
  whole. The room is then recomputed against the compacted history, so
  the request still fits the provider's window: a request that does not
  fit is refused by the provider.
- **A FILE TOO BIG FOR THE WINDOW STILL ARRIVES AS A MARKED FRAGMENT**
  ("CUT BY THE KERNEL"). The kernel may not hand the reviewer a whole
  file that does not fit, and it may not hand it a file it cannot judge
  without saying so. That invariant was kept.
- **RED ON THE OLD TREE, ON ASSERTIONS.** The new test
  (`test_v2391_the_file_under_review_is_never_starved.py`, five checks)
  was run against v2.2.390 with the source edit stashed: **2 failed, 3
  passed, 2 assertion failures, 0 errors.** The failures say what the
  defect was -- the file did not arrive, and the request was 160,440
  characters against a 120,000 window.
- **WHAT THIS DOES NOT FIX.** The harness still does not run the
  customer's own suite, so a review that is now POSSIBLE is still not
  necessarily a GOOD one; the packer still ships the job folder's
  litter; and the reviewer now receives a shorter history, which is the
  deliberate trade -- the file is the job, the history is context.
  [11.64]


## v2.2.392 -- EVERY JOB ALWAYS SHOWS -- 2026-12-05

**A job was running and the interface could not show it. The
operator's rule, in their own words: "when creating any job it should
always show".**

`POST /api/companies/{company_id}/jobs` handed a job straight to a
company and created NO v2 thread. The dashboard reads THREADS, so the
job ran, billed and wrote files while it was invisible. Live proof --
the operator's own Northwind Labs company: job `d88ffaf4` was submitted
through the product's own API, answered **200** with a task id, and
started work; the operator looked for it in the interface and it was not
there. The job was not broken, it was INVISIBLE -- which is worse,
because there was nothing wrong to report. The two surfaces had
drifted: `thread_dispatch` (thread -> company) wrote the binding, and
the direct company-jobs path wrote nothing.

- **THE RULE: THE THREAD IS OPENED BEFORE THE JOB IS HANDED OVER, AND
  THE JOB'S ID IS BOUND TO IT THE MOMENT THE COMPANY ANSWERS.** That
  order is the invariant: a job can never exist without a thread to
  show it, and a hand-over that fails leaves no live thread behind -- a
  thread with no job is the same lie in the other direction. The binding
  mirrors `thread_dispatch` exactly, so there is still one shape of the
  record: `assigned_bots` carries the ONE `legacy:<company_id>` marker
  and `legacy_job_id` names the job. The state is left at `open` for
  the poller to move. The answer now carries `thread_id`.
- **A FAILED HAND-OVER ABANDONS THE THREAD RATHER THAN DELETING IT.**
  The failure is a thing that happened, and a product that forgets it
  cannot be asked what went wrong. What must not survive is a thread
  that still reads as a job.
- **RED ON THE OLD TREE, ON ASSERTIONS.** The new test
  (`test_v2392_every_job_shows.py`, six checks against the real
  endpoint, the real database and a real HTTP server standing in for the
  runtime) was run against v2.2.391 with the source edit stashed:
  **4 failed, 2 passed, 4 assertion failures, 0 errors.** The failures
  say what was missing -- *the job was created and no thread was opened
  for it: the interface reads threads, so this job cannot be shown*.
- **THE TEST'S OWN DEFECT, CAUGHT.** The first RED run reported 3
  assertions and **1 other error**: a check read `.brief` off a row that
  did not exist on the old tree and raised `AttributeError` -- a failure
  that says "the test could not look", not "the behaviour is wrong". It
  now asserts the row exists first. A regression test that fails on an
  error rather than an assertion has not yet said what is missing.
- **WHAT THIS DOES NOT FIX.** Jobs created before this release still
  have no thread and will not appear in the job list; nothing backfills
  them. And the interface still only reads threads: the fix makes the
  JOB's path honest, it does not make the list complete.
  [11.65]



## v2.2.393 -- THE NOTES NAME THE FILE -- 2026-12-05

**The CEO asked for the right thing, the COO obeyed it three times, and
the kernel threw the plan away every time.**

The operator's Northwind Labs job `345e8da2` -- the stock dashboard on the
local Qwen4-35B -- reached `qc_review` with five of seven pieces passed and
two failed by the reviewer: `frontend/index.html` (the markup does not
match the class names the sibling stylesheet defines) and
`packaging/build.py` (the manifest omits the generated `requirements.txt`
and `README.md`, and the return line carries a dead `if False`). Both
failures are real. The Integrator depends on both, so the job could not
finish. The CEO asked the COO for one replacement piece per failed piece,
the COO submitted that plan three times (12:29, 12:30, 12:41), and every
time the kernel dropped BOTH items with the same sentence: *the file is
whole on disk and nobody has asked for it to change, so it owes no work*.
The stall watchdog re-asked three times, then gave up and ended the job in
a state -- its own cap, working as designed.

- **THE RULE: A FILE NAMED WITHOUT ITS FOLDER IS STILL NAMED.**
  `notes_are_about_this_file` looks for the piece's own file among the
  PATH-LIKE mentions in the notes -- a folder and an extension, because
  that is what its regex matches. The QC wrote about `frontend/index.html`
  by its BARE name, six times, and the only path-like mention in those
  1,592 characters was `frontend/styles.css`. So the reader answered
  `False`, `file_owes_work` answered "owes no work", and a live rejection
  -- the file on disk is still the rejected bytes, `67e11949` against
  `67e11949` -- was read as a verdict about somebody else's file. The bare
  name of the piece's own file now counts as naming it, looked for in what
  is left of the notes once the path-like mentions are taken out, so
  `other-styles.css` is never read as `styles.css`. Notes that name only
  ANOTHER file are still not this piece's notes: v2.2.332 is kept whole.
- **THE SECOND RULE WAS MEASURED AND REVERTED.** `packaging/build.py` was
  rejected on `ae947be0`; the bytes on disk are now `445c5290` and no
  verdict exists for them. A first version of this release made the
  planner keep that work, and **the full suite refused it** on one test:
  `test_a_rejection_of_bytes_that_are_gone_owes_no_work` -- *the file has
  been rewritten since the reviewer ruled on it, so the rejection is
  history*. That rule is deliberate, and its own live proof is a job where
  the worker did exactly what the reviewer asked for, the file moved, and
  the gate would otherwise have held the job for ever with six correct
  files on disk. **There is no measured difference between "rewritten
  correctly" and "rewritten and never judged"** -- both are a failed piece,
  rejected for its own file, whose bytes have moved -- so reversing the
  default for every such case is not supported by the measurement. The
  rule was removed rather than kept, and the test that pins v2.2.337 was
  not touched. The new test now PINS v2.2.337's answer for moved bytes, so
  the next reader sees what the kernel actually does.
- **RED ON THE OLD TREE, ON ASSERTIONS.** The new test (seven checks,
  written through the two functions that exist on both trees so the RED
  run cannot fail on an import) was run against v2.2.392 with the source
  edit stashed: **1 failed, 6 passed, 1 assertion failure, 0 errors.** The
  failure says what was missing -- *the QC's notes name index.html six
  times and the reader said they are about another file*.
- **THE CAP IS NOT PINNED HERE.** An earlier draft asserted that an
  exhausted file owes nothing through `file_owes_work` and failed on the
  new tree: that reader does not consult the cap, because the planner asks
  `exhausted_files_for_a_job` separately. The check was removed rather
  than bent to fit.
- **WHAT THIS DOES NOT FIX.** `packaging/build.py` still owes nothing --
  its bytes moved after the rejection and no verdict exists for them, and
  v2.2.337's answer stands, so the job may still be blocked on that piece.
  The failed `index.html` piece still owes its rework: this release lets
  the plan carry it, it does not do the work. And the job is not re-run --
  it stays `345e8da2` with its five passed pieces.
  [11.66]



## v2.2.394 -- A CHANGE REQUEST NAMES ONE FILE, OR IT IS REFUSED -- 2026-12-05

**The customer asked for two files to be fixed, the kernel picked a third,
and the package shipped with both defects still in it.**

The operator's Northwind Labs job `345e8da2` -- the stock dashboard on the
local Qwen4-35B -- delivered a package that does not run: `pytest tests/`
gave 5 failed / 2 passed, and `python packaging/build.py` exited 1 with
`TypeError: 'datetime.datetime' object is not subscriptable`. The operator
sent one change request naming all of it. The kernel answered `200`, opened
version 2, and dispatched a revision -- onto the wrong file.

`_named_target_file` answers "which file is this change about?" with the
declared file whose name appears EARLIEST in the customer's words. The
request said `frontend/index.html` was already correct and then asked for
`tests/test_fetcher.py` and `packaging/build.py`, so the earliest name was
the one file the customer had ruled out. The revision's brief read *"The
customer asked for a change in index.html. THAT is the file you write"*, and
listed both broken files under *"Do NOT rewrite them"*. Four minutes of model
time, a QC pass, a delivered version -- with both defects intact, and the
customer told the change had been made.

The same job's next three requests each named ONE file through `target`.
Every one landed correctly, and the deliverable was repaired across three
versions: v3 5 passed / 2 failed, v4 `build.py` exit 0, v5 **7 passed**.

- **THE RULE: THE KERNEL DOES NOT GUESS WHICH FILE A CHANGE IS IN.** A
  revision changes ONE file and its brief forbids the worker from touching
  any other, so when the customer's words leave more than one candidate and
  no `target` was given there is no honest answer. `the_files_the_customer_names`
  lists every declared file the words name; `the_files_the_customer_protects`
  finds the ones named inside a sentence that protects them ("must stay
  exactly as they are", "do not change", "already correct"); the candidates
  are the named files that are not protected, and a request whose candidates
  are not exactly one is REFUSED. `_named_target_file` is not changed.
- **A NAME IS A NAME, NOT A SUBSTRING.** The new reader matches on word
  boundaries, so a declared `data/fetcher.py` is not "named" by a sentence
  about `tests/test_fetcher.py`. Without that, a request naming exactly one
  file would have been refused.
- **A FILE NAME IS NOT A FULL STOP.** The protection reader splits sentences
  at punctuation FOLLOWED BY SPACE. Splitting on the punctuation alone cuts
  `styles.css` and `.hero-media` in half, and a splitter that does that never
  finds the name in the sentence that protects it.
- **THE PRODUCT'S OWN SHAPE STILL WORKS.** "In styles.css ... every line of
  index.html and every line of app.js must stay exactly as they are" names
  three files and has one answer, because two are protected. It still
  resolves to `styles.css`. So do a one-file request, a request that names
  no file, and any request carrying an explicit `target`.
- **A REFUSAL CHANGES NOTHING.** The refusal returns before a subtask is
  created or anything is dispatched, becomes **HTTP 409** with the kernel's
  own words, and does not move the version. It names every file the words
  named and says how to proceed: one request per file, with `target`.
- **RED ON THE OLD TREE, ON ASSERTIONS.** The new test (11 checks, reaching
  the new readers through `getattr` so the old tree answers wrongly instead
  of failing to import) was run against v2.2.393 with the source edit
  stashed: **8 failed, 3 passed, 8 assertion failures, 0 errors.** One of
  the eight is the harm itself -- on the old tree the misrouted request moved
  the version from 1 to 2.
- **CI.** One run, all green: kernel **3117 passed, 6 skipped, 46 subtests**
  (342.05 s); control-plane 475; company 39 + 8; evals 41/41 at 1.000;
  scorer 137 + 47; dashboard 212, 0 failures; manifest 67, `MANIFEST OK`;
  backup 27; ops 40; measurement 27.
- **WHAT THIS DOES NOT FIX.** Two further defects were measured on the same
  job and are not addressed here. **QC never runs the deliverable's own
  tests**: a fetcher and a test suite that disagreed both passed QC and
  shipped, and the first defect masked the third -- QC's allowlist is
  `{"qc_verdict", "send_message", "update_task"}` and `pytest` is not in
  either image, so this is a change of kind, not a patch. **An unjudged
  rewrite ships**: `qc_judged_file_hash` records the bytes the reviewer was
  SHOWN and the verdict adopts it without checking they are still on disk,
  and for a PASSED piece nothing re-reads the hash at ship time -- but the
  obvious fix is pinned against by v2.2.352, whose test deliberately rewrites
  the file before the verdict and asserts the verdict records the SHOWN
  hash. The narrower fix is a re-judge path and it has not been measured.
  [11.67]
