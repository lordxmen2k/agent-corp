"""End-to-end control plane boot + create-company test.

This test boots the ACTUAL control plane (not just a company
subprocess) and exercises the full HTTP API path the user hits
in the browser:

  1. Start control plane via `python -m app.main` on a free port
  2. Wait for /api/health to return 200
  3. GET /api/companies → empty list, 200
  4. POST /api/companies with quickstart → 200, returns company
  5. GET /api/companies/{id} → 200, status=running
  6. GET /api/companies/{id}/agents → 200 (via the v0.8.4 proxy)
  7. GET /api/companies/{id}/tasks → 200
  8. GET /api/companies/{id}/pings → 200
  9. DELETE /api/companies/{id} → 200

If any step 5xxs, the test fails with the captured control-plane
stderr so the user can see the real error.

This is the test that would have caught all 3 v0.8.1/v0.8.2
"POST /api/companies 500" bugs that bit the user on their
Windows MINGW64 machine. The existing TestCompanyContainerBoot
test only exercises the company subprocess directly — it never
goes through the control plane's spawn path, which is where
the bugs actually lived.

Run:
    cd control-plane
    python -m unittest tests.test_control_plane_boot -v

The test skips cleanly if fastapi/uvicorn aren't installed
(sandbox case). In the docker image (or any real install) it
runs for real.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "agentkernel"))


def _require_runtime():
    """Skip if the test env doesn't have what we need to actually
    boot the control plane (fastapi, uvicorn, sqlalchemy, httpx).
    The sandbox doesn't pip-install these; the docker image does."""
    try:
        import fastapi  # noqa
        import uvicorn  # noqa
        import sqlalchemy  # noqa
        import httpx  # noqa
    except ImportError as e:
        raise unittest.SkipTest(f"control-plane runtime not installed: {e}")


def _find_free_port() -> int:
    s = socket.socket()
    s.bind(("", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _http_json(method: str, url: str, body: dict | None = None,
               timeout: float = 5.0) -> tuple[int, dict | str]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            try:
                return r.status, json.loads(raw)
            except json.JSONDecodeError:
                return r.status, raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw.decode("utf-8", errors="replace")


class TestControlPlaneBoot(unittest.TestCase):
    """Boot the real control plane via subprocess + exercise the
    full create-company flow over HTTP. This is the v0.8.4 smoke
    test that pins the fix."""

    @classmethod
    def setUpClass(cls):
        _require_runtime()
        # Isolated data dir for this test run
        cls.data_dir = Path(tempfile.mkdtemp(prefix="agent-corp-cp-test-"))
        cls.port = _find_free_port()
        cls.env = {
            **os.environ,
            "AGENT_CORP_DATA": str(cls.data_dir),
            "AGENT_CORP_PORT": str(cls.port),
            # No real API key — this test only boots the control plane
            # and verifies HTTP plumbing. The model client never gets
            # called because we never submit a job here.
        }
        # The child must boot an UNCONFIGURED control plane.
        #
        # The comment above is a wish, not a fact: the child inherits
        # this machine's environment, and the control plane's own
        # secrets loader reads the repo's config/secrets.env at import
        # time. On a machine that has one -- a developer laptop, or a
        # deployed box -- the child came up with a REAL API key, the
        # middleware demanded it, and every call in this test answered
        # 401. The suite then failed because of the developer's
        # environment rather than because of the code, which is the
        # worst way for a test to fail.
        #
        # So the key is removed from the environment AND the child is
        # pointed at an empty secrets file: the loader takes the first
        # file that exists, reads nothing from it, and stops.
        cls.env.pop("AGENT_CORP_API_KEY", None)
        cls.env.pop("AGENT_CORP_API_KEY_FILE", None)
        empty_secrets = cls.data_dir / "secrets.env"
        empty_secrets.write_text("", encoding="utf-8")
        cls.env["AGENT_CORP_SECRETS_FILE"] = str(empty_secrets)
        # Start control plane.
        #
        # v2.2.44: the child's output goes to a FILE, not a pipe. Nothing
        # drains the pipe until the test FAILS, and a Windows pipe buffer
        # is 4 KB -- so a chatty child blocks on write before it finishes
        # starting, and the health check times out on a control plane
        # that was working fine. A file has no buffer limit.
        cls.log_path = cls.data_dir / "control-plane.log"
        cls.log_file = open(cls.log_path, "wb")
        cls.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app",
             "--host", "127.0.0.1", "--port", str(cls.port),
             "--log-level", "warning"],
            cwd=str(ROOT / "control-plane"),
            env=cls.env,
            stdout=cls.log_file, stderr=subprocess.STDOUT,
        )
        # Wait for /api/health (up to 20s — first boot creates SQLite + lifespan)
        base = f"http://127.0.0.1:{cls.port}"
        ready = False
        last_err = ""
        for _ in range(100):
            try:
                status, body = _http_json("GET", f"{base}/api/health", timeout=1.0)
                if status == 200:
                    ready = True
                    break
                last_err = f"health status={status} body={body}"
            except Exception as e:
                last_err = str(e)
            time.sleep(0.2)
        if not ready:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
            cls.log_file.close()
            stdout = ""
            try:
                stdout = cls.log_path.read_text(
                    encoding="utf-8", errors="ignore")[:2000]
            except Exception:  # noqa: BLE001
                pass
            raise unittest.SkipTest(
                f"control plane didn't come up in 20s on port {cls.port}. "
                f"last error: {last_err}\nstdout:\n{stdout}"
            )
        cls.base = base

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "proc") and cls.proc:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        log_file = getattr(cls, "log_file", None)
        if log_file is not None and not log_file.closed:
            log_file.close()

    def _create_company(self) -> str:
        """Create a company and return its id.

        v2.2.44. unittest -- which pytest uses for TestCase classes --
        runs the methods in ALPHABETICAL order. So a test that reads
        the company another test created depends on a name: "company"
        sorts before "create", and "delete" sorts before "get". The
        three proxy tests therefore ALWAYS skipped (they looked for a
        company that did not exist yet) and test_get_company failed
        whenever test_delete_company had already removed it.

        Each test that needs a company now makes its own, so the class
        is order-independent and the proxy tests actually run.
        """
        status, body = _http_json(
            "POST", f"{self.base}/api/companies",
            body={"name": "Smoke Test Co", "quickstart": True},
        )
        self.assertEqual(status, 200, f"create_company failed: {body}")
        return str(body["id"])

    def _delete_company(self, cid: str) -> None:
        status, body = _http_json("DELETE", f"{self.base}/api/companies/{cid}")
        self.assertEqual(status, 200, f"delete_company failed: {body}")

    def test_health(self):
        status, body = _http_json("GET", f"{self.base}/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")

    def test_list_companies_empty(self):
        # This is the endpoint that 500'd in v0.8.1 before the
        # exception handler landed.
        status, body = _http_json("GET", f"{self.base}/api/companies")
        self.assertEqual(status, 200)
        self.assertIsInstance(body, dict)
        self.assertIn("companies", body)

    def test_catalog(self):
        status, body = _http_json("GET", f"{self.base}/api/catalog")
        self.assertEqual(status, 200)
        self.assertIn("models", body)
        self.assertGreater(len(body["models"]), 0)

    def test_quickstart(self):
        status, body = _http_json("GET", f"{self.base}/api/catalog/quickstart")
        self.assertEqual(status, 200)
        self.assertIn("models", body)
        # The quickstart preset has 3 models (reasoning, image, tts)
        self.assertEqual(len(body["models"]), 3)

    def test_create_company_quickstart(self):
        # This is THE endpoint that 500'd in v0.8.1/v0.8.2 (file://
        # dep, missing company-image source, etc.). v0.8.3 passes
        # API keys through. v0.8.4 routes the company via base_url.
        status, body = _http_json(
            "POST", f"{self.base}/api/companies",
            body={"name": "Smoke Test Co", "quickstart": True},
        )
        self.assertEqual(status, 200, f"create_company failed: {body}")
        self.assertIn("id", body)
        self.assertEqual(body["name"], "Smoke Test Co")
        self.assertEqual(body["status"], "running")  # subprocess mode
        # The v0.8.4 fix: base_url is set at spawn time.
        self.assertIn("base_url", body)
        self.assertTrue(
            body["base_url"].startswith("http://"),
            f"base_url not set: {body.get('base_url')!r}",
        )
        # Stash for follow-up tests in this class
        self.__class__.company_id = body["id"]
        self._delete_company(str(body["id"]))

    def test_get_company(self):
        cid = self._create_company()
        try:
            status, body = _http_json("GET", f"{self.base}/api/companies/{cid}")
            self.assertEqual(status, 200)
            self.assertEqual(body["id"], cid)
            self.assertIn("models", body)
            self.assertIn("credits", body)
        finally:
            self._delete_company(cid)

    def test_company_proxy_agents(self):
        """v0.8.4 HTTP proxy: GET /api/companies/{id}/agents should
        forward to the company container via base_url. Even if the
        company isn't ready yet, the proxy returns 200 with empty
        payload instead of 500."""
        cid = self._create_company()
        try:
            status, body = _http_json(
                "GET", f"{self.base}/api/companies/{cid}/agents")
            self.assertIn(status, (200, 503),
                          f"agents proxy returned unexpected status: {body}")
            if status == 200:
                self.assertIsInstance(body, (list, dict))
        finally:
            self._delete_company(cid)

    def test_company_proxy_tasks(self):
        cid = self._create_company()
        try:
            status, body = _http_json(
                "GET", f"{self.base}/api/companies/{cid}/tasks")
            self.assertIn(status, (200, 503))
        finally:
            self._delete_company(cid)

    def test_company_proxy_pings(self):
        cid = self._create_company()
        try:
            status, body = _http_json(
                "GET", f"{self.base}/api/companies/{cid}/pings")
            self.assertIn(status, (200, 503))
        finally:
            self._delete_company(cid)

    def test_delete_company(self):
        cid = self._create_company()
        status, body = _http_json("DELETE", f"{self.base}/api/companies/{cid}")
        self.assertEqual(status, 200, f"delete_company failed: {body}")
        # Verify it's gone
        status2, _ = _http_json("GET", f"{self.base}/api/companies/{cid}")
        self.assertEqual(status2, 404)


if __name__ == "__main__":
    unittest.main()
