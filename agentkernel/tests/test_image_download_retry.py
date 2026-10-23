"""A download that fails ONCE is not a failed download.

The image deliverable path renders the picture with the provider and then
DOWNLOADS it from a CDN. The render is paid for; the download is a
network fetch of a URL that has already been paid for. Losing it to a
transient failure means the customer either pays twice for the same
picture or gets nothing at all.

Measured on the live deployment: the container resolves the image host
through Docker's embedded resolver, which forwards to the host's
resolver. That resolver intermittently answers "temporary failure in
name resolution" -- one failure in five resolutions in the same minute.
The rendered image was already on the CDN.

So the download is retried, a capped number of times. And only a
NETWORK-level failure is retried: a 404 means the file is not there, and
asking again will not make it appear.

These tests fail on the old code: the old ``download_to_file`` made
exactly ONE attempt.
"""
from __future__ import annotations

import asyncio
import io
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import mkdtemp

from agentkernel.model_client import RealModelClient


class _Response:
    """The little that ``urlopen`` has to give back."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


class ImageDownloadRetry(unittest.TestCase):
    def setUp(self) -> None:
        self._old_urlopen = urllib.request.urlopen
        self._old_sleep = asyncio.sleep
        self._slept = 0
        self._calls = 0
        self.dir = Path(mkdtemp(prefix="agent-corp-dl-"))

        async def _no_sleep(seconds: float) -> None:
            # The backoff is real in production; a unit test must not
            # spend seconds waiting for it.
            self._slept += 1

        asyncio.sleep = _no_sleep

    def tearDown(self) -> None:
        urllib.request.urlopen = self._old_urlopen
        asyncio.sleep = self._old_sleep

    def _patch(self, failures: int, error: Exception | None = None) -> None:
        def _urlopen(url, *a, **kw):  # noqa: ANN001
            self._calls += 1
            if self._calls <= failures:
                raise (error or urllib.error.URLError(
                    "<urlopen error [Errno -5] No address associated with hostname>"))
            return _Response(b"\x89PNG\r\n\x1a\n" + b"real image bytes")

        urllib.request.urlopen = _urlopen

    def test_a_transient_network_failure_is_retried(self) -> None:
        """The first attempt fails; the bytes are still there."""
        self._patch(failures=1)
        out = asyncio.run(RealModelClient().download_to_file(
            "https://cdn.example/image-0.png", str(self.dir / "image-0.png")))
        self.assertIsNone(out.get("error"),
                          "the download must survive one network failure: %s"
                          % out.get("error"))
        self.assertEqual(2, self._calls,
                         "the download must be retried exactly once here")
        self.assertTrue((self.dir / "image-0.png").is_file(),
                        "the bytes must be on disk")
        self.assertGreater(out.get("bytes") or 0, 0)

    def test_the_retry_is_capped(self) -> None:
        """A download that cannot work must STOP, not loop for ever."""
        self._patch(failures=99)
        out = asyncio.run(RealModelClient().download_to_file(
            "https://cdn.example/image-0.png", str(self.dir / "image-0.png")))
        self.assertIsNotNone(out.get("error"),
                             "a download that cannot work must report it")
        self.assertEqual(3, self._calls,
                         "the retry must be capped: every loop needs a cap")
        self.assertEqual(2, self._slept,
                         "the capped retry must pause between attempts")
        self.assertIsNone(out.get("path"))

    def test_a_missing_file_is_not_retried(self) -> None:
        """A 404 means the file is not there. Asking again is pointless."""
        def _urlopen(url, *a, **kw):  # noqa: ANN001
            self._calls += 1
            raise urllib.error.HTTPError(
                url, 404, "Not Found", {}, io.BytesIO(b""))

        urllib.request.urlopen = _urlopen
        out = asyncio.run(RealModelClient().download_to_file(
            "https://cdn.example/missing.png", str(self.dir / "missing.png")))
        self.assertIsNotNone(out.get("error"))
        self.assertEqual(1, self._calls,
                         "a 404 must not be retried: the file is not there")

    def test_a_good_download_still_works(self) -> None:
        """The old case still works: one call, the bytes on disk."""
        self._patch(failures=0)
        out = asyncio.run(RealModelClient().download_to_file(
            "https://cdn.example/image-0.png", str(self.dir / "image-0.png")))
        self.assertIsNone(out.get("error"))
        self.assertEqual(1, self._calls,
                         "a download that works must not be repeated")
        self.assertTrue((self.dir / "image-0.png").is_file())


if __name__ == "__main__":
    unittest.main()
