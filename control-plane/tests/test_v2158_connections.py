"""The provider CONNECTION is a fact the operator can edit (v2.2.158).

The kernel speaks exactly TWO provider shapes and it reads them from
the environment: MINIMAX_API_KEY + MINIMAX_BASE_URL, and CUSTOM_API_KEY
+ CUSTOM_BASE_URL. Until now the only place an operator could change
a provider's key or endpoint was a file OUTSIDE the product -- the
secrets file, then docker-compose, then a restart of the stack.

So the control plane had a READ-ONLY view of the providers and no way
to change one: GET /api/v2/providers showed what was configured, and
that was all.

These tests cover the rules the new surface has to keep:

* the key is encrypted at rest and is never returned;
* ``key_source`` says where the key in force came from;
* a connection cannot be enabled without an endpoint;
* a DISABLED connection contributes nothing to the company's env;
* the delivery rule: a company's own key beats the operator's
  connection key, and the connection key beats the deployment's env.

They fail on the old tree: the routes did not exist (404 where they
expect 200) and the rules module was not there at all.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from app import connections as connections_mod
except ImportError:  # pragma: no cover - a tree without the rules
    connections_mod = None

# The secret these tests store, encrypted, in a connection. It must
# never come back through the API, and it must never be in the
# database in plaintext.
SECRET = "sk-live-never-leak-this-0123456789"

# The provider env vars the control plane reads at REQUEST time, so
# the tests have to control them -- the machine running the tests
# cannot decide what the endpoints say.
PROVIDER_ENV_VARS = (
    "MINIMAX_API_KEY",
    "MINIMAX_BASE_URL",
    "CUSTOM_API_KEY",
    "CUSTOM_BASE_URL",
)

# The API's own credential, off: the tests are about the connections,
# not about the auth, and a key on the machine would turn every call
# into a 401.
AUTH_ENV_VARS = (
    "AGENT_CORP_API_KEY",
    "AGENT_CORP_API_KEY_FILE",
    "AGENT_CORP_SECRETS_FILE",
    "AGENT_CORP_SECRETS_HOST",
)


class _Env:
    """Set environment variables for the duration of a block.

    ``None`` means "not set".
    """

    def __init__(self, **overrides: str | None):
        self.overrides = overrides
        self._old: dict[str, str | None] = {}

    def __enter__(self) -> "_Env":
        for name, value in self.overrides.items():
            self._old[name] = os.environ.get(name)
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        return self

    def __exit__(self, *exc) -> None:
        for name, value in self._old.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


_APP = None


def _the_app():
    """The control plane's app, imported once.

    The app is imported HERE and not at the top of the file, because
    its boot-time secrets loader exports whatever keys it finds in
    config/secrets.env into the environment. The tests have to
    control the environment AFTER that loader has run -- not during
    it -- or the machine this runs on decides what the endpoints say.
    """
    global _APP
    if _APP is None:
        from app.main import app

        _APP = app
        for name in (*PROVIDER_ENV_VARS, *AUTH_ENV_VARS):
            os.environ.pop(name, None)
    return _APP


class _ConnectionsCase(unittest.TestCase):
    """The real control plane, on a throwaway database.

    The app is imported lazily, inside the test, so the environment
    the control plane boots into is the one the test set up.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = Path(self.tmp.name)
        self._saved = {k: os.environ.get(k) for k in
                       ("AGENT_CORP_DATA", "AGENT_CORP_BOT_DB",
                        *PROVIDER_ENV_VARS, *AUTH_ENV_VARS)}
        os.environ["AGENT_CORP_DATA"] = str(self.data)
        os.environ["AGENT_CORP_BOT_DB"] = str(self.data / "bot.sqlite")
        for name in (*PROVIDER_ENV_VARS, *AUTH_ENV_VARS):
            os.environ.pop(name, None)
        self._reset_engines()
        self.addCleanup(self._restore_env)
        self.addCleanup(self._reset_engines)
        self.addCleanup(self.tmp.cleanup)

    # -- plumbing ---------------------------------------------------------

    def _restore_env(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _reset_engines(self) -> None:
        import app.bot_models as bm
        import app.db as db

        for mod in (bm, db):
            engine = getattr(mod, "_engine", None)
            if engine is not None:
                engine.dispose()
            for attr in ("_engine", "_bot_engine"):
                setattr(mod, attr, None)
            for attr in ("_SessionLocal", "_bot_SessionLocal"):
                setattr(mod, attr, None)
        db._ScopedSession = None

    def _client(self):
        from fastapi.testclient import TestClient

        return TestClient(_the_app())

    # -- helpers ----------------------------------------------------------

    def _rules(self):
        """The rules module.

        On a tree without it the failure has to be an ASSERTION, not
        an import error at collection time -- otherwise the test does
        not say what is missing.
        """
        self.assertIsNotNone(
            connections_mod,
            "app.connections does not exist: this tree has no connection rules")
        return connections_mod

    def _surface(self) -> dict:
        """The connection surface, with nothing configured anywhere."""
        r = self._client().get("/api/v2/connections")
        self.assertEqual(200, r.status_code, r.text[:200])
        return r.json()

    def _by_provider(self, data: dict) -> dict:
        return {c["provider"]: c for c in data["connections"]}

    def _set_key(self, provider: str, key: str = SECRET):
        r = self._client().put(f"/api/v2/connections/{provider}/key",
                               json={"key": key})
        self.assertEqual(200, r.status_code, r.text[:200])
        return r


class TestTheConnectionSurface(_ConnectionsCase):
    """GET /api/v2/connections -- what the operator sees."""

    def test_the_two_built_ins_are_always_there(self) -> None:
        """They are the kernel's two wires. They exist whether or not
        anything has been stored."""
        data = self._surface()
        self.assertEqual({"connections", "apply"}, set(data))
        self.assertEqual("next company start", data["apply"])
        providers = [c["provider"] for c in data["connections"]]
        self.assertEqual(["minimax", "custom"], providers)

    def test_the_built_ins_carry_the_kernel_s_wires(self) -> None:
        by = self._by_provider(self._surface())
        mm = by["minimax"]
        self.assertEqual("MINIMAX_API_KEY", mm["env_key"])
        self.assertEqual("MINIMAX_BASE_URL", mm["env_base_url"])
        self.assertEqual("https://api.minimax.io/v1", mm["base_url"])
        self.assertEqual("MiniMax", mm["label"])
        self.assertEqual("minimax", mm["kind"])
        self.assertEqual("MiniMax-M3.1-Flash", mm["probe_model"])
        self.assertTrue(mm["builtin"])
        self.assertTrue(mm["enabled"])
        custom = by["custom"]
        self.assertEqual("CUSTOM_API_KEY", custom["env_key"])
        self.assertEqual("CUSTOM_BASE_URL", custom["env_base_url"])
        self.assertEqual("", custom["base_url"])
        self.assertEqual("Custom (OpenAI-compatible)", custom["label"])
        self.assertEqual("openai_compatible", custom["kind"])
        self.assertTrue(custom["builtin"])
        # The custom wire has no endpoint of its own, so it starts
        # disabled: the kernel reads CUSTOM_BASE_URL and there is no
        # default for it.
        self.assertFalse(custom["enabled"])

    def test_the_shape_is_the_contract(self) -> None:
        """The dashboard half is written against this shape."""
        for conn in self._surface()["connections"]:
            self.assertEqual(
                {"provider", "label", "kind", "base_url", "enabled",
                 "key_present", "key_source", "key_hint", "env_key",
                 "env_base_url", "probe_model", "builtin", "updated_at"},
                set(conn))
            self.assertIsInstance(conn["provider"], str)
            self.assertIsInstance(conn["enabled"], bool)
            self.assertIsInstance(conn["key_present"], bool)
            self.assertIn(conn["key_source"], ("stored", "environment", "none"))
            self.assertIsInstance(conn["updated_at"], float)

    def test_an_empty_deployment_has_no_key_anywhere(self) -> None:
        for conn in self._surface()["connections"]:
            self.assertFalse(conn["key_present"], conn["provider"])
            self.assertEqual("none", conn["key_source"], conn["provider"])
            self.assertEqual("", conn["key_hint"], conn["provider"])


class TestTheKeyIsASecret(_ConnectionsCase):
    """The key is stored encrypted and is never returned."""

    def test_a_stored_key_is_encrypted_at_rest(self) -> None:
        self._set_key("minimax")
        import app.bot_models as bm
        from app.bot_models import Connection

        with bm.get_bot_session() as s:
            row = s.query(Connection).filter_by(provider="minimax").first()
            blob = row.api_key_enc
        self.assertIsNotNone(blob)
        self.assertNotIn(SECRET.encode("utf-8"), blob)

    def test_the_plaintext_key_is_not_in_the_database(self) -> None:
        """Not in the table, and not anywhere in the database file."""
        self._set_key("minimax")
        for name in ("bot.sqlite", "bot.sqlite-wal"):
            path = self.data / name
            if not path.exists():
                continue
            self.assertNotIn(SECRET.encode("utf-8"), path.read_bytes(), name)

    def test_the_key_is_not_echoed(self) -> None:
        r = self._set_key("minimax")
        self.assertNotIn(SECRET, r.text)
        conn = self._by_provider(self._surface())["minimax"]
        self.assertEqual("sk-l...6789", conn["key_hint"])
        self.assertTrue(conn["key_present"])


class TestWhereTheKeyComesFrom(_ConnectionsCase):
    """``key_source`` says where the key in force came from."""

    def test_the_environment_is_the_key_when_nothing_is_stored(self) -> None:
        with _Env(MINIMAX_API_KEY="env-key"):
            conn = self._by_provider(self._surface())["minimax"]
        self.assertTrue(conn["key_present"])
        self.assertEqual("environment", conn["key_source"])
        # The hint is of the STORED key only: there is no stored key.
        self.assertEqual("", conn["key_hint"])

    def test_a_stored_key_wins_over_the_environment(self) -> None:
        self._set_key("minimax")
        with _Env(MINIMAX_API_KEY="env-key"):
            conn = self._by_provider(self._surface())["minimax"]
        self.assertEqual("stored", conn["key_source"])
        self.assertTrue(conn["key_present"])
        self.assertEqual("sk-l...6789", conn["key_hint"])

    def test_a_stored_base_url_wins_over_the_environment(self) -> None:
        self._client().patch("/api/v2/connections/minimax",
                             json={"base_url": "https://proxy.internal/v1"})
        with _Env(MINIMAX_BASE_URL="https://env.internal/v1"):
            conn = self._by_provider(self._surface())["minimax"]
        self.assertEqual("https://proxy.internal/v1", conn["base_url"])


class TestTheRules(_ConnectionsCase):
    """What a connection may be, and when it may be enabled."""

    def test_a_custom_connection_without_an_endpoint_is_refused(self) -> None:
        """The kernel reads CUSTOM_BASE_URL and there is no default
        for it, so an endpointless connection cannot be enabled."""
        r = self._client().post("/api/v2/connections",
                                json={"provider": "acme", "enabled": True})
        self.assertEqual(400, r.status_code, r.text[:200])

    def test_a_provider_name_that_is_not_a_safe_identifier_is_refused(self) -> None:
        """The name becomes an env var name."""
        for bad in ("Acme", "acme corp", "acme.v2", "../etc", ""):
            r = self._client().post("/api/v2/connections",
                                    json={"provider": bad,
                                          "base_url": "http://acme.test/v1"})
            self.assertEqual(400, r.status_code, f"{bad!r}: {r.text[:200]}")

    def test_an_unknown_provider_is_a_404(self) -> None:
        for method, path, body in (
            ("patch", "/api/v2/connections/nosuch", {"label": "x"}),
            ("put", "/api/v2/connections/nosuch/key", {"key": SECRET}),
            ("delete", "/api/v2/connections/nosuch/key", None),
            ("delete", "/api/v2/connections/nosuch", None),
            ("post", "/api/v2/connections/nosuch/test", None),
        ):
            r = self._client().request(method, path, json=body)
            self.assertEqual(404, r.status_code, f"{path}: {r.text[:200]}")

    def test_a_custom_connection_with_an_endpoint_can_be_enabled(self) -> None:
        r = self._client().post("/api/v2/connections",
                                json={"provider": "acme",
                                      "base_url": "http://acme.test/v1"})
        self.assertEqual(200, r.status_code, r.text[:200])
        conn = r.json()
        self.assertEqual("acme", conn["provider"])
        self.assertEqual("http://acme.test/v1", conn["base_url"])
        self.assertEqual("ACME_API_KEY", conn["env_key"])
        self.assertEqual("ACME_BASE_URL", conn["env_base_url"])
        self.assertFalse(conn["builtin"])
        self.assertTrue(conn["enabled"])


class TestForgettingAConnection(_ConnectionsCase):
    """Clearing a key, and forgetting a connection."""

    def test_deleting_the_key_clears_it(self) -> None:
        self._set_key("minimax")
        r = self._client().delete("/api/v2/connections/minimax/key")
        self.assertEqual(200, r.status_code, r.text[:200])
        conn = self._by_provider(self._surface())["minimax"]
        self.assertEqual("none", conn["key_source"])
        self.assertFalse(conn["key_present"])
        self.assertEqual("", conn["key_hint"])

    def test_clearing_a_stored_key_leaves_the_deployment_s_key_alone(self) -> None:
        """The deployment's env key is still in force afterwards."""
        self._set_key("minimax")
        with _Env(MINIMAX_API_KEY="env-key"):
            self._client().delete("/api/v2/connections/minimax/key")
            conn = self._by_provider(self._surface())["minimax"]
        self.assertEqual("environment", conn["key_source"])
        self.assertTrue(conn["key_present"])

    def test_deleting_a_built_in_resets_it_to_its_defaults(self) -> None:
        client = self._client()
        self._set_key("minimax")
        client.patch("/api/v2/connections/minimax",
                     json={"label": "Renamed",
                           "base_url": "https://proxy.internal/v1",
                           "enabled": False})
        r = client.delete("/api/v2/connections/minimax")
        self.assertEqual(200, r.status_code, r.text[:200])
        self.assertEqual({"deleted": "minimax"}, r.json())
        conn = self._by_provider(self._surface())["minimax"]
        self.assertEqual("MiniMax", conn["label"])
        self.assertEqual("https://api.minimax.io/v1", conn["base_url"])
        self.assertEqual("none", conn["key_source"])
        self.assertTrue(conn["enabled"])

    def test_deleting_a_custom_connection_removes_it(self) -> None:
        client = self._client()
        client.post("/api/v2/connections",
                    json={"provider": "acme", "base_url": "http://acme.test/v1",
                          "key": SECRET})
        r = client.delete("/api/v2/connections/acme")
        self.assertEqual(200, r.status_code, r.text[:200])
        providers = [c["provider"] for c in self._surface()["connections"]]
        self.assertEqual(["minimax", "custom"], providers)


class TestWhatTheCompanyRunsUnder(_ConnectionsCase):
    """``spawn_env()`` -- the environment the company must run under."""

    def test_a_stored_key_reaches_the_company_in_plaintext(self) -> None:
        """The company process needs the REAL key. It is encrypted at
        rest and decrypted here, in one place."""
        rules = self._rules()
        self._set_key("minimax")
        env = rules.spawn_env()
        self.assertEqual(SECRET, env["MINIMAX_API_KEY"])

    def test_a_disabled_connection_contributes_nothing(self) -> None:
        """Not a key, not an endpoint."""
        rules = self._rules()
        self._set_key("minimax")
        r = self._client().patch("/api/v2/connections/minimax",
                                 json={"enabled": False})
        self.assertEqual(200, r.status_code, r.text[:200])
        env = rules.spawn_env()
        self.assertNotIn("MINIMAX_API_KEY", env)
        self.assertNotIn("MINIMAX_BASE_URL", env)

    def test_a_custom_connection_contributes_its_own_wire(self) -> None:
        rules = self._rules()
        self._client().post("/api/v2/connections",
                            json={"provider": "acme",
                                  "base_url": "http://acme.test/v1",
                                  "key": "acme-secret-value"})
        env = rules.spawn_env()
        self.assertEqual("acme-secret-value", env["ACME_API_KEY"])
        self.assertEqual("http://acme.test/v1", env["ACME_BASE_URL"])


class TestTheDelivery(_ConnectionsCase):
    """The merge into the company's env. No subprocess is started."""

    def test_the_connection_key_beats_the_inherited_environment(self) -> None:
        """That is the whole point of the feature: the operator edits
        the connection in the product, and the company runs under it."""
        from app import docker_ops

        self._set_key("minimax")
        env = {"MINIMAX_API_KEY": "deployment-key"}
        docker_ops._apply_connection_registry(env)
        self.assertEqual(SECRET, env["MINIMAX_API_KEY"])

    def test_a_company_s_own_key_beats_the_connection_key(self) -> None:
        """The company asked for that key by name."""
        from app import docker_ops

        self._client().post("/api/v2/connections",
                            json={"provider": "acme",
                                  "base_url": "http://acme.test/v1",
                                  "key": "registry-key"})
        env = {"ACME_API_KEY": "company-key"}
        docker_ops._apply_connection_registry(env, {"ACME_API_KEY"})
        self.assertEqual("company-key", env["ACME_API_KEY"])

    def test_the_endpoint_reaches_the_company(self) -> None:
        from app import docker_ops

        self._client().post("/api/v2/connections",
                            json={"provider": "acme",
                                  "base_url": "http://acme.test/v1"})
        env = {}
        docker_ops._apply_connection_registry(env)
        self.assertEqual("http://acme.test/v1", env["ACME_BASE_URL"])

    def test_a_disabled_connection_reaches_nothing(self) -> None:
        from app import docker_ops

        self._client().post("/api/v2/connections",
                            json={"provider": "acme",
                                  "base_url": "http://acme.test/v1",
                                  "key": "acme-secret-value"})
        self._client().patch("/api/v2/connections/acme",
                             json={"enabled": False})
        env = {}
        docker_ops._apply_connection_registry(env)
        self.assertNotIn("ACME_API_KEY", env)
        self.assertNotIn("ACME_BASE_URL", env)


class TestTheProbe(_ConnectionsCase):
    """POST /api/v2/connections/{provider}/test."""

    def test_the_probe_reports_the_provider_s_own_answer(self) -> None:
        from app import v2_api

        self._set_key("minimax")
        seen: dict = {}

        def fake_probe(base_url, key, probe_model):
            seen["base_url"] = base_url
            seen["key"] = key
            seen["probe_model"] = probe_model
            return 401, "invalid api key", False

        with mock.patch.object(v2_api, "_probe_provider", fake_probe):
            r = self._client().post("/api/v2/connections/minimax/test")
        self.assertEqual(200, r.status_code, r.text[:200])
        body = r.json()
        self.assertEqual({"ok", "answered", "status", "detail", "latency_ms"},
                         set(body))
        self.assertFalse(body["ok"])
        self.assertFalse(body["answered"])
        self.assertEqual(401, body["status"])
        self.assertEqual("invalid api key", body["detail"])
        self.assertIsInstance(body["latency_ms"], int)
        # The key goes to the provider and nowhere else.
        self.assertNotIn(SECRET, r.text)
        self.assertEqual(SECRET, seen["key"])
        self.assertEqual("https://api.minimax.io/v1", seen["base_url"])
        self.assertEqual("MiniMax-M3.1-Flash", seen["probe_model"])

    def test_a_provider_that_accepts_the_request_and_answers_nothing_is_told_apart(self) -> None:
        """v2.2.157: an empty answer is not an answer.

        The transport worked -- the provider took the request and said
        HTTP 200 -- and the model returned NO content, because it spent
        the whole output budget thinking. The operator asked "does my
        key work?", so the answer has to say which of the two happened:
        the key works, and the provider did not answer.
        """
        from app import v2_api

        self._set_key("minimax")

        def fake_probe(base_url, key, probe_model):
            return 200, "the provider returned no content (finish_reason: length)", False

        with mock.patch.object(v2_api, "_probe_provider", fake_probe):
            r = self._client().post("/api/v2/connections/minimax/test")
        self.assertEqual(200, r.status_code, r.text[:200])
        body = r.json()
        self.assertTrue(body["ok"], "the transport worked")
        self.assertFalse(body["answered"], "but the provider did not answer")
        self.assertIn("no content", body["detail"])

    def test_a_provider_that_answers_is_told_from_one_that_does_not(self) -> None:
        """The two facts are separate: the transport, and the answer."""
        from app import v2_api

        class _Response:
            def __init__(self, payload):
                self._payload = payload
                self.status_code = 200
                self.text = "{}"

            def json(self):
                return self._payload

        answered = _Response({"choices": [{"finish_reason": "stop",
                                            "message": {"content": "ok"}}]})
        empty = _Response({"choices": [{"finish_reason": "length",
                                         "message": {"content": "",
                                                      "reasoning_content": "hmm"}}]})
        with_tools = _Response({"choices": [{"finish_reason": "tool_calls",
                                              "message": {"content": "",
                                                          "tool_calls": [{"id": "1"}]}}]})

        self.assertTrue(v2_api._provider_answered(answered))
        self.assertFalse(v2_api._provider_answered(empty))
        self.assertTrue(v2_api._provider_answered(with_tools),
                        "a response that MADE a call is never empty")
        self.assertIn("no content", v2_api._provider_message(empty))
        self.assertIn("length", v2_api._provider_message(empty))
        self.assertEqual("ok", v2_api._provider_message(answered))
        self.assertEqual("length", v2_api._provider_finish_reason(empty))

    def test_a_connection_that_cannot_be_called_is_not_called(self) -> None:
        """No key, no endpoint, no probe model: the answer says what
        is missing, and nothing is sent anywhere."""
        from app import v2_api

        calls: list = []

        def fake_probe(*args, **kwargs):
            calls.append(args)
            return 200, "ok", True

        with mock.patch.object(v2_api, "_probe_provider", fake_probe):
            r = self._client().post("/api/v2/connections/custom/test")
        self.assertEqual(200, r.status_code, r.text[:200])
        body = r.json()
        self.assertFalse(body["ok"])
        self.assertIsNone(body["status"])
        self.assertEqual(0, body["latency_ms"])
        self.assertIn("no API key", body["detail"])
        self.assertEqual([], calls)


if __name__ == "__main__":
    unittest.main()
