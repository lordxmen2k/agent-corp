"""Smoke tests for the control plane + company container end-to-end.

These tests run the whole stack: control plane boots, a company is
created via the API, the company container (subprocess) boots, the
7 agents start, the kernel runs through a single canned event, and
the meter + log show real activity.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

# Make sure everything is importable. We add the *packages*, not the
# project directories, so that `from app.xxx import ...` resolves to
# the actual packages (not the test directory which is also called `app`).
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "agentkernel"))

# Force a temp data dir for the test so we don't pollute anything
_TEST_DATA = Path(tempfile.mkdtemp(prefix="agent-corp-test-"))
os.environ["AGENT_CORP_DATA"] = str(_TEST_DATA)
os.environ["AGENT_CORP_PORT"] = "18080"


def _spawn_company(env: dict):
    """Start the company container with its output going to a FILE.

    v2.2.44. The container writes about 4 KB of boot log, and a Windows
    pipe buffer is 4 KB. Nothing drains the pipe until the test FAILS,
    so the child blocked on write BEFORE it finished starting -- and the
    health check timed out on a container that was working fine. On
    Linux (64 KB buffer) the same test passed, which is why it was
    never noticed.

    A file has no buffer limit, so the child never blocks, and the
    failure path can still read what it printed.
    """
    log_path = _TEST_DATA / f"company-{env.get('COMPANY_PORT', 'x')}.log"
    log_file = open(log_path, "wb")
    proc = subprocess.Popen(
        [sys.executable, "-m", "app.main"],
        cwd=str(ROOT / "company-image"),
        env=env,
        stdout=log_file, stderr=subprocess.STDOUT,
    )
    return proc, log_file, log_path


def _read_log(log_path) -> str:
    try:
        return Path(log_path).read_text(
            encoding="utf-8", errors="ignore")[:3000]
    except Exception:  # noqa: BLE001
        return ""


class TestCatalog(unittest.TestCase):
    def test_catalog_has_all_capabilities(self):
        from app import catalog
        caps = {m["capability"] for m in catalog.CATALOG}
        self.assertIn("reasoning", caps)
        self.assertIn("image", caps)
        self.assertIn("video", caps)
        self.assertIn("tts", caps)

    def test_quickstart_preset(self):
        from app import catalog
        ps = catalog.quick_start_preset()
        self.assertEqual(len(ps), 3)
        self.assertIn("reasoning", [m["capability"] for m in ps])
        self.assertIn("image", [m["capability"] for m in ps])
        self.assertIn("tts", [m["capability"] for m in ps])

    def test_minimax_in_catalog(self):
        from app import catalog
        ids = {m["model_id"] for m in catalog.CATALOG}
        # The MiniMax API accepts these model names (no minimax- prefix,
        # no slash). The wrong form "minimax-MiniMax-M3" returns HTTP 400.
        #
        # v2.2.44: the assertion was on "MiniMax-M1", which the catalog
        # no longer offers -- the provider list moved on to M2 and M3.
        # The point of the test is the FORM of the id, so it now checks
        # the models the catalog actually carries. A test that pins a
        # model the product has dropped tests the catalogue's history,
        # not the catalogue.
        self.assertIn("MiniMax-M3", ids)
        self.assertIn("MiniMax-M2", ids)
        for model_id in ids:
            if model_id.startswith("MiniMax"):
                self.assertNotIn("minimax-", model_id)
                self.assertNotIn("/", model_id)


class TestKeys(unittest.TestCase):
    def test_encrypt_decrypt_round_trip(self):
        from app.keys import encrypt, decrypt
        enc = encrypt("sk-test-12345")
        dec = decrypt(enc)
        self.assertEqual(dec, "sk-test-12345")

    def test_encrypt_produces_different_bytes(self):
        from app.keys import encrypt
        a = encrypt("same")
        b = encrypt("same")
        # Fernet includes a timestamp/nonce so the same plaintext gives different ciphertext
        self.assertNotEqual(a, b)


class TestDBSchema(unittest.TestCase):
    def test_db_creates_and_seeds_user(self):
        try:
            from app.db import get_engine, get_session, User
        except ImportError as e:
            self.skipTest(f"sqlalchemy not installed: {e}")
        get_engine(_TEST_DATA / "control-plane")
        s = get_session()
        u = s.query(User).first()
        self.assertIsNotNone(u)
        self.assertEqual(u.display_name, "owner")


class TestCompanyContainerBoot(unittest.TestCase):
    """Spawn a company container as a subprocess, verify it boots,
    the health endpoint responds, and the agents come up.

    Skipped when fastapi/uvicorn aren't available in the test env."""

    def setUp(self):
        try:
            import fastapi  # noqa
            import uvicorn  # noqa
        except ImportError:
            self.skipTest("fastapi/uvicorn not installed in test env")
        self.company_id = "smoketest"
        self.volume = _TEST_DATA / "companies" / self.company_id
        self.volume.mkdir(parents=True, exist_ok=True)
        (self.volume / "company.json").write_text(json.dumps({
            "id": self.company_id,
            "name": "Smoke Test Co",
            "tagline": "Verifying the company container boots",
            "type": "marketing_agency",
            "personas": [{"name": "Test", "description": "x"}],
            "guardrails": [],
            "capabilities": {"reasoning": ["minimax-MiniMax-M3"]},
        }))
        (self.volume / "providers.json").write_text(json.dumps({}))

    def test_company_container_boots(self):
        import urllib.request
        import socket
        # Start the company container as a subprocess on a free port
        s = socket.socket(); s.bind(("", 0)); port = s.getsockname()[1]; s.close()
        env = os.environ.copy()
        env.update({
            "COMPANY_ID": self.company_id,
            "COMPANY_PORT": str(port),
            "COMPANY_NETWORK_ALIAS": f"company-{self.company_id}",
            "AGENT_CORP_DATA": str(_TEST_DATA),
        })
        proc, log_file, log_path = _spawn_company(env)
        # Wait for it to be ready (up to 20s — the kernel boots 7 agents)
        ready = False
        for _ in range(100):
            try:
                r = urllib.request.urlopen(f"http://localhost:{port}/api/health", timeout=1.0)
                if r.status == 200:
                    ready = True
                    break
            except Exception:
                pass
            time.sleep(0.2)
        if not ready:
            proc.terminate()
            log_file.close()
            self.fail("company container didn't boot in 20s. output:\n"
                      f"{_read_log(log_path)}")
        try:
            r = urllib.request.urlopen(f"http://localhost:{port}/api/health", timeout=2.0)
            data = json.loads(r.read())
            self.assertEqual(data["company_id"], self.company_id)
            self.assertEqual(data["name"], "Smoke Test Co")
            # agents endpoint
            r = urllib.request.urlopen(f"http://localhost:{port}/api/agents", timeout=2.0)
            agents = json.loads(r.read())
            # v2.2.44: the count comes from the kernel's own pool policy.
            #
            # The assertion used to be a hardcoded 7, which was true when
            # the company ran one agent per role. Workers now run in
            # pools of 3 (v2.1.6) and the QC has a pool of 2 (v2.2.34),
            # so the roster is 33. Deriving the number from the same
            # policy the company uses means the test breaks when the
            # POLICY changes, not when someone changes a number.
            #
            # v2.2.46: the ROLE LIST comes from the kernel's canonical
            # roster too. This test carried a fourth copy of that list,
            # and the copies had already drifted apart once -- which is
            # how a job ended up assigned to a role no company staffs.
            from agentkernel import pools as _pools
            from agentkernel import roster as _roster
            orchestrators = ["CEO", "CFO", "COO", "QC", "Sales", "Integrator"]
            roles = orchestrators + [r for r in _roster.WORKER_ROLES
                                     if r not in orchestrators]
            expected = sum(_pools.pool_size_for(role) for role in roles)
            self.assertEqual(len(agents), expected)
            # /api/agents returns the role name of every agent instance.
            names = set(agents)
            for role in ("CEO", "CFO", "COO", "QC", "Sales", "Programmer",
                         "Report Writer"):
                self.assertIn(role, names)
            # config endpoint
            r = urllib.request.urlopen(f"http://localhost:{port}/api/config", timeout=2.0)
            cfg = json.loads(r.read())
            self.assertEqual(cfg["name"], "Smoke Test Co")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            log_file.close()

    def test_company_container_submits_job(self):
        import urllib.request
        import socket
        s = socket.socket(); s.bind(("", 0)); port = s.getsockname()[1]; s.close()
        env = os.environ.copy()
        env.update({
            "COMPANY_ID": self.company_id,
            "COMPANY_PORT": str(port),
            "COMPANY_NETWORK_ALIAS": f"company-{self.company_id}",
            "AGENT_CORP_DATA": str(_TEST_DATA),
        })
        proc, log_file, _log_path = _spawn_company(env)
        for _ in range(100):
            try:
                r = urllib.request.urlopen(f"http://localhost:{port}/api/health", timeout=1.0)
                if r.status == 200:
                    break
            except Exception:
                pass
            time.sleep(0.2)
        try:
            req = urllib.request.Request(
                f"http://localhost:{port}/api/jobs",
                data=json.dumps({"title": "Smoke test", "spec": {"text": "hello"}}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            r = urllib.request.urlopen(req, timeout=2.0)
            data = json.loads(r.read())
            self.assertIn("task_id", data)
            r = urllib.request.urlopen(f"http://localhost:{port}/api/tasks", timeout=2.0)
            tasks = json.loads(r.read())["tasks"]
            self.assertEqual(len(tasks), 1)
            self.assertEqual(tasks[0]["title"], "Smoke test")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            log_file.close()


if __name__ == "__main__":
    unittest.main()
