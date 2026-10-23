"""The eval rubric has to be IN the control-plane image.

The score endpoint (``GET /api/v2/threads/{id}/score``) loads the
rubric from ``/app/evals/rubric.py`` -- the control plane lives at
``/app/app``, so ``_evals_dir()`` looks for the eval set there. The
image built from ``control-plane/Dockerfile`` used to copy the
kernel, the control plane and the company image into the image, and
NOT the ``evals`` directory.

So in the deployed product ``_rubric()`` returned ``None``, and EVERY
live job answered::

    {"scored": false, "score": null, "band": "unscored"}

The quality panel could not measure anything, and nothing said so:
the panel said "Not scored yet", which looks like a job that has not
finished.

This is a deployment regression, so it is pinned here: the Dockerfile
is read, not built, because building the image needs Docker and a
network and the thing that broke is a missing ``COPY`` line.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = REPO_ROOT / "control-plane" / "Dockerfile"


def _copy_lines(text: str) -> list[tuple[str, str]]:
    """The ``COPY <source> <dest>`` instructions, as (source, dest)."""
    out: list[tuple[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if not parts or parts[0].upper() != "COPY":
            continue
        if len(parts) < 3:
            continue
        out.append((parts[1], parts[2]))
    return out


class TestTheImageShipsTheRubric(unittest.TestCase):
    def test_the_dockerfile_exists(self) -> None:
        self.assertTrue(DOCKERFILE.is_file(), DOCKERFILE)

    def test_the_evals_directory_is_copied_into_the_image(self) -> None:
        """The rubric has to be at /app/evals for the score endpoint to
        find it."""
        text = DOCKERFILE.read_text(encoding="utf-8")
        copies = _copy_lines(text)
        self.assertTrue(
            any(src.rstrip("/") == "evals" and dst.rstrip("/") == "/app/evals"
                for src, dst in copies),
            f"the Dockerfile copies no evals directory into /app/evals; "
            f"its COPY lines are {copies}")

    def test_the_image_says_why(self) -> None:
        """A missing COPY line is invisible until the panel says
        "Not scored yet" for every job. The reason belongs next to the
        line."""
        text = DOCKERFILE.read_text(encoding="utf-8")
        self.assertIn("/app/evals", text)
        self.assertTrue(
            re.search(r"rubric", text, re.IGNORECASE),
            "the Dockerfile does not say why the rubric has to be there")
        self.assertTrue(
            re.search(r"score|scored|unscored", text, re.IGNORECASE),
            "the Dockerfile does not say what the endpoint does without it")

    def test_the_build_context_is_the_repository_root(self) -> None:
        """The COPY source is relative to the build context, so the
        context has to be the repository root for ``evals`` to mean
        the eval set."""
        compose = REPO_ROOT / "docker-compose.yml"
        if not compose.is_file():
            self.skipTest("no docker-compose.yml in this checkout")
        text = compose.read_text(encoding="utf-8")
        self.assertIn("context: .", text)


if __name__ == "__main__":
    unittest.main()
