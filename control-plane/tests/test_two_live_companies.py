"""Two LIVE companies on ONE control plane -- the isolation test.

The claim this file proves
--------------------------
"Two companies can run against one control plane."

Until now that claim was proved by ``agentkernel/tests/test_e2e_10_company.py``,
which is IN-PROCESS and MOCKED: it drives ten company kernels inside one
Python process and never touches the control plane's HTTP API, its SQLite
registry, its volume layout, its key vault or its job forwarding. It
proves the KERNEL can run many companies; it says nothing about the
CONTROL PLANE keeping them apart.

Production multi-tenancy is a different claim.  Two REAL companies run at
the SAME TIME against ONE control plane, each with:

  * its own container,
  * its own docker volume,
  * its own workspace,
  * its own task store (tasks.json / subtasks.json / messages.jsonl),
  * its own provider API keys,

and NEITHER company can see or touch the other.  That is a property of the
control plane's own bookkeeping, so it has to be exercised through the
control plane's own code paths.

What this file does
-------------------
Creates two companies through the REAL ``POST /api/companies`` endpoint --
FastAPI ``TestClient``, the real ``docker_ops.create_volume``, the real
``write_company_config`` / ``write_providers``, the real SQLAlchemy
persistence -- with ONLY the container ``run`` replaced by a fake docker
client, and then asserts the six isolation properties:

  1. two distinct companies (id / volume / base_url / alias / container),
  2. separate task stores,
  3. separate workspaces (and a path resolver that cannot cross over),
  4. separate API keys that never leak into the other company's payload,
  5. job forwarding goes to the company the job was submitted to,
  6. both are alive at once -- neither supersedes nor replaces the other.

No container is started, no port is published, no network call is made and
no real API key is used.  The data root and the SQLite file live under
pytest's ``tmp_path``, so the live deployment is never touched.

Deliberate non-goals
--------------------
* The FastAPI LIFESPAN is not started (house style, see
  ``test_v088_recreate.py``): the boot-time supervisor would respawn
  companies and the plugin manager would start plugin subprocesses, both
  of which are outside what this file is about.  Everything under test --
  the create endpoint, the spawn bookkeeping, the registry, the job
  forwarding -- is the real code.
* The company CONTAINER is not started.  The control plane's side of the
  handshake (volume, config, providers, registry row, base_url) is real;
  the ``docker run`` call is recorded by a fake client.
"""

from __future__ import annotations

import gc
import importlib
import json
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path

import pytest

# Make the packages importable the way the house style does: the
# *packages*, not the project directories, so that ``app`` resolves to
# the control-plane package and ``agentkernel`` to the kernel package.
ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / "agentkernel", ROOT / "control-plane"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

# Fake provider keys. They are NOT real credentials and nothing in this
# test ever calls a provider: the control plane only stores them (and
# encrypts them), it never spends them.
COMPANY_A_KEY = "sk-test-acme-0000000000000000"
COMPANY_B_KEY = "sk-test-borealis-000000000000"

#: Statuses that mean "this company is gone".  A live company is
#: ``starting`` (container spawned, heartbeat not in yet) or ``running``.
DEAD_STATUSES = frozenset({"stopped", "superseded", "deleted"})


# ---------------------------------------------------------------------------
# fakes: the docker client and the HTTP client
# ---------------------------------------------------------------------------

class _FakeContainer:
    """The one attribute ``docker_ops`` reads off a started container."""

    def __init__(self, container_id: str):
        self.id = container_id


class _FakeContainers:
    def __init__(self, recorder: list[dict]):
        self._recorder = recorder

    def run(self, **kwargs):
        # This is where a REAL container would be created.  We only
        # record the call so the test can assert what the control plane
        # asked Docker for (name, volume mount, port, network alias).
        self._recorder.append(kwargs)
        return _FakeContainer("fake-container-" + str(kwargs.get("name", "?")))


class _FakeDockerClient:
    def __init__(self, recorder: list[dict]):
        self.containers = _FakeContainers(recorder)


class _FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)
        self.content = json.dumps(payload).encode("utf-8")
        self.headers = {"content-type": "application/json"}

    def json(self) -> dict:
        return self._payload


class _FakeAsyncClient:
    """Stands in for ``httpx.AsyncClient`` in the job-forwarding path."""

    def __init__(self, recorder: list[dict], **kwargs):
        self._recorder = recorder
        self.init_kwargs = kwargs

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def post(self, url, **kwargs):
        self._recorder.append({"method": "POST", "url": url, **kwargs})
        return _FakeResponse({"task_id": "task-from-" + str(url), "url": url})

    async def get(self, url, **kwargs):
        self._recorder.append({"method": "GET", "url": url, **kwargs})
        return _FakeResponse({"url": url})


# ---------------------------------------------------------------------------
# the harness
# ---------------------------------------------------------------------------

class _Plane:
    """The control plane under test, plus the records the fakes kept."""

    def __init__(self, client, data_root: Path, docker_calls: list[dict],
                 http_calls: list[dict], mainmod, dbmod):
        self.client = client
        self.data_root = data_root
        self.docker_calls = docker_calls
        self.http_calls = http_calls
        self.main = mainmod
        self.db = dbmod

    # -- control-plane API -------------------------------------------------

    def create_company(self, name: str, api_key: str, tagline: str = "") -> dict:
        """Create a company through the REAL endpoint."""
        resp = self.client.post("/api/companies", json={
            "name": name,
            "tagline": tagline,
            "models": [{
                "provider": "minimax",
                "model_id": "MiniMax-M3",
                "capability": "reasoning",
                "api_key": api_key,
            }],
        })
        assert resp.status_code == 200, (
            "POST /api/companies failed: %s %s" % (resp.status_code, resp.text))
        return resp.json()

    def get_company(self, company_id: str) -> dict:
        resp = self.client.get("/api/companies/%s" % company_id)
        assert resp.status_code == 200, (
            "GET /api/companies/%s failed: %s %s"
            % (company_id, resp.status_code, resp.text))
        return resp.json()

    # -- registry ----------------------------------------------------------

    def row(self, company_id: str):
        """The raw Company row, straight out of the registry SQLite.

        The relationships the serializer touches are loaded eagerly, so
        the row stays usable after the session closes.
        """
        from sqlalchemy.orm import selectinload
        from app.db import Company
        with self.db.make_session() as s:
            c = (
                s.query(Company)
                .options(
                    selectinload(Company.credit),
                    selectinload(Company.models),
                    selectinload(Company.viability),
                )
                .filter_by(id=company_id)
                .first()
            )
            if c is None:
                raise AssertionError(
                    "company %s is not in the registry" % company_id)
            s.expunge(c)
            return c

    def volume(self, company_id: str) -> Path:
        return Path(self.row(company_id).volume_path)

    def docker_call_for(self, company_id: str) -> dict:
        """The recorded ``docker run`` call that spawned this company."""
        for call in self.docker_calls:
            env = call.get("environment", {})
            if env.get("COMPANY_ID") == company_id:
                return call
        raise AssertionError(
            "no docker run call recorded for company %s (calls: %r)"
            % (company_id, [c.get("name") for c in self.docker_calls]))


@pytest.fixture()
def plane(monkeypatch):
    """A control plane whose data root, SQLite file and keys are all temp.

    Yields a ``_Plane``: the API client plus the fake docker / HTTP
    recorders.
    """
    # The temp root is made with tempfile (house style -- the other
    # control-plane tests do the same) rather than pytest's ``tmp_path``,
    # so the test does not depend on the pytest basetemp.
    tmp_root = Path(tempfile.mkdtemp(prefix="agent-corp-two-live-"))
    data_root = tmp_root / "control-plane"
    data_root.mkdir(parents=True, exist_ok=True)

    # The control plane reads AGENT_CORP_DATA for the data root, for the
    # key vault's master key and (through app.db) for the SQLite file.
    # Point all three at the temp dir so the live deployment is never
    # read and never written.
    monkeypatch.setenv("AGENT_CORP_DATA", str(data_root))

    # Import the app with the temp data root already in the environment,
    # so the boot-time migration writes into the temp dir and not into
    # the deployment's database.
    mainmod = importlib.import_module("app.main")
    dbmod = importlib.import_module("app.db")
    docker_ops = importlib.import_module("app.docker_ops")
    bot_models = importlib.import_module("app.bot_models")
    httpx = importlib.import_module("httpx")

    # app.main's boot-time secrets loader exports the repo's
    # config/secrets.env into the environment, and that file carries a
    # REAL control-plane API key and a REAL provider key.  Neither may
    # be used here, so they are removed AFTER the import (the loader
    # runs during the import): the API key is removed so the API behaves
    # like an unconfigured laptop install -- what every other
    # control-plane test expects -- and the provider key is removed so
    # nothing can reach a paid model endpoint.
    monkeypatch.delenv("AGENT_CORP_API_KEY", raising=False)
    monkeypatch.delenv("AGENT_CORP_API_KEY_FILE", raising=False)
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)

    # Re-point the SQLAlchemy engine at the temp SQLite file.  This
    # creates <data_root>/control-plane.sqlite and seeds the schema.
    dbmod.get_engine()

    # ---- fake docker ----------------------------------------------------
    # The control plane's spawn path calls
    # ``docker.from_env().containers.run(...)``.  We install a fake
    # ``docker`` module so that call is RECORDED instead of executed:
    # no container is created, no port is published, no image is pulled.
    # Everything around it -- volume allocation, company.json,
    # providers.json, the registry row, the base_url -- is the real code.
    docker_calls: list[dict] = []
    fake_docker = types.ModuleType("docker")
    fake_docker.from_env = lambda: _FakeDockerClient(docker_calls)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "docker", fake_docker)
    # The real docker SDK is not installed in every test environment, so
    # docker_ops falls back to subprocess mode at import time.  Force the
    # docker branch so the recorded call is the one production makes
    # (a container named after the company, on its own volume).
    monkeypatch.setattr(docker_ops, "USE_DOCKER", True)

    # ---- fake HTTP ------------------------------------------------------
    # submit_job forwards the job to the company's own base_url over
    # HTTP.  The transport is replaced by a recorder so the test can see
    # EXACTLY which company was called, with no socket involved.
    http_calls: list[dict] = []
    monkeypatch.setattr(
        httpx, "AsyncClient",
        lambda **kwargs: _FakeAsyncClient(http_calls, **kwargs),
    )

    from fastapi.testclient import TestClient
    # No ``with``: the FastAPI lifespan (boot supervisor + plugin boot) is
    # deliberately not started -- see the module docstring.
    client = TestClient(mainmod.app)

    yield _Plane(client, data_root, docker_calls, http_calls, mainmod, dbmod)

    # Leave the process as we found it: release the SQLite handles (so
    # the temp dir can be removed on Windows) and reset the engine
    # singletons, so the next test that asks for a session builds its own
    # engine against its own data root instead of inheriting ours.
    for module, attrs in ((dbmod, ("_engine", "_SessionLocal", "_ScopedSession")),
                           (bot_models, ("_bot_engine", "_bot_SessionLocal"))):
        for attr in attrs:
            engine = getattr(module, attr, None)
            if engine is not None and hasattr(engine, "dispose"):
                try:
                    engine.dispose()
                except Exception:  # noqa: BLE001
                    pass
            setattr(module, attr, None)
    # Drop the engines themselves, so their connections close, then
    # retry the cleanup: Windows can still hold the SQLite file for a
    # moment after dispose().
    gc.collect()
    for _ in range(10):
        shutil.rmtree(tmp_root, ignore_errors=True)
        if not tmp_root.exists():
            break
        time.sleep(0.1)


# ---------------------------------------------------------------------------
# 1. two distinct companies
# ---------------------------------------------------------------------------

def test_two_companies_get_distinct_id_volume_and_base_url(plane):
    """Two companies are two companies -- not one company twice.

    PROVES: the control plane allocates a separate id, a separate docker
    volume, a separate network alias, a separate container and a
    separate base_url for each company, and each container is mounted on
    ITS OWN volume and nothing else.

    WHY IT MATTERS: the live failure this guards against is one company
    being created on top of another -- same volume, so the second
    company's ``tasks.json`` overwrites the first company's, same
    base_url, so every job submitted to the first company is executed by
    the second one.  The assertion that catches it is the comparison of
    the two volumes AND the assertion that each recorded ``docker run``
    mounts exactly one volume: the other company's.
    """
    a = plane.create_company("Acme Live", COMPANY_A_KEY)
    b = plane.create_company("Borealis Live", COMPANY_B_KEY)

    # Distinct identities.
    assert a["id"] != b["id"], "the two companies share an id: %s" % a["id"]
    assert a["network_alias"] != b["network_alias"]
    assert a["container_id"] != b["container_id"]
    assert a["base_url"] != b["base_url"], (
        "the two companies share a base_url: %s -- every job would go to "
        "the same container" % a["base_url"])
    assert a["base_url"].startswith("http://")
    assert b["base_url"].startswith("http://")

    # Distinct volumes, on disk, under the temp data root.
    volume_a = plane.volume(a["id"])
    volume_b = plane.volume(b["id"])
    assert volume_a != volume_b, "the two companies share a volume: %s" % volume_a
    assert volume_a.is_dir() and volume_b.is_dir()
    assert volume_a.name == a["id"] and volume_b.name == b["id"]
    assert volume_a.parent == volume_b.parent == (plane.data_root / "companies")
    for volume in (volume_a, volume_b):
        assert (volume / "workspace").is_dir()
        assert (volume / "agents").is_dir()

    # Each container was started on its own volume and with its own id.
    run_a = plane.docker_call_for(a["id"])
    run_b = plane.docker_call_for(b["id"])
    assert set(run_a["volumes"]) == {str(volume_a)}, (
        "company A's container is mounted on %r, not on its own volume"
        % list(run_a["volumes"]))
    assert set(run_b["volumes"]) == {str(volume_b)}
    assert str(volume_b) not in run_a["volumes"], (
        "company B's volume is mounted into company A's container")
    assert str(volume_a) not in run_b["volumes"], (
        "company A's volume is mounted into company B's container")
    assert run_a["name"] != run_b["name"]
    assert a["id"] in run_a["name"] and b["id"] in run_b["name"]


# ---------------------------------------------------------------------------
# 2. separate task stores
# ---------------------------------------------------------------------------

def test_a_task_written_by_one_company_is_invisible_to_the_other(plane):
    """Each company owns its task store; a task never crosses over.

    PROVES: a task saved into company A's ``tasks.json`` -- through the
    REAL ``agentkernel.task_store.TaskStore``, the same class the
    company container boots with -- is found by A and is NOT found by
    B.  B's store neither lists the task nor contains its id on disk.

    WHY IT MATTERS: the live failure this guards against is two
    companies sharing a data root, so the second company to write
    ``tasks.json`` overwrites the first one's -- the first company's
    job history disappears and its dashboard shows the other company's
    jobs.  The assertion that catches it is ``store_b.get(task_id) is
    None`` plus the raw on-disk check that A's task id appears in A's
    ``tasks.json`` and in NO other file under B's volume.
    """
    from agentkernel.task import Task
    from agentkernel.task_store import TaskStore

    a = plane.create_company("Acme Live", COMPANY_A_KEY)
    b = plane.create_company("Borealis Live", COMPANY_B_KEY)

    tasks_a = plane.volume(a["id"]) / "tasks.json"
    tasks_b = plane.volume(b["id"]) / "tasks.json"
    assert tasks_a != tasks_b

    # Company A runs a job and its kernel persists the task.
    store_a = TaskStore(tasks_a)
    task = Task.new("Acme landing page", {"text": "one page"}, "OWNER")
    store_a.save(task)

    # Company B opens ITS store and looks for A's task.
    store_b = TaskStore(tasks_b)
    assert store_a.get(task.id) is not None, (
        "company A lost its own task %s" % task.id)
    assert store_b.get(task.id) is None, (
        "company B can see company A's task %s -- the task stores are "
        "shared" % task.id)
    assert task.id not in {t.id for t in store_b.all()}, (
        "company B's task list contains company A's task %s" % task.id)
    # B's own store file either does not exist yet (a company that has
    # not run a job has no tasks.json) or does not mention A's task.
    assert (not tasks_b.exists()) or (
        task.id not in tasks_b.read_text(encoding="utf-8")), (
        "company A's task id is written into company B's tasks.json")

    # And A's task id exists ONLY under A's volume.
    found = [
        p for p in plane.volume(b["id"]).rglob("*")
        if p.is_file() and task.id in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert found == [], (
        "company A's task id leaked into company B's volume: %r" % found)


# ---------------------------------------------------------------------------
# 3. separate workspaces
# ---------------------------------------------------------------------------

def test_one_companys_workspace_cannot_be_reached_from_the_other(plane):
    """A company's workspace is a closed door from the outside.

    PROVES: a file written into company A's job folder is not readable
    through company B's workspace path, and B's path resolver REFUSES
    A's absolute path by name -- while A's own resolver accepts it.

    WHY IT MATTERS: the live failure this guards against is a worker (or
    a control-plane proxy) that resolves a path against the WRONG
    company's root, so company B reads company A's deliverable.  The
    kernel's own guard is ``agentkernel.paths.normalize_read_path``,
    which refuses any absolute path outside the company's folder.  The
    assertions that catch the leak are: the file is absent from B's
    workspace, ``normalize_read_path`` returns an ERROR for B, and the
    two job folders do not nest.
    """
    from agentkernel import paths

    a = plane.create_company("Acme Live", COMPANY_A_KEY)
    b = plane.create_company("Borealis Live", COMPANY_B_KEY)

    task_id = "task-acme-001"
    folder_a = paths.job_dir(a["id"], task_id)
    folder_a.mkdir(parents=True, exist_ok=True)
    secret = folder_a / "index.html"
    secret.write_text("<html>ACME CONFIDENTIAL</html>", encoding="utf-8")

    # The job folders are separate and do not nest.
    folder_b = paths.job_dir(b["id"], task_id)
    assert folder_a != folder_b
    assert folder_a.parent != folder_b.parent
    assert str(folder_a) not in str(folder_b)
    assert str(folder_b) not in str(folder_a)
    assert not str(folder_a).startswith(str(folder_b))

    # B's workspace cannot see A's file.
    through_b = folder_b / "index.html"
    assert not through_b.exists(), (
        "company A's deliverable is visible inside company B's workspace")
    try:
        through_b.read_text(encoding="utf-8")
    except FileNotFoundError:
        pass
    else:  # pragma: no cover - the assert above already failed
        raise AssertionError("company B read company A's deliverable")

    # The path resolver refuses to cross the boundary -- for B ...
    rel_b, error_b = paths.normalize_read_path(b["id"], task_id, str(secret))
    assert error_b, (
        "the path resolver let company B read company A's file (resolved "
        "to %r)" % rel_b)
    assert "Refused" in error_b
    assert rel_b == ""

    # ... and accepts the same path for its own company.
    rel_a, error_a = paths.normalize_read_path(a["id"], task_id, str(secret))
    assert error_a == "", (
        "the path resolver refused company A's own file: %s" % error_a)
    assert rel_a == "jobs/%s/index.html" % task_id

    # B's volume is not reachable through A's volume path either.
    volume_b = plane.volume(b["id"])
    assert volume_b != folder_a
    assert not str(folder_a).startswith(str(volume_b))


# ---------------------------------------------------------------------------
# 4. separate API keys
# ---------------------------------------------------------------------------

def test_each_company_has_its_own_key_and_never_leaks_it(plane):
    """Two companies, two provider keys, and neither key in the other's
    payload.

    PROVES: the two companies carry DIFFERENT provider keys (stored
    encrypted, each decrypting back to its own key), the key is written
    only into its own company's volume, and NEITHER company's serialized
    detail (``_serialize_company``) contains the other company's key --
    or its own.

    WHY IT MATTERS: the live failure this guards against is a company
    running on another company's credentials (the bill lands on the
    wrong customer, the key is exposed to the wrong tenant) or a key
    leaking into an API response the dashboard polls.  The assertions
    that catch it are the per-company decrypt round-trip, the
    per-volume ``providers.json`` check, and the "the plaintext key
    appears nowhere in the serialized detail" check for BOTH companies.
    """
    from app import keys
    from app.db import CompanyModel

    a = plane.create_company("Acme Live", COMPANY_A_KEY)
    b = plane.create_company("Borealis Live", COMPANY_B_KEY)

    # The key is stored ENCRYPTED, per company, and decrypts to its own.
    with plane.db.make_session() as s:
        row_a = s.query(CompanyModel).filter_by(company_id=a["id"]).one()
        row_b = s.query(CompanyModel).filter_by(company_id=b["id"]).one()
        enc_a, enc_b = row_a.api_key_enc, row_b.api_key_enc
    assert enc_a and enc_b, "a company's key was not stored at all"
    assert enc_a != enc_b, "the two companies share one encrypted blob"
    assert COMPANY_A_KEY.encode("utf-8") not in enc_a
    assert COMPANY_B_KEY.encode("utf-8") not in enc_b
    assert keys.decrypt(enc_a) == COMPANY_A_KEY
    assert keys.decrypt(enc_b) == COMPANY_B_KEY

    # The plaintext key is written only into its own company's volume.
    providers_a = json.loads(
        (plane.volume(a["id"]) / "providers.json").read_text(encoding="utf-8"))
    providers_b = json.loads(
        (plane.volume(b["id"]) / "providers.json").read_text(encoding="utf-8"))
    assert providers_a == {"minimax": COMPANY_A_KEY}
    assert providers_b == {"minimax": COMPANY_B_KEY}
    assert COMPANY_B_KEY not in json.dumps(providers_a)
    assert COMPANY_A_KEY not in json.dumps(providers_b)

    # Neither company's serialized detail exposes a key -- not its own,
    # and not the other company's.
    detail_a = plane.get_company(a["id"])
    detail_b = plane.get_company(b["id"])
    for detail, own, other, label in (
        (detail_a, COMPANY_A_KEY, COMPANY_B_KEY, "A"),
        (detail_b, COMPANY_B_KEY, COMPANY_A_KEY, "B"),
    ):
        blob = json.dumps(detail)
        assert own not in blob, (
            "company %s's own key is exposed in its serialized detail" % label)
        assert other not in blob, (
            "company %s's serialized detail exposes the OTHER company's key"
            % label)
        assert detail["models"], "the detailed payload carries no models"
        assert detail["models"][0]["has_key"] is True, (
            "the payload does not even say that a key is configured")
        assert "api_key" not in json.dumps(detail["models"][0])

    # The serializer itself (not just the HTTP response) is clean.
    row_a_obj = plane.row(a["id"])
    row_b_obj = plane.row(b["id"])
    blob_a = json.dumps(plane.main._serialize_company(row_a_obj, detailed=True))
    blob_b = json.dumps(plane.main._serialize_company(row_b_obj, detailed=True))
    assert COMPANY_A_KEY not in blob_a and COMPANY_B_KEY not in blob_a
    assert COMPANY_A_KEY not in blob_b and COMPANY_B_KEY not in blob_b


# ---------------------------------------------------------------------------
# 5. the job pipeline stays with its own company
# ---------------------------------------------------------------------------

def test_a_job_goes_to_the_company_it_was_submitted_to(plane):
    """The control plane forwards a job to ITS company and to no other.

    PROVES: a job submitted to company A is forwarded over HTTP to A's
    own ``base_url`` (and to nothing else), and a job submitted to
    company B goes to B's ``base_url``.  The forwarding goes through the
    REAL ``submit_job`` endpoint -- only the transport is replaced.

    WHY IT MATTERS: this is the loudest possible isolation failure.  If
    ``submit_job`` used the wrong base_url (a stale row, a shared
    default, a lookup that returns "the" company), company A's customer
    brief would be executed by company B's agents and delivered into
    company B's workspace.  The assertion that catches it is the exact
    recorded URL: it must start with the submitting company's base_url
    and must NOT contain the other company's base_url.
    """
    a = plane.create_company("Acme Live", COMPANY_A_KEY)
    b = plane.create_company("Borealis Live", COMPANY_B_KEY)

    resp = plane.client.post("/api/companies/%s/jobs" % a["id"], json={
        "title": "Acme landing page",
        "spec": {"text": "build a landing page"},
    })
    assert resp.status_code == 200, (
        "submitting to company A failed: %s %s" % (resp.status_code, resp.text))

    assert len(plane.http_calls) == 1, (
        "the control plane made %d HTTP calls for one job submission: %r"
        % (len(plane.http_calls), plane.http_calls))
    call = plane.http_calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "%s/api/jobs" % a["base_url"], (
        "the job for company A was forwarded to %s instead of %s"
        % (call["url"], a["base_url"]))
    assert b["base_url"] not in call["url"], (
        "the job for company A was forwarded to company B's container")
    assert call["json"]["title"] == "Acme landing page"
    assert call["json"]["submitted_by"] == "OWNER"

    # And the mirror image: B's job goes to B.
    resp = plane.client.post("/api/companies/%s/jobs" % b["id"], json={
        "title": "Borealis price sheet",
        "spec": {"text": "build a price sheet"},
    })
    assert resp.status_code == 200, (
        "submitting to company B failed: %s %s" % (resp.status_code, resp.text))
    assert len(plane.http_calls) == 2, (
        "expected exactly two forwarded calls, got %r" % plane.http_calls)
    call_b = plane.http_calls[1]
    assert call_b["url"] == "%s/api/jobs" % b["base_url"], (
        "the job for company B was forwarded to %s instead of %s"
        % (call_b["url"], b["base_url"]))
    assert a["base_url"] not in call_b["url"], (
        "the job for company B was forwarded to company A's container")

    # Both companies are still registered and addressable afterwards.
    assert plane.get_company(a["id"])["id"] == a["id"]
    assert plane.get_company(b["id"])["id"] == b["id"]


# ---------------------------------------------------------------------------
# 6. both alive at once
# ---------------------------------------------------------------------------

def test_creating_the_second_company_leaves_the_first_alive(plane):
    """Two companies, alive at the same time, neither replacing the other.

    PROVES: after the second company is created, the first company is
    still registered, still LIVE (``starting``/``running`` -- never
    ``stopped``/``superseded``/``deleted``), still has ``replaced_by``
    set to nothing, and still owns the same container, volume and
    base_url it had before.  Both companies are listed by the registry.

    WHY IT MATTERS: the live failure this guards against is a
    single-tenant assumption hiding in the create path -- a shared
    "current company" pointer, a row that gets overwritten, a
    supersede-on-create.  The symptom is that the first company's
    dashboard panel goes dead the moment a second company appears.  The
    assertions that catch it are: A's status is unchanged and still
    live, A's ``replaced_by`` is still None, A's container id / volume
    / base_url are unchanged, and the registry lists BOTH rows.
    """
    a = plane.create_company("Acme Live", COMPANY_A_KEY)
    before = plane.get_company(a["id"])
    volume_before = plane.volume(a["id"])
    row_before = plane.row(a["id"])

    b = plane.create_company("Borealis Live", COMPANY_B_KEY)

    after = plane.get_company(a["id"])
    assert after["id"] == a["id"]
    assert after["status"] == before["status"], (
        "company A's status changed from %r to %r when company B was created"
        % (before["status"], after["status"]))
    assert after["status"] not in DEAD_STATUSES, (
        "company A is %r after company B was created" % after["status"])
    assert after["status"] in ("starting", "running"), (
        "company A is not live after company B was created: %r"
        % after["status"])
    assert after["replaced_by"] is None, (
        "company A was replaced by %r when company B was created"
        % after["replaced_by"])
    assert after["container_id"] == before["container_id"]
    assert after["base_url"] == before["base_url"]
    assert after["network_alias"] == before["network_alias"]
    assert plane.volume(a["id"]) == volume_before
    assert plane.row(a["id"]).replaced_by is None

    # The second company is alive too.
    assert b["status"] not in DEAD_STATUSES, (
        "company B is %r right after it was created" % b["status"])
    assert b["replaced_by"] is None
    assert plane.row(b["id"]).replaced_by is None
    assert plane.row(b["id"]).status not in DEAD_STATUSES

    # Both are in the registry at the same time.
    listing = plane.client.get("/api/companies")
    assert listing.status_code == 200
    ids = [c["id"] for c in listing.json()["companies"]]
    assert a["id"] in ids and b["id"] in ids, (
        "the registry lists %r -- one of the two live companies is missing"
        % ids)
    assert len(ids) == 2, (
        "the registry holds %d companies, expected exactly the two that "
        "are live: %r" % (len(ids), ids))
