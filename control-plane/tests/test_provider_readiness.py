"""Which providers are LIVE in this deployment.

A silent provider outage looks exactly like a broken agent: the job is
submitted, the job never answers, and nothing on screen says "there is
no MiniMax key here" -- because nothing ever showed it.

The control plane already knows. The catalog knows every model and its
provider, and every company stores its own provider key (encrypted at
rest), so the whole provider surface is already known. It just never
said it out loud.

``GET /api/v2/providers`` says it out loud. What it says is PRESENCE,
never a secret: no key, no prefix of a key, no length of a key. So the
route is NOT owner-only -- but it is behind the global API key like
every other ``/api`` route.

These tests fail on the old code: the route did not exist, so every
one of them gets a 404 where it expects a 200.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import catalog as catalog_mod  # noqa: E402

API_KEY = "s3cret-key"

# The secret the fixture stores, encrypted, in one company's key. The
# response must never contain it -- not even a prefix of it.
SECRET = "sk-live-never-leak-this-0123456789"

# The provider env vars the control plane reads for a platform key.
# The tests control them, so the environment of the machine running
# the tests cannot decide what the endpoint says.
PROVIDER_ENV_VARS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GOOGLE_API_KEY",
    "MINIMAX_API_KEY",
    "CUSTOM_API_KEY",
)

KEYED_COMPANY = "co-with-key"
UNKEYED_COMPANY = "co-without-key"


class _Env:
    """Set environment variables for the duration of a block.

    The control plane reads its keys from the environment at REQUEST
    time, so the test has to control the environment -- not a module
    attribute that could be cached. ``None`` means "not set".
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


class _ProviderSurfaceCase(unittest.TestCase):
    """``GET /api/v2/providers`` through the real app, on a temp DB."""

    # Whether this class seeds companies. The empty deployment class
    # below inherits everything except the data.
    SEED = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        data = Path(cls.tmp.name)
        os.environ["AGENT_CORP_DATA"] = str(data)
        os.environ["AGENT_CORP_BOT_DB"] = str(data / "bot.sqlite")

        import app.bot_models as bm

        bm._bot_engine = None
        bm._bot_SessionLocal = None
        bm.get_bot_engine()

        import app.db as db

        # A fresh database for THIS class: a different data dir means
        # a different database, and the engine must not point at the
        # previous class's file.
        db._engine = None
        db._SessionLocal = None
        db._ScopedSession = None
        db.get_engine()

        # The app is imported HERE, not inside a test. Its boot-time
        # secrets loader exports whatever keys it finds into the
        # environment, so the tests have to control the environment
        # AFTER that loader has run -- not during it.
        from app.main import app

        cls.app = app

        # No keys in the environment unless a test says so, so the
        # machine this runs on cannot decide what the endpoint says.
        cls._saved_env: dict[str, str | None] = {}
        for name in (*PROVIDER_ENV_VARS, "AGENT_CORP_API_KEY",
                     "AGENT_CORP_API_KEY_FILE"):
            cls._saved_env[name] = os.environ.pop(name, None)

        if cls.SEED:
            cls._seed(db)

    @classmethod
    def _seed(cls, db) -> None:
        """Two companies: one with a provider key, one without."""
        from app import keys

        with db.make_session() as s:
            for company_id in (KEYED_COMPANY, UNKEYED_COMPANY):
                s.add(db.Company(
                    id=company_id, name=company_id,
                    volume_path=f"/data/{company_id}",
                    network_alias=company_id, status="running"))
            s.commit()

        with db.make_session() as s:
            for row in (
                # The company that HAS a key.
                db.CompanyModel(
                    company_id=KEYED_COMPANY, provider="minimax",
                    model_id="MiniMax-M3", capability="reasoning",
                    enabled=True, api_key_enc=keys.encrypt(SECRET)),
                db.CompanyModel(
                    company_id=KEYED_COMPANY, provider="anthropic",
                    model_id="claude-sonnet-4-6", capability="reasoning",
                    enabled=True, api_key_enc=keys.encrypt(SECRET)),
                # The company that has NO key.
                db.CompanyModel(
                    company_id=UNKEYED_COMPANY, provider="minimax",
                    model_id="MiniMax-M2.7", capability="reasoning",
                    enabled=True, api_key_enc=None),
                # A model the company has but has DISABLED: not a
                # model this deployment runs.
                db.CompanyModel(
                    company_id=UNKEYED_COMPANY, provider="minimax",
                    model_id="MiniMax-M2.5", capability="reasoning",
                    enabled=False, api_key_enc=None),
                # A model that is in the catalog.
                db.CompanyModel(
                    company_id=UNKEYED_COMPANY, provider="openai",
                    model_id="gpt-4o", capability="reasoning",
                    enabled=True, api_key_enc=None),
                # A model that is NOT in the catalog: not a model this
                # product offers, so not a model this deployment runs.
                db.CompanyModel(
                    company_id=UNKEYED_COMPANY, provider="openai",
                    model_id="gpt-from-the-future", capability="reasoning",
                    enabled=True, api_key_enc=None),
            ):
                s.add(row)
            s.commit()

    @classmethod
    def tearDownClass(cls) -> None:
        os.environ.pop("AGENT_CORP_DATA", None)
        os.environ.pop("AGENT_CORP_BOT_DB", None)
        for name, value in getattr(cls, "_saved_env", {}).items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        import app.bot_models as bm
        import app.db as db

        for mod in (bm, db):
            engine = getattr(mod, "_engine", None)
            if engine is not None:
                engine.dispose()
            for attr in ("_bot_engine", "_engine"):
                setattr(mod, attr, None)
            for attr in ("_SessionLocal", "_bot_SessionLocal"):
                setattr(mod, attr, None)
        db._ScopedSession = None
        cls.tmp.cleanup()

    # -- helpers ---------------------------------------------------------

    def _client(self):
        from fastapi.testclient import TestClient

        return TestClient(self.app)

    def _no_keys(self, **extra: str | None) -> _Env:
        """The environment of a deployment with no keys at all.

        ``extra`` overrides it -- that is how a test says "this
        provider HAS a platform key" or "the API is closed".
        """
        env: dict[str, str | None] = {name: None for name in PROVIDER_ENV_VARS}
        env["AGENT_CORP_API_KEY"] = None
        env["AGENT_CORP_API_KEY_FILE"] = None
        env.update(extra)
        return _Env(**env)

    def _surface(self) -> dict:
        """The provider surface, with nothing configured anywhere."""
        with self._no_keys():
            r = self._client().get("/api/v2/providers")
        self.assertEqual(200, r.status_code, r.text[:200])
        return r.json()

    def _by_provider(self, data: dict) -> dict:
        return {p["provider"]: p for p in data["providers"]}


class TestTheProviderSurface(_ProviderSurfaceCase):
    """The deployment that HAS companies."""

    # -- the route -------------------------------------------------------

    def test_the_route_needs_the_api_key_when_one_is_configured(self) -> None:
        """It is behind the global key like every other /api route."""
        with self._no_keys(AGENT_CORP_API_KEY=API_KEY):
            client = self._client()
            r = client.get("/api/v2/providers")
            self.assertEqual(401, r.status_code, r.text[:200])
            self.assertNotIn(API_KEY, r.text)
            r = client.get("/api/v2/providers", headers={"X-API-Key": API_KEY})
            self.assertEqual(200, r.status_code, r.text[:200])

    def test_the_route_is_not_owner_only(self) -> None:
        """It reveals PRESENCE, not a secret. Presence is not a secret."""
        from app import auth

        self.assertNotIn("/api/v2/providers", auth.OWNER_ONLY_PATHS)
        with self._no_keys(AGENT_CORP_API_KEY=API_KEY):
            r = self._client().get("/api/v2/providers",
                                   headers={"X-API-Key": API_KEY})
        self.assertEqual(200, r.status_code, r.text[:200])

    def test_the_shape_is_the_contract(self) -> None:
        data = self._surface()
        self.assertEqual({"providers", "any_provider_ready"}, set(data))
        self.assertIsInstance(data["providers"], list)
        self.assertIsInstance(data["any_provider_ready"], bool)
        for provider in data["providers"]:
            self.assertEqual(
                {"provider", "platform_key", "companies", "models",
                 "companies_with_key"}, set(provider))
            self.assertIsInstance(provider["provider"], str)
            self.assertIsInstance(provider["platform_key"], bool)
            self.assertIsInstance(provider["companies"], int)
            self.assertIsInstance(provider["companies_with_key"], list)
            self.assertIsInstance(provider["models"], list)
            for model in provider["models"]:
                self.assertEqual({"model_id", "capability", "enabled"},
                                 set(model))

    # -- the provider list -----------------------------------------------

    def test_every_provider_in_the_catalog_is_named(self) -> None:
        """The catalog is the source of truth, not a list of four."""
        data = self._surface()
        names = [p["provider"] for p in data["providers"]]
        self.assertEqual(sorted(catalog_mod.all_providers()), names)
        self.assertIn("xai", names)
        self.assertIn("minimax", names)
        self.assertGreater(len(names), 4)

    def test_the_providers_are_sorted(self) -> None:
        data = self._surface()
        names = [p["provider"] for p in data["providers"]]
        self.assertEqual(sorted(names), names)

    # -- the platform key ------------------------------------------------

    def test_the_platform_key_follows_the_environment(self) -> None:
        """The platform key is the env var the RUNTIME reads."""
        with self._no_keys(MINIMAX_API_KEY="platform-key-for-minimax"):
            r = self._client().get("/api/v2/providers")
        self.assertEqual(200, r.status_code, r.text[:200])
        by_provider = self._by_provider(r.json())
        self.assertTrue(by_provider["minimax"]["platform_key"])
        self.assertFalse(by_provider["openai"]["platform_key"])
        self.assertFalse(by_provider["anthropic"]["platform_key"])

    def test_without_a_platform_key_the_provider_is_not_ready(self) -> None:
        data = self._surface()
        by_provider = self._by_provider(data)
        self.assertFalse(by_provider["minimax"]["platform_key"])

    # -- the companies ---------------------------------------------------

    def test_a_company_with_a_key_is_listed(self) -> None:
        data = self._surface()
        by_provider = self._by_provider(data)
        self.assertEqual([KEYED_COMPANY],
                         by_provider["minimax"]["companies_with_key"])
        self.assertEqual([KEYED_COMPANY],
                         by_provider["anthropic"]["companies_with_key"])

    def test_a_company_without_a_key_is_not_listed(self) -> None:
        data = self._surface()
        by_provider = self._by_provider(data)
        self.assertEqual([], by_provider["openai"]["companies_with_key"])
        self.assertNotIn(UNKEYED_COMPANY,
                         by_provider["minimax"]["companies_with_key"])

    def test_the_company_count_is_per_provider(self) -> None:
        data = self._surface()
        by_provider = self._by_provider(data)
        self.assertEqual(2, by_provider["minimax"]["companies"])
        self.assertEqual(1, by_provider["anthropic"]["companies"])
        self.assertEqual(1, by_provider["openai"]["companies"])
        self.assertEqual(0, by_provider["xai"]["companies"])

    # -- the models ------------------------------------------------------

    def test_the_models_are_the_enabled_ones(self) -> None:
        """A model the company has but has disabled is not a model the
        deployment runs."""
        data = self._surface()
        by_provider = self._by_provider(data)
        model_ids = [m["model_id"] for m in by_provider["minimax"]["models"]]
        self.assertEqual(["MiniMax-M2.7", "MiniMax-M3"], model_ids)
        self.assertNotIn("MiniMax-M2.5", model_ids)

    def test_a_model_outside_the_catalog_is_not_offered(self) -> None:
        data = self._surface()
        by_provider = self._by_provider(data)
        model_ids = [m["model_id"] for m in by_provider["openai"]["models"]]
        self.assertEqual(["gpt-4o"], model_ids)

    def test_the_models_carry_their_capability(self) -> None:
        data = self._surface()
        by_provider = self._by_provider(data)
        for model in by_provider["minimax"]["models"]:
            self.assertEqual("reasoning", model["capability"])
            self.assertTrue(model["enabled"])

    # -- the secrets -----------------------------------------------------

    def test_the_response_never_contains_a_key(self) -> None:
        """Presence, not the key. Not even a prefix of it."""
        with self._no_keys():
            r = self._client().get("/api/v2/providers")
        self.assertEqual(200, r.status_code, r.text[:200])
        body = r.text
        self.assertNotIn(SECRET, body)
        self.assertNotIn(SECRET[:8], body)
        self.assertNotIn("api_key", body)

    # -- readiness -------------------------------------------------------

    def test_a_company_with_a_key_means_something_is_ready(self) -> None:
        data = self._surface()
        self.assertTrue(data["any_provider_ready"])


class TestAnEmptyDeployment(_ProviderSurfaceCase):
    """A deployment with no companies at all."""

    SEED = False

    def test_no_companies_is_not_an_error(self) -> None:
        """An empty deployment is a valid answer, not a 500."""
        with self._no_keys():
            r = self._client().get("/api/v2/providers")
        self.assertEqual(200, r.status_code, r.text[:200])
        data = r.json()
        # The catalog still names every provider -- that IS the surface
        # -- but no provider has a company, a model or a key.
        self.assertEqual([], [p for p in data["providers"] if p["companies"]])
        for provider in data["providers"]:
            self.assertEqual(0, provider["companies"])
            self.assertEqual([], provider["models"])
            self.assertEqual([], provider["companies_with_key"])
        self.assertFalse(data["any_provider_ready"])


if __name__ == "__main__":
    unittest.main()
