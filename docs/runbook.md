# The agent-corp runbook

How to run the thing, back it up, restore it, read it, and debug it.

Everything here is a command you can paste. If a step here is wrong,
the runbook is wrong -- fix it in the same commit as the thing it
describes.

---

## 1. Start and stop

The stack is three services: the control plane, the dashboard and (on
demand) a company container per job.

```bash
docker compose up -d              # start everything
docker compose ps                 # what is up
docker compose logs -f control-plane
docker compose logs -f dashboard
docker compose stop               # stop, keep the data
docker compose down               # stop and remove the containers
docker compose down -v            # stop and DELETE THE DATA VOLUME
```

**`docker compose down -v` deletes the control plane's data volume.**
That is the database, every company's workspace, and `master.key`. Take
a backup first (section 2), or do not type the `-v`.

The dashboard is at <http://localhost:8080>. The control plane is NOT
published: it is only reachable from the dashboard's own network.

### Exposing the dashboard on a network

The published bind address is `BIND_ADDR` and it defaults to the
loopback:

```bash
BIND_ADDR=0.0.0.0 docker compose up -d
```

Before you do that, read [`../SECURITY.md`](../SECURITY.md). In short:
set an API key in `config/secrets.env` and put a certificate in
`config/tls`, or you have published an unauthenticated API over plain
HTTP.

### TLS

Put the certificate and the key in `config/tls` on the host:

```
config/tls/server.crt      # or fullchain.pem
config/tls/server.key      # or privkey.pem
```

Any of these three pairs is accepted, in this order:
`server.crt` + `server.key`, `fullchain.pem` + `privkey.pem`,
`cert.pem` + `key.pem`.

Then restart the dashboard:

```bash
docker compose restart dashboard
docker compose logs dashboard | grep -E "HTTPS|plain HTTP"
```

With a certificate the dashboard serves HTTPS on
`https://localhost:8443` (the container listens on 443; the host port
is `TLS_PORT`, 8443 by default) and plain HTTP redirects to it with a
308, which keeps a POST a POST. **With no certificate the dashboard
serves plain HTTP exactly as before** -- the HTTPS block is taken out
of the nginx config at start, because nginx refuses to start on a
certificate that is not there.

---

## 2. Back up

The control plane's data lives in the docker volume
`control-plane-data`, mounted at `/data` in the
`agent-corp-control-plane` container. It holds the SQLite database,
`master.key` (the Fernet key that decrypts every stored provider key)
and every company's workspace.

```bash
python scripts/backup_volume.py
```

That writes `backups/control-plane-YYYYmmdd-HHMMSS.tar.gz` and prints
what it verified. The `backups/` directory ignores ITSELF (it carries
its own `.gitignore`): an archive holds `master.key`, and a backup is
not source. A worked example:

```
backing up: agent-corp-control-plane:/data

archive      : backups/control-plane-20261023-221500.tar.gz
size         : 184,233,904 bytes
sha256       : 9f2c1d...
members      : 1487
database     : present (integrity ok)
master.key   : present (44 bytes, a valid Fernet key)
company dirs : 3

VERIFIED: the archive was re-read and it holds an intact database and the master key.
BACKUP: backups/control-plane-20261023-221500.tar.gz (184,233,904 bytes)
```

To check a backup you already have:

```bash
python scripts/backup_volume.py --verify backups/control-plane-20261023-221500.tar.gz
```

The archive is built inside the container (the control plane is not
published, so a host-side script cannot read `/data`), written under a
temporary name and moved onto the target with one rename, and then
verified: the archive is re-read, hashed, the database is extracted and
put through SQLite's integrity check, and the master key is checked for
being a real Fernet key. **A backup that was not verified is not a
backup**, and the script exits non-zero if it cannot verify what it
wrote.

Back up to somewhere else as well. The archive holds `master.key`:
keep it as private as the key itself.

On a control plane that has never been given a provider key there is
no `master.key` yet, and the backup says so and fails. That is the
safe answer; if you know the volume is genuinely empty, say so:

```bash
python scripts/backup_volume.py --allow-missing-key
```

---

## 3. Restore

**A restore is a dry run until you say so.**

```bash
python scripts/restore_volume.py --archive backups/control-plane-20261023-221500.tar.gz
```

```
archive : backups/control-plane-20261023-221500.tar.gz
sha256  : 9f2c1d...
members : 1487
database: present
key     : present
target  : agent-corp-control-plane:/data
there   : 0 of the files are already there

DRY RUN: nothing was changed.
Re-run with --apply to restore.
```

`there` counts the files in the archive that are ALREADY in the data
directory. If it is not 0, the restore will refuse to overwrite them
without `--force` -- which is the point.

To actually restore:

```bash
docker compose stop control-plane
python scripts/restore_volume.py --archive backups/control-plane-20261023-221500.tar.gz --apply
docker compose start control-plane
```

The restore refuses to overwrite data that is already there (pass
`--force` if you mean it) and refuses to restore into a RUNNING
control plane, because the database is open while it runs. After the
restore it verifies that the database opens and that the master key is
the one from the archive.

To restore into a directory on this machine (not the live volume):

```bash
python scripts/restore_volume.py --archive backups/....tar.gz --host /tmp/restore --apply
```

---

## 4. Read the job list

In the browser: the dashboard's job list, at
<http://localhost:8080>. The jobs are the threads; a job shows its
state, its crew and its deliverable.

From a shell, through the API the dashboard itself uses (the key is
optional when none is configured):

```bash
curl -s http://localhost:8080/api/v2/threads | python -m json.tool
curl -s http://localhost:8080/api/v2/threads/<thread-id>/live | python -m json.tool
curl -s http://localhost:8080/api/v2/threads/<thread-id>/activity | python -m json.tool
```

The states that mean the job finished are `done` (the task was
delivered or retired) and the states that mean it finished badly are
`failed` (the task failed or was declined) and `lost` (the company it
was bound to is gone). `awaiting_user` means the job is PARKED for the
operator -- that is the release button, not a hang. Everything else is
in flight.

`scripts/show_thread_states.py` prints the same thing for the recent
threads, and `scripts/check_jobs.py` prints the state of the tracked
verification jobs.

---

## 5. Debug a stuck job

A job that is not moving is one of three things: nobody is working on
it, somebody is working on it and is stuck, or it is waiting for
something that will never arrive.

**1. What state is it in?**

```bash
curl -s http://localhost:8080/api/v2/threads/<thread-id>/live
```

**2. What is the agent doing?** The company's own stdout log is the
record. It lives in the company's data volume as `container.log`, and
the path depends on the deployment, so ASK the volume where it is:

```bash
docker exec agent-corp-control-plane find /data -name container.log
docker exec agent-corp-control-plane tail -c 3000000 <the path it found>
```

The log is large (it was 217 MB for ~250 jobs), so take the tail.

`scripts/task_log.py <task-id>`, `scripts/company_log_window.py <start>
<end>` and `scripts/show_meter.py` do the same thing faster, but they
are written for ONE live company: their paths are hardcoded to the
company they were written against. On another deployment, use the
commands above.

**3. What is in the job folder?**

```bash
docker exec agent-corp-control-plane find /data -type d -name jobs
docker exec agent-corp-control-plane ls -la <the job folder>
```

The ONE job folder is `<data root>/companies/<company id>/workspace/jobs/<task id>`, and
nothing outside it is a deliverable.

**4. Is it spending money?**

```bash
docker exec agent-corp-control-plane find /data -name meter.json
```

The meter says the model, the call count, the tokens and the last call
time. A job that has not called a model in minutes is not working.
`scripts/show_meter.py` prints the same thing for the live company it
was written against.

**5. Is it waiting on a barrier?** A turn that waits for a role this
company does not staff waits forever. The log says
`turn stopped: waiting for <role>`; if nobody is subscribed to that
role, that is the answer.

**6. Has it been re-asked too many times?** The stall watchdog re-asks
a stuck worker a bounded number of times and then gives up. The log
says so. `AGENT_STALL_SECONDS` moves the threshold.

**7. Is the model reachable?** See section 7.

---

## 6. The environment knobs

| Knob | Default | What it means |
| --- | --- | --- |
| `AGENT_CORP_DATA` | `/data` in the container | Where the control plane's data lives: the database, `master.key`, the company workspaces. The master key is `$AGENT_CORP_DATA/master.key`. |
| `AGENT_CORP_API_KEY_FILE` | unset | A FILE holding the control plane's API key. The better way to pass one: the key is not in the process environment, and the dashboard reads the same file. With neither this nor `AGENT_CORP_API_KEY` set, **the API is open** -- deliberate for a laptop, and the first thing to fix before exposing a port. |
| `AGENT_CALL_TIMEOUT` | `420` seconds | The cap on ONE model call, per attempt. Four attempts are allowed (`AGENT_CALL_RETRIES`). |
| `AGENT_TURN_MODEL_BUDGET` | `900` seconds | The cap on the TOTAL model time ONE turn may spend, across every attempt and every retry. A long job may use many turns; this bounds one of them. |
| `AGENT_STALL_SECONDS` | the turn budget + 180 | How long a worker may be silent before the watchdog re-asks it. |
| `AGENT_VIDEO_TIMEOUT` | `300` seconds | How long `video_generate` waits for an asynchronous video render. |

The two model-time knobs are related and easy to confuse:
`AGENT_CALL_TIMEOUT` is one call, `AGENT_TURN_MODEL_BUDGET` is one
turn. A turn that keeps retrying can hit the turn budget long before it
hits any per-call timeout.

---

## 7. Is the provider ready?

The provider surface of THIS deployment -- which providers are in the
catalog, which have a platform key in this process, how many companies
are configured for them, which of those have a key, and which models
they run:

```bash
curl -s http://localhost:8080/api/v2/providers | python -m json.tool
```

It never fails: a database that cannot be read is a provider with no
companies, not a 500. An operator asking "is anything live here?" must
get an answer.

The dashboard's provider panel shows the same thing.

**A provider that is configured but has no key** is the usual reason a
company cannot run: the key lives in `config/secrets.env` (the ONE
secrets file, mounted read-only into both the control plane and the
dashboard), and the control plane reads it on boot. After editing it,
restart the control plane:

```bash
docker compose restart control-plane
```

---

## 8. The checks

```bash
python scripts/ci_run.py
```

The whole pipeline: the kernel suite, the control-plane suite, the
company suite, the eval set in fixture mode, the eval scorer tests, the
dashboard tests, the deploy manifest check, the backup/restore self
test and the ops self test. No API key, no network, no container.

The backup/restore self test can also be run on its own, and it never
touches the live `/data`:

```bash
python scripts/backup_self_test.py
```
