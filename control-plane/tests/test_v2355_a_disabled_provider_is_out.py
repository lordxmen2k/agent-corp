"""A DISABLED PROVIDER IS OUT.

v2.2.355. The product has a switch: a connection is enabled or
disabled. The control plane delivers the key and the endpoint of an
ENABLED connection to the company -- and nothing at all for a DISABLED
one.

That was the rule on paper. In the code, the registry could only ADD,
and the company's environment was INHERITED from the control plane, so
the deployment's key for a provider the operator had switched off was
still in the company's environment when it started. The product said
"disabled" and the company went on calling the cloud.

So a disabled provider reached the company in three ways, and all three
are closed here:

  * the deployment's key (inherited from the control plane);
  * the connection's own key and endpoint;
  * the COMPANY'S OWN key -- a provider the operator took out of the
    deployment is out of the deployment, not only out of the
    connection. The company's own key still wins among the keys that
    ARE wired.

And the connection's MODEL travels with the rest of the connection: the
kernel asks the local wire for the model the operator named, so the
name has to reach the company.

These tests fail on the old tree, on ASSERTIONS: the old tree left the
disabled provider's key in the company's environment, and it never
delivered the model at all.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from app import connections as connections_mod
except ImportError:  # pragma: no cover - a tree without the rules
    connections_mod = None

SECRET = "sk-live-never-leak-this-0123456789"

PROVIDER_ENV_VARS = (
    "MINIMAX_API_KEY",
    "MINIMAX_BASE_URL",
    "CUSTOM_API_KEY",
    "CUSTOM_BASE_URL",
    "CUSTOM_PROBE_MODEL",
)

AUTH_ENV_VARS = (
    "AGENT_CORP_API_KEY",
    "AGENT_CORP_API_KEY_FILE",
    "AGENT_CORP_SECRETS_FILE",
    "AGENT_CORP_SECRETS_HOST",
)

_APP = None


def _the_app():
    """The control plane's app, imported once.

    The app is imported HERE and not at the top of the file, because
    its boot-time secrets loader exports whatever keys it finds in
    config/secrets.env into the environment. The tests have to control
    the environment AFTER that loader has run -- not during it -- or the
    machine this runs on decides what the endpoints say.
    """
    global _APP
    if _APP is None:
        from app.main import app

        _APP = app
        for name in (*PROVIDER_ENV_VARS, *AUTH_ENV_VARS):
            os.environ.pop(name, None)
    return _APP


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


class _ConnectionsCase(unittest.TestCase):
    """The real control plane, on a throwaway database."""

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

    def _rules(self):
        """The rules module.

        On a tree without it the failure has to be an ASSERTION, not an
        import error at collection time.
        """
        self.assertIsNotNone(
            connections_mod,
            "app.connections does not exist: this tree has no connection rules")
        return connections_mod

    def _set_key(self, provider: str, key: str = SECRET):
        r = self._client().put(f"/api/v2/connections/{provider}/key",
                               json={"key": key})
        self.assertEqual(200, r.status_code, r.text[:200])
        return r

    def _disable(self, provider: str):
        r = self._client().patch(f"/api/v2/connections/{provider}",
                                 json={"enabled": False})
        self.assertEqual(200, r.status_code, r.text[:200])
        return r


class TestADisabledProviderIsOut(_ConnectionsCase):
    """The switch has to be a switch."""

    def test_the_deployment_s_key_does_not_reach_a_disabled_provider(self) -> None:
        """The company's environment was INHERITED from the control
        plane. The deployment's key for a provider the operator
        switched off was in it already."""
        from app import docker_ops

        self._disable("minimax")
        env = {"MINIMAX_API_KEY": "deployment-key",
               "MINIMAX_BASE_URL": "https://api.minimax.io/v1"}
        docker_ops._apply_connection_registry(env)
        self.assertNotIn("MINIMAX_API_KEY", env,
                         "the deployment's key reached a provider the "
                         "operator disabled")
        self.assertNotIn("MINIMAX_BASE_URL", env,
                         "the endpoint reached a provider the operator "
                         "disabled")

    def test_the_connection_s_own_key_does_not_reach_a_disabled_provider(self) -> None:
        from app import docker_ops

        self._set_key("minimax")
        self._disable("minimax")
        env: dict[str, str] = {}
        docker_ops._apply_connection_registry(env)
        self.assertNotIn("MINIMAX_API_KEY", env)
        self.assertNotIn("MINIMAX_BASE_URL", env)

    def test_the_company_s_own_key_goes_with_the_provider(self) -> None:
        """A provider the operator took out of the deployment is out of
        the deployment, not only out of the connection."""
        from app import docker_ops

        self._disable("minimax")
        env = {"MINIMAX_API_KEY": "the-company's-own-key"}
        docker_ops._apply_connection_registry(env, {"MINIMAX_API_KEY"})
        self.assertNotIn("MINIMAX_API_KEY", env)

    def test_a_disabled_local_wire_takes_its_endpoint_with_it(self) -> None:
        from app import docker_ops

        self._client().post("/api/v2/connections",
                             json={"provider": "custom",
                                   "base_url": "http://local.test/v1",
                                   "key": "local-secret-value"})
        self._disable("custom")
        env = {"CUSTOM_API_KEY": "deployment-key",
               "CUSTOM_BASE_URL": "http://local.test/v1"}
        docker_ops._apply_connection_registry(env)
        self.assertNotIn("CUSTOM_API_KEY", env)
        self.assertNotIn("CUSTOM_BASE_URL", env)

    def test_an_enabled_provider_still_reaches_the_company(self) -> None:
        """The switch is a switch, not a wall."""
        from app import docker_ops

        self._set_key("minimax")
        env = {"MINIMAX_API_KEY": "deployment-key"}
        docker_ops._apply_connection_registry(env)
        self.assertEqual(SECRET, env["MINIMAX_API_KEY"])


class TestTheConnectionDeliversItsModel(_ConnectionsCase):
    """The model the connection serves travels with the connection."""

    def test_the_model_reaches_the_company(self) -> None:
        """The kernel asks the local wire for the model the operator
        named. A name that does not reach the company is a name the
        kernel cannot use."""
        rules = self._rules()
        self._client().patch("/api/v2/connections/custom",
                             json={"base_url": "http://local.test/v1",
                                   "probe_model": "Ornith-1.5-9B-Q6_K.gguf"})
        env = rules.spawn_env()
        self.assertEqual("Ornith-1.5-9B-Q6_K.gguf",
                         env.get("CUSTOM_PROBE_MODEL"))

    def test_a_disabled_connection_delivers_no_model(self) -> None:
        rules = self._rules()
        self._client().patch("/api/v2/connections/custom",
                             json={"base_url": "http://local.test/v1",
                                   "probe_model": "Ornith-1.5-9B-Q6_K.gguf"})
        self._disable("custom")
        env = rules.spawn_env()
        self.assertNotIn("CUSTOM_PROBE_MODEL", env)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
