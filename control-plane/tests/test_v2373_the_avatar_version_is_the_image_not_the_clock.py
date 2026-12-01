"""THE AVATAR'S VERSION IS THE IMAGE, NOT THE CLOCK (v2.2.373).

Found LIVE on the operator's own machine, 2026-11-30, while releasing the
import gate: the v2.2.373 CI run went red on ONE test --
``test_a_replaced_avatar_gets_a_new_version`` -- and the test was right
to complain.

WHAT HAPPENED
-------------

The avatar's cache-busting version was the file's **mtime**::

    out[key] = f"/api/v2/avatars/{key}/image?v={mtime:.3f}"

and the image is served with::

    Cache-Control: public, max-age=31536000, immutable

-- a YEAR. So the version has to change when the image changes, or the
browser keeps showing the OLD portrait for a year.

But the filesystem cannot resolve an mtime finely enough to tell two
writes apart. Measured on this machine, 2026-11-30::

    collisions in 200 rapid writes: 146

So replacing an avatar could leave the map's URL EXACTLY as it was, and
the browser -- which is told to cache that URL for a year -- would never
ask again. The uploaded portrait would not appear.

The shipped test measured the clock and not the image, so it was flaky
in exactly the same way the product was: it failed whenever the two
uploads landed in the same tick.

There was a second answer to the same question, too: the upload
response used ``time.time()`` and the map used the file's mtime. Two
readers of one contract, and they were not the same reader.

THE RULE
--------

**The version is a hash of the image's BYTES.** It changes exactly when
the image changes and never otherwise, and the same bytes always get
the same URL -- which is what an immutable cache wants.

These tests fail on the old tree on the ASSERTION, and they fail
DETERMINISTICALLY: the collision is forced with ``os.utime``, so the
old tree fails every time and not once in a while.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# A 1x1 PNG and a 1x1 GIF, real bytes.
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)
GIF = (b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9"
       b"\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02"
       b"\x02D\x01\x00;")

#: One fixed instant for both files. The old tree read the version from
#: the mtime, so this is the collision it could not see.
THE_SAME_INSTANT = 1_700_000_000.0


class TestTheVersion(unittest.TestCase):
    """THE VERSION IS A HASH OF THE IMAGE, NOT OF THE CLOCK."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        self.addCleanup(self._restore_env)
        self.addCleanup(self.tmp.cleanup)

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old

    def _reader(self):
        """The ONE reader of "what version is this image?".

        Looked up at run time, never imported directly: a test that
        fails on a missing ATTRIBUTE proves nothing about the fix, so
        the test fails on the ASSERTION instead.
        """
        from app import avatars
        reader = getattr(avatars, "version_for", None)
        self.assertIsNotNone(
            reader,
            "the control plane needs ONE reader of what version an image "
            "is: the upload response and the map must agree")
        return reader

    def test_two_images_with_the_same_mtime_get_different_versions(self) -> None:
        """THE DEFECT, FORCED SO IT CANNOT BE MISSED.

        The two files are given the SAME mtime, which is what the
        filesystem does on its own 146 times in 200 writes. A version
        read from the clock cannot tell them apart; a version read from
        the image can.
        """
        from app import avatars
        version_for = self._reader()
        d = avatars.ensure_dir()
        (d / "One.png").write_bytes(PNG)
        (d / "Two.gif").write_bytes(GIF)
        for name in ("One.png", "Two.gif"):
            os.utime(d / name, (THE_SAME_INSTANT, THE_SAME_INSTANT))
        versions = {name: version_for(d / name)
                    for name in ("One.png", "Two.gif")}
        self.assertNotEqual(
            versions["One.png"], versions["Two.gif"],
            "two different images share one mtime and were given one "
            "version: the browser is told to cache the first for a YEAR, "
            "so the second never appears")

    def test_the_same_image_always_gets_the_same_version(self) -> None:
        """The other half: the same bytes get the same URL, every time."""
        from app import avatars
        version_for = self._reader()
        d = avatars.ensure_dir()
        (d / "One.png").write_bytes(PNG)
        first = version_for(d / "One.png")
        os.utime(d / "One.png", (THE_SAME_INSTANT, THE_SAME_INSTANT))
        second = version_for(d / "One.png")
        self.assertEqual(first, second,
                         "the version is a hash of the image, so the same "
                         "image always gets the same URL: that is what an "
                         "immutable cache wants")

    def test_the_map_and_the_upload_agree_on_the_version(self) -> None:
        """ONE READER OF "WHAT VERSION IS THIS IMAGE?".

        The upload response and the map are two answers to one
        question. The upload used the wall clock and the map used the
        file's mtime, so they could disagree.
        """
        from app import avatars
        version_for = self._reader()
        name, _ctype = avatars.save_avatar("Copywriter", PNG)
        version = version_for(avatars.path_for(name))
        listed = {k: v for k, _f, v in avatars.list_files()}
        self.assertEqual(version, listed.get("Copywriter"),
                         "the map's version and the upload's version must be "
                         "the same answer: they are the same question")


class TestTheApi(unittest.TestCase):
    """THE CUSTOMER SEES THE NEW IMAGE AT ONCE."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        from fastapi.testclient import TestClient
        from app.main import app
        # The API is OPEN in this test, and it says so: the key is
        # cleared, so the mode does not depend on which test file ran
        # before this one and left the environment behind.
        #
        # The key is cleared AFTER the app is imported, and the order
        # matters: importing the app runs the control plane's secrets
        # loader, and that loader treats an EMPTY key as "not set" and
        # lets the file win. Clear the key first and the loader puts
        # the operator's real key straight back, and every call here is
        # a 401 -- which is exactly how this test failed the first
        # time, with a KeyError on a body that said "unauthorized".
        self._old_key = os.environ.get("AGENT_CORP_API_KEY")
        self._old_key_file = os.environ.get("AGENT_CORP_API_KEY_FILE")
        os.environ["AGENT_CORP_API_KEY"] = ""
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)
        self.client = TestClient(app)
        self.addCleanup(self._restore_env)
        self.addCleanup(self._release_engines)
        self.addCleanup(self.tmp.cleanup)

    def _release_engines(self) -> None:
        # The control plane keeps a SQLite engine open on the data
        # directory, in WAL mode, so Windows still holds the file after
        # the test. Release the engines and the scoped sessions; the
        # temp directory cleanup tolerates whatever is left.
        from app import bot_models, db
        for engine in (getattr(bot_models, "_bot_engine", None),
                       getattr(db, "_engine", None)):
            if engine is not None:
                try:
                    engine.dispose()
                except Exception:  # noqa: BLE001
                    pass
        bot_models._bot_engine = None
        bot_models._bot_SessionLocal = None
        db._engine = None
        db._SessionLocal = None
        db._ScopedSession = None

    def _restore_env(self) -> None:
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        if self._old_key is None:
            os.environ.pop("AGENT_CORP_API_KEY", None)
        else:
            os.environ["AGENT_CORP_API_KEY"] = self._old_key
        if self._old_key_file is None:
            os.environ.pop("AGENT_CORP_API_KEY_FILE", None)
        else:
            os.environ["AGENT_CORP_API_KEY_FILE"] = self._old_key_file

    def _freeze_the_clock(self) -> None:
        """Put the stored image's mtime at ONE fixed instant.

        The old tree read the version from the clock, so this is the
        collision it could not see. Forcing it here makes the RED
        DETERMINISTIC: the old tree answers with the frozen instant
        every time instead of losing a race against two writes.
        """
        from app import avatars
        for p in avatars.avatars_dir().glob("Copywriter.*"):
            os.utime(p, (THE_SAME_INSTANT, THE_SAME_INSTANT))

    def test_a_replaced_avatar_gets_a_new_version_every_time(self) -> None:
        """THE SHIPPED TEST, BUT IT CANNOT GO FLAKY NOW.

        The old test failed whenever the two uploads landed in the same
        clock tick -- which is most of the time on this machine. It
        failed once in the v2.2.373 CI run and then passed again, and a
        gate that goes red on good builds is a gate nobody trusts.
        """
        client = self.client
        client.post("/api/v2/avatars/Copywriter", content=PNG)
        self._freeze_the_clock()
        first = client.get("/api/v2/avatars").json()["avatars"]["Copywriter"]
        client.post("/api/v2/avatars/Copywriter", content=GIF)
        self._freeze_the_clock()
        second = client.get("/api/v2/avatars").json()["avatars"]["Copywriter"]
        self.assertNotEqual(first, second,
                            "the replaced avatar kept its version, so the "
                            "browser keeps the old portrait for a year")

    def test_the_upload_response_carries_the_maps_version(self) -> None:
        client = self.client
        posted = client.post("/api/v2/avatars/Copywriter", content=PNG)
        self.assertEqual(200, posted.status_code, posted.text)
        self._freeze_the_clock()
        listed = client.get("/api/v2/avatars").json()["avatars"]["Copywriter"]
        self.assertEqual(listed, posted.json()["url"],
                         "the upload hands out one URL and the map hands "
                         "out another for the same image")


if __name__ == "__main__":
    unittest.main()
