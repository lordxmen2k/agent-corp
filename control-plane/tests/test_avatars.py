"""Tests for custom bot avatars (v2.1).

The contract:
- a portrait is keyed by the PORTRAIT KEY (the name the drawn portraits
  are organised by), so the team list, a thread's crew strip and the
  conversation feed all resolve to the same picture;
- the format is decided by the file's MAGIC BYTES, never by the
  content type the client claims;
- SVG is refused: it is a scriptable document and it is served from the
  dashboard's own origin;
- the key can never escape the avatars directory;
- what is served back says ``nosniff`` and sandboxes itself.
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
GIF = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
SVG = b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"


class TestAvatarStorage(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name

    def tearDown(self) -> None:
        # The control plane keeps a SQLite engine open on the data
        # directory. Release it, or the temp directory cannot be
        # removed on Windows (the file is still in use).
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
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        self.tmp.cleanup()

    def test_a_png_is_accepted(self) -> None:
        from app import avatars
        name, ctype = avatars.save_avatar("Copywriter", PNG)
        self.assertTrue(name.endswith(".png"))
        self.assertEqual(ctype, "image/png")

    def test_the_format_comes_from_the_bytes_not_the_claim(self) -> None:
        """A file that says it is a PNG but is really HTML is not an
        image, and it must not be stored."""
        from app import avatars
        with self.assertRaises(ValueError):
            avatars.save_avatar("Evil", b"<html><script>alert(1)</script></html>")

    def test_svg_is_refused(self) -> None:
        from app import avatars
        with self.assertRaises(ValueError) as cm:
            avatars.save_avatar("Evil", SVG)
        self.assertIn("SVG", str(cm.exception))

    def test_an_empty_file_is_refused(self) -> None:
        from app import avatars
        with self.assertRaises(ValueError):
            avatars.save_avatar("Empty", b"")

    def test_an_oversized_file_is_refused(self) -> None:
        from app import avatars
        with self.assertRaises(ValueError):
            avatars.save_avatar("Big", PNG + b"\x00" * (avatars.MAX_AVATAR_BYTES + 10))

    def test_a_key_cannot_escape_the_directory(self) -> None:
        from app import avatars
        for bad in ("../etc/passwd", "a/b", "..", "a\\b", "", "x" * 100):
            with self.assertRaises(ValueError, msg=f"accepted {bad!r}"):
                avatars.safe_key(bad)

    def test_a_path_outside_the_directory_is_refused(self) -> None:
        from app import avatars
        with self.assertRaises(ValueError):
            avatars.path_for("../../etc/passwd")

    def test_replacing_an_avatar_removes_the_old_file(self) -> None:
        from app import avatars
        avatars.save_avatar("Copywriter", PNG)
        avatars.save_avatar("Copywriter", GIF)
        files = [f for _k, f, _m in avatars.list_files() if _k == "Copywriter"]
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].endswith(".gif"))

    def test_delete_removes_the_avatar(self) -> None:
        from app import avatars
        avatars.save_avatar("Copywriter", PNG)
        self.assertTrue(avatars.delete_avatar("Copywriter"))
        self.assertEqual(avatars.list_files(), [])

    def test_the_file_lives_beside_the_data_volume(self) -> None:
        from app import avatars
        avatars.save_avatar("Copywriter", PNG)
        self.assertTrue(str(avatars.path_for("Copywriter.png")).startswith(self.tmp.name))


class TestAvatarApi(unittest.TestCase):
    """The HTTP contract."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = os.environ.get("AGENT_CORP_DATA")
        os.environ["AGENT_CORP_DATA"] = self.tmp.name
        from fastapi.testclient import TestClient
        from app.main import app
        # The API is OPEN here, and the test says so instead of
        # depending on which file happened to run before it and left
        # the environment behind (v2.2.373).
        #
        # The key is cleared AFTER the app is imported, and the order
        # matters: importing the app runs the control plane's secrets
        # loader, and that loader treats an EMPTY key as "not set" and
        # lets the file win. Clear the key first and the loader puts
        # the operator's real key straight back, and every call in this
        # class is a 401. Measured: this file alone failed 12 of its
        # 22 tests on the tree before v2.2.373.
        self._old_key = os.environ.get("AGENT_CORP_API_KEY")
        self._old_key_file = os.environ.get("AGENT_CORP_API_KEY_FILE")
        os.environ["AGENT_CORP_API_KEY"] = ""
        os.environ.pop("AGENT_CORP_API_KEY_FILE", None)
        self.client = TestClient(app)

    def tearDown(self) -> None:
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
        if self._old is None:
            os.environ.pop("AGENT_CORP_DATA", None)
        else:
            os.environ["AGENT_CORP_DATA"] = self._old
        for name, value in (("AGENT_CORP_API_KEY", self._old_key),
                            ("AGENT_CORP_API_KEY_FILE", self._old_key_file)):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.tmp.cleanup()

    def test_the_map_is_empty_to_start_with(self) -> None:
        r = self.client.get("/api/v2/avatars")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["avatars"], {})

    def test_an_upload_appears_in_the_map(self) -> None:
        r = self.client.post("/api/v2/avatars/Copywriter", content=PNG)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["key"], "Copywriter")
        self.assertEqual(body["content_type"], "image/png")
        m = self.client.get("/api/v2/avatars").json()["avatars"]
        self.assertIn("Copywriter", m)
        self.assertTrue(m["Copywriter"].startswith("/api/v2/avatars/Copywriter/image"))

    def test_the_image_is_served_back(self) -> None:
        self.client.post("/api/v2/avatars/Copywriter", content=PNG)
        r = self.client.get("/api/v2/avatars/Copywriter/image")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, PNG)
        self.assertEqual(r.headers["content-type"], "image/png")

    def test_the_image_is_served_as_an_image_and_nothing_else(self) -> None:
        """It is served from the dashboard's own origin, so it must not
        be sniffable as anything but an image."""
        self.client.post("/api/v2/avatars/Copywriter", content=PNG)
        r = self.client.get("/api/v2/avatars/Copywriter/image")
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")
        self.assertIn("sandbox", r.headers.get("content-security-policy", ""))

    def test_a_non_image_is_refused(self) -> None:
        r = self.client.post("/api/v2/avatars/Evil", content=b"<html>nope</html>")
        self.assertEqual(r.status_code, 400)

    def test_svg_is_refused_over_http(self) -> None:
        r = self.client.post("/api/v2/avatars/Evil", content=SVG)
        self.assertEqual(r.status_code, 400)
        self.assertIn("SVG", r.json()["detail"])

    def test_an_oversized_upload_is_refused(self) -> None:
        from app import avatars
        r = self.client.post("/api/v2/avatars/Big",
                             content=PNG + b"\x00" * avatars.MAX_AVATAR_BYTES)
        self.assertEqual(r.status_code, 413)

    def test_a_traversal_key_is_refused(self) -> None:
        r = self.client.post("/api/v2/avatars/..%2F..%2Fetc%2Fpasswd", content=PNG)
        self.assertIn(r.status_code, (400, 404))

    def test_an_unknown_portrait_is_a_404(self) -> None:
        r = self.client.get("/api/v2/avatars/Nobody/image")
        self.assertEqual(r.status_code, 404)

    def test_delete_resets_to_the_drawn_portrait(self) -> None:
        self.client.post("/api/v2/avatars/Copywriter", content=PNG)
        r = self.client.delete("/api/v2/avatars/Copywriter")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["removed"])
        self.assertEqual(self.client.get("/api/v2/avatars").json()["avatars"], {})

    def test_deleting_a_portrait_that_has_none_is_not_an_error(self) -> None:
        r = self.client.delete("/api/v2/avatars/Nobody")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["removed"])

    def test_a_replaced_avatar_gets_a_new_version(self) -> None:
        """The version query is what busts the browser cache, so an
        uploaded avatar shows up at once instead of after a reload."""
        self.client.post("/api/v2/avatars/Copywriter", content=PNG)
        first = self.client.get("/api/v2/avatars").json()["avatars"]["Copywriter"]
        self.client.post("/api/v2/avatars/Copywriter", content=GIF)
        second = self.client.get("/api/v2/avatars").json()["avatars"]["Copywriter"]
        self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
