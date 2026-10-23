"""The API's key, the operator's way to get it, and the mode it is in.

The API key was implemented and left OFF. An operator running the
product on a host with a port open had an API that anybody could
read every job from, and no way to find out that it was open.

Two things are tested here:

  * ``GET /api/v2/auth/key`` -- the key, for the operator, and for
    nobody else. It is OWNER-ONLY: the owner credential IS the API
    key, so a caller that cannot use the whole API cannot read the
    key that unlocks it.

  * the MODE. The API says which mode it is in -- open or closed --
    and it says it without leaking anything: the key endpoint reports
    ``auth_required``, and the health check reports it too.

With nothing configured the API stays OPEN, exactly as it always was:
a control plane that 500s because nobody configured a secret is a
control plane that never gets a secret.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import auth  # noqa: E402

KEY = "s3cret-key"


class _AuthEnv:
    """Turn the key on and off around a test, without leaking it."""

    def __init__(self, key: str | None):
        self.key = key

    def __enter__(self) -> _AuthEnv:
        self._old = os.environ.get("AGENT_CORP_API_KEY")
        self._old_file = os.environ.get("AGENT_CORP_API_KEY_FILE")
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)
        if self.key is None:
            os.environ.pop("AGENT_CORP_API_KEY", None)
        else:
            os.environ["AGENT_CORP_API_KEY"] = self.key
        return self

    def __exit__(self, *exc) -> None:
        for name, value in (("AGENT_CORP_API_KEY", self._old),
                            ("AGENT_CORP_API_KEY_FILE", self._old_file)):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


class _TheKeyEndpoint(unittest.TestCase):
    """``GET /api/v2/auth/key`` through the real app."""

    @classmethod
    def setUpClass(cls) -> None:
        import tempfile

        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        os.environ["AGENT_CORP_DATA"] = cls.tmp.name

    @classmethod
    def tearDownClass(cls) -> None:
        os.environ.pop("AGENT_CORP_DATA", None)
        from app import bot_models, db

        for engine in (getattr(bot_models, "_engine", None),
                       getattr(db, "_engine", None)):
            if engine is not None:
                engine.dispose()
        for mod in (bot_models, db):
            for attr in ("_bot_engine", "_engine"):
                setattr(mod, attr, None)
            setattr(mod, "_SessionLocal", None)
            setattr(mod, "_bot_SessionLocal", None)
        cls.tmp.cleanup()

    def _client(self):
        from fastapi.testclient import TestClient

        from app.main import app

        return TestClient(app)

    # -- auth ON ---------------------------------------------------------

    def test_the_owner_gets_the_key(self) -> None:
        with _AuthEnv(KEY):
            r = self._client().get("/api/v2/auth/key",
                                   headers={"X-API-Key": KEY})
        self.assertEqual(r.status_code, 200)
        self.assertEqual({"key": KEY, "auth_required": True}, r.json())

    def test_a_bearer_token_gets_the_key_too(self) -> None:
        with _AuthEnv(KEY):
            r = self._client().get(
                "/api/v2/auth/key",
                headers={"Authorization": f"Bearer {KEY}"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(KEY, r.json()["key"])

    def test_a_caller_without_the_key_gets_nothing(self) -> None:
        """The route is owner-only. No credential, no key."""
        with _AuthEnv(KEY):
            r = self._client().get("/api/v2/auth/key")
        self.assertEqual(r.status_code, 401)
        self.assertNotIn(KEY, r.text)

    def test_a_caller_with_the_wrong_key_gets_nothing(self) -> None:
        with _AuthEnv(KEY):
            r = self._client().get("/api/v2/auth/key",
                                   headers={"X-API-Key": "not-the-key"})
        self.assertEqual(r.status_code, 401)
        self.assertNotIn(KEY, r.text)

    def test_the_whole_api_is_closed_when_a_key_is_configured(self) -> None:
        with _AuthEnv(KEY):
            r = self._client().get("/api/v2/threads")
        self.assertEqual(r.status_code, 401)

    def test_the_health_check_says_the_mode(self) -> None:
        """The operator must be able to SEE that the API is closed."""
        with _AuthEnv(KEY):
            r = self._client().get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["auth_required"])

    def test_the_key_is_not_returned_by_any_other_route(self) -> None:
        """One route returns the key. One."""
        with _AuthEnv(KEY):
            client = self._client()
            for path in ("/api/health", "/api/v2/threads",
                         "/api/v2/bots", "/api/v2/routines"):
                body = client.get(path, headers={"X-API-Key": KEY}).text
                self.assertNotIn(KEY, body, f"the key leaked from {path}")

    # -- auth OFF --------------------------------------------------------

    def test_with_no_key_the_api_stays_open(self) -> None:
        """Nothing configured means nothing breaks. No 500, no 401."""
        with _AuthEnv(None):
            r = self._client().get("/api/v2/threads")
        self.assertEqual(r.status_code, 200)

    def test_with_no_key_the_endpoint_says_so(self) -> None:
        with _AuthEnv(None):
            r = self._client().get("/api/v2/auth/key")
        self.assertEqual(r.status_code, 200)
        self.assertEqual({"key": "", "auth_required": False}, r.json())

    def test_with_no_key_the_health_check_says_so(self) -> None:
        with _AuthEnv(None):
            r = self._client().get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["auth_required"])


class _TheModeHelpers(unittest.TestCase):
    """The helpers the endpoints report the mode with."""

    def test_auth_required_follows_the_configuration(self) -> None:
        with _AuthEnv(KEY):
            self.assertTrue(auth.auth_required())
        with _AuthEnv(None):
            self.assertFalse(auth.auth_required())

    def test_the_owner_check_is_the_key_check(self) -> None:
        class _Headers(dict):
            """Case-insensitive, like the real request headers."""

            def get(self, key, default=None):  # type: ignore[override]
                for k, v in self.items():
                    if k.lower() == str(key).lower():
                        return v
                return default

        class _Req:
            def __init__(self, headers):
                self.headers = _Headers(headers)

        with _AuthEnv(KEY):
            self.assertTrue(auth.owner_ok(_Req({"X-API-Key": KEY})))
            self.assertFalse(auth.owner_ok(_Req({})))
            self.assertFalse(auth.owner_ok(_Req({"X-API-Key": "wrong"})))
        with _AuthEnv(None):
            # Nothing to protect, so nothing to refuse.
            self.assertTrue(auth.owner_ok(_Req({})))


if __name__ == "__main__":
    unittest.main()
