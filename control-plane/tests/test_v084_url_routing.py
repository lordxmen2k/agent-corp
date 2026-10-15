"""Tests for v0.8.4 company URL routing.

The control plane used to hardcode `http://localhost:{container_port}`
to reach the company, which only works when the control plane and
the company share a host loopback. In Docker mode (and in subprocess-
inside-docker mode, which is what runs on the user's machine), the
company is on the control plane CONTAINER's loopback — not the
host's, and not the browser's.

The fix: docker_ops.spawn_company_container records the reachable
URL on the Company row (base_url) and every endpoint in main.py
that needs to talk to the company uses `_company_base_url(c)` instead
of hardcoded localhost.

These tests pin the behavior at the helper layer so future code
doesn't regress to the localhost assumption.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

# Make sure the control-plane package is importable
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "agentkernel"))


class _FakeCompany:
    """Minimal Company-shaped stand-in for testing the URL helper
    without bringing up SQLAlchemy."""
    def __init__(self, base_url: str, container_port: int):
        self.base_url = base_url
        self.container_port = container_port


def _require_app():
    """Skip the test if the control-plane dependencies aren't installed.

    This mirrors the behavior in tests/test_smoke.py — the user runs
    the full suite inside the docker image where fastapi, sqlalchemy,
    etc. are all available. The sandbox can't pip install them."""
    try:
        import fastapi  # noqa
        import sqlalchemy  # noqa
    except ImportError as e:
        raise unittest.SkipTest(f"control-plane deps not installed: {e}")


class TestCompanyBaseUrl(unittest.TestCase):

    def setUp(self):
        _require_app()
        os.environ.setdefault("AGENT_CORP_DATA", "/tmp/agent-corp-test-v084")
        # Import lazily so test_smoke's setUp can run first if both
        # are collected by the runner. The control-plane package is
        # named `app` (see pyproject.toml: include = ["app*"]).
        from app.main import _company_base_url
        self._company_base_url = _company_base_url

    def test_docker_mode_uses_network_alias(self):
        c = _FakeCompany(
            base_url="http://company-9de050f39279:43739",
            container_port=43739,
        )
        self.assertEqual(
            self._company_base_url(c),
            "http://company-9de050f39279:43739",
        )

    def test_subprocess_mode_uses_localhost(self):
        c = _FakeCompany(
            base_url="http://localhost:43739",
            container_port=43739,
        )
        self.assertEqual(
            self._company_base_url(c),
            "http://localhost:43739",
        )

    def test_legacy_row_falls_back_to_localhost(self):
        # Rows created before v0.8.4 have base_url="". The helper
        # must still produce a usable URL (localhost:{port} is the
        # right answer for the subprocess-on-host dev case).
        c = _FakeCompany(base_url="", container_port=43739)
        self.assertEqual(
            self._company_base_url(c),
            "http://localhost:43739",
        )


class TestDockerOpsBaseUrl(unittest.TestCase):
    """docker_ops._company_url() is the source of truth for the URL
    stored on the company. Pin its two branches."""

    def setUp(self):
        _require_app()
        from app import docker_ops
        self.docker_ops = docker_ops

    def test_docker_url_uses_network_alias(self):
        url = self.docker_ops._company_url("company-abc123", 43739, "docker")
        self.assertEqual(url, "http://company-abc123:43739")

    def test_subprocess_url_uses_localhost(self):
        url = self.docker_ops._company_url("company-abc123", 43739, "subprocess")
        self.assertEqual(url, "http://localhost:43739")


class TestContainerInfoHasBaseUrl(unittest.TestCase):
    """The ContainerInfo dataclass must accept a base_url. New code
    always sets it; the default is "" so old call sites that don't
    set it still work (and the helper falls back to localhost)."""

    def test_default_base_url_is_empty(self):
        _require_app()
        from app.docker_ops import ContainerInfo
        info = ContainerInfo(
            container_id="subprocess-1234",
            network_alias="company-abc",
            port=43739,
            backend="subprocess",
        )
        self.assertEqual(info.base_url, "")

    def test_explicit_base_url(self):
        _require_app()
        from app.docker_ops import ContainerInfo
        info = ContainerInfo(
            container_id="docker-abc",
            network_alias="company-abc",
            port=43739,
            backend="docker",
            base_url="http://company-abc:43739",
        )
        self.assertEqual(info.base_url, "http://company-abc:43739")


if __name__ == "__main__":
    unittest.main()
