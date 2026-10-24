# Changelog

The releases of agent-corp, newest first.

Every version below is a commit in this repository. The bracketed
number is the section of [`docs/specs/mvp-hardening.md`](docs/specs/mvp-hardening.md)
that tells the story of that release: the defect that caused it, the
fix, and the measurement that closed it. That spec is the long form;
this file is the index.

The version number counts **deliveries** (v2.2.100): a change that
ships nothing new is a fix, not a version.

## Unreleased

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
