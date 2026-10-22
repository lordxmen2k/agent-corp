"""The control plane's API must be behind a key when a key is set.

v2.2.65. Every endpoint under ``/api`` was open: anyone who could reach
the control plane could read every company's jobs, start jobs, spend
credits and read the deliverable files.

The key is OPTIONAL. With nothing configured the API behaves exactly as
it always has -- that is what a laptop install needs, and what every
existing test expects. With a key configured, the request must carry
it.

These tests fail on the old code (there was no auth at all: every
request was allowed).
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import auth  # noqa: E402


class _Headers(dict):
    def get(self, key, default=None):  # type: ignore[override]
        for k, v in self.items():
            if k.lower() == str(key).lower():
                return v
        return default


class _Url:
    def __init__(self, path: str):
        self.path = path


class _Request:
    def __init__(self, path: str, headers=None):
        self.url = _Url(path)
        self.headers = _Headers(headers or {})


class TestNoKeyConfigured(unittest.TestCase):
    """The default: nothing configured, nothing changes."""

    def setUp(self) -> None:
        self._old = os.environ.pop("AGENT_CORP_API_KEY", None)
        self._old_file = os.environ.pop("AGENT_CORP_API_KEY_FILE", None)

    def tearDown(self) -> None:
        for name, value in (("AGENT_CORP_API_KEY", self._old),
                            ("AGENT_CORP_API_KEY_FILE", self._old_file)):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def test_an_api_request_is_allowed(self) -> None:
        self.assertIsNone(auth.check(_Request("/api/v2/threads")))

    def test_the_health_check_is_allowed(self) -> None:
        self.assertIsNone(auth.check(_Request("/api/health")))


class TestAKeyIsConfigured(unittest.TestCase):
    def setUp(self) -> None:
        self._old = os.environ.get("AGENT_CORP_API_KEY")
        self._old_file = os.environ.get("AGENT_CORP_API_KEY_FILE")
        os.environ["AGENT_CORP_API_KEY"] = "s3cret-key"
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)

    def tearDown(self) -> None:
        for name, value in (("AGENT_CORP_API_KEY", self._old),
                            ("AGENT_CORP_API_KEY_FILE", self._old_file)):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def test_a_request_without_a_key_is_refused(self) -> None:
        problem = auth.check(_Request("/api/v2/threads"))
        self.assertIsNotNone(problem, "an open API is not an API")
        self.assertIn("X-API-Key", str(problem),
                      "the refusal must say how to authenticate")

    def test_the_right_key_is_allowed(self) -> None:
        self.assertIsNone(auth.check(
            _Request("/api/v2/threads", {"X-API-Key": "s3cret-key"})))

    def test_a_bearer_token_is_allowed(self) -> None:
        self.assertIsNone(auth.check(
            _Request("/api/v2/threads",
                     {"Authorization": "Bearer s3cret-key"})))

    def test_the_wrong_key_is_refused(self) -> None:
        problem = auth.check(
            _Request("/api/v2/threads", {"X-API-Key": "not-the-key"}))
        self.assertIsNotNone(problem)
        self.assertIn("not valid", str(problem))

    def test_a_prefix_of_the_key_is_refused(self) -> None:
        """A key is not a prefix of itself."""
        problem = auth.check(
            _Request("/api/v2/threads", {"X-API-Key": "s3cret"}))
        self.assertIsNotNone(problem)

    def test_the_health_check_stays_open(self) -> None:
        """A probe that cannot read the key must still see the service up."""
        self.assertIsNone(auth.check(_Request("/api/health")))

    def test_a_path_outside_the_api_is_not_guarded(self) -> None:
        """The dashboard's own files are not the API."""
        self.assertIsNone(auth.check(_Request("/index.html")))

    def test_the_key_can_come_from_a_file(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            p = Path(tmp) / "key"
            p.write_text("file-key\n", encoding="utf-8")
            os.environ["AGENT_CORP_API_KEY"] = ""
            os.environ["AGENT_CORP_API_KEY_FILE"] = str(p)
            self.assertEqual(auth.configured_key(), "file-key")
            self.assertIsNone(auth.check(
                _Request("/api/v2/threads", {"X-API-Key": "file-key"})))
            self.assertIsNotNone(auth.check(_Request("/api/v2/threads")))


class TestTheHttpContract(unittest.TestCase):
    """The middleware, end to end, through the real app."""

    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old_data = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self._old = os.environ.get("AGENT_CORP_API_KEY")
        os.environ["AGENT_CORP_API_KEY"] = "s3cret-key"
        from fastapi.testclient import TestClient
        from app.main import app
        self.client = TestClient(app)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_API_KEY", None)
        else:
            os.environ["AGENT_CORP_API_KEY"] = self._old
        if self._old_data is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old_data
        from app import bot_models, db
        for engine in (getattr(bot_models, "_engine", None),
                       getattr(db, "_engine", None)):
            if engine is not None:
                engine.dispose()
        for mod in (bot_models, db):
            for attr in ("_engine", "_bot_engine"):
                setattr(mod, attr, None)
            setattr(mod, "_SessionLocal", None)
            setattr(mod, "_bot_SessionLocal", None)
        self.tmp.cleanup()

    def test_an_api_call_without_the_key_is_refused(self) -> None:
        r = self.client.get("/api/v2/threads")
        self.assertEqual(r.status_code, 401,
                         f"the API was open: {r.text[:200]}")

    def test_an_api_call_with_the_key_goes_through(self) -> None:
        r = self.client.get("/api/v2/threads",
                            headers={"X-API-Key": "s3cret-key"})
        self.assertNotEqual(r.status_code, 401,
                            f"the right key was refused: {r.text[:200]}")

    def test_the_health_check_still_answers(self) -> None:
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)


if __name__ == "__main__":
    unittest.main()
