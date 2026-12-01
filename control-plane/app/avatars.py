"""Custom bot avatars: upload an image, and it is used instead of the
drawn portrait.

One registry, keyed by the **portrait key** -- the name the dashboard's
portrait switch uses ("Copywriter", "Finance", "CEO", "QA"). The
dashboard resolves a Bot or a legacy crew role to that key with the
alias map it already has, then asks for the whole map ONCE. So the team
list, a thread's crew strip and the conversation feed all show the same
image without a request per portrait.

Why a name and not a row id: the legacy crew (CEO, CFO, Copywriter, ...)
has no row anywhere -- it is a runtime role -- while the v2 Bots do.
Keying by the portrait name is the one key both surfaces share, and it
is the key the drawn portraits are already organised by.

The files live beside the control plane's data, on the same volume that
holds the database, so an avatar survives a container rebuild.

**The filesystem is the only source of truth.** There is deliberately no
database table: a row saying "Copywriter -> Copywriter.png" next to the
file itself is a second copy of the same list, and a second copy is
where the drift starts. The file's name carries the key, its extension
carries the format, and a hash of its BYTES is the version that busts
the browser cache.

**Security.** The upload is a file the server will later serve back on
the dashboard's own origin, so:

* the format is decided by the file's MAGIC BYTES, never by the
  content type the client claims;
* SVG is refused outright -- an SVG is a document that can run script,
  and this is the same origin as the dashboard;
* the key is restricted to a safe filename alphabet, so it can never
  escape the avatars directory;
* the size is capped;
* what is served back carries ``X-Content-Type-Options: nosniff`` and a
  sandboxing content security policy.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path

#: The largest avatar we accept. An avatar is shown at 18-64 px.
MAX_AVATAR_BYTES = 4 * 1024 * 1024

#: Portrait keys are used as file names, so the alphabet is small on
#: purpose: letters, digits, space, dash, underscore.
_SAFE_KEY = re.compile(r"^[A-Za-z0-9 _.-]{1,64}$")

#: Magic bytes -> (content type, extension). Raster formats only.
#: SVG is deliberately absent: it is a scriptable document and these
#: images are served from the dashboard's own origin.
_FORMATS: tuple[tuple[bytes, str, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png", "png"),
    (b"\xff\xd8\xff", "image/jpeg", "jpg"),
    (b"GIF87a", "image/gif", "gif"),
    (b"GIF89a", "image/gif", "gif"),
)


def avatars_dir() -> Path:
    """Where the avatar files live."""
    root = Path(os.environ.get("AGENT_CORP_DATA", "/tmp/agent-corp-data/control-plane"))
    return root / "avatars"


def ensure_dir() -> Path:
    d = avatars_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def safe_key(key: str) -> str:
    """Normalise a portrait key, or raise ``ValueError``.

    The key becomes a file name, so it must not be able to point
    anywhere but the avatars directory.
    """
    k = " ".join(str(key or "").split())
    if not k or not _SAFE_KEY.match(k) or k in (".", ".."):
        raise ValueError(
            "a portrait key may only contain letters, digits, spaces, "
            "dashes, dots and underscores (1-64 characters)"
        )
    return k


def sniff_image(data: bytes) -> tuple[str, str] | None:
    """The (content type, extension) of ``data``, or ``None``.

    The client's content type is not consulted: a file's bytes decide
    what it is.
    """
    for magic, content_type, ext in _FORMATS:
        if data.startswith(magic):
            return content_type, ext
    # WebP: "RIFF" .... "WEBP"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None


def filename_for(key: str, ext: str) -> str:
    return f"{key}.{ext}"


def path_for(filename: str) -> Path:
    """The on-disk path of a stored avatar file, guarded.

    The file name is built from a safe key and a known extension, but
    the path is still resolved and checked to be inside the avatars
    directory: a guard at the point of use, not only at the point of
    creation.
    """
    d = ensure_dir()
    p = (d / filename).resolve()
    try:
        p.relative_to(d.resolve())
    except ValueError:
        raise ValueError("refusing a path outside the avatars directory")
    return p


def save_avatar(key: str, data: bytes) -> tuple[str, str]:
    """Store ``data`` as the avatar for ``key``.

    Returns ``(filename, content_type)``. Raises ``ValueError`` for a
    key that is not safe, an empty file, a file that is not a supported
    image, or a file that is too large.
    """
    k = safe_key(key)
    if not data:
        raise ValueError("the file is empty")
    if len(data) > MAX_AVATAR_BYTES:
        raise ValueError(
            f"the image is {len(data)} bytes; the limit is {MAX_AVATAR_BYTES}"
        )
    sniffed = sniff_image(data)
    if sniffed is None:
        raise ValueError(
            "that file is not a supported image. Use a PNG, JPEG, GIF or "
            "WebP file (SVG is not accepted)."
        )
    content_type, ext = sniffed
    d = ensure_dir()
    # A key may already have an avatar stored under a different
    # extension (png -> jpg), so clear the old one out first.
    for old in d.glob(f"{k}.*"):
        try:
            old.unlink()
        except OSError:
            pass
    name = filename_for(k, ext)
    (d / name).write_bytes(data)
    return name, content_type


def delete_avatar(key: str) -> bool:
    """Remove the avatar for ``key``. True if there was one."""
    k = safe_key(key)
    d = ensure_dir()
    removed = False
    for old in d.glob(f"{k}.*"):
        try:
            old.unlink()
            removed = True
        except OSError:
            pass
    return removed


def version_for(path: Path) -> str:
    """The cache-busting version of a stored avatar: a hash of its BYTES.

    It used to be the file's mtime, and the filesystem cannot resolve an
    mtime finely enough to tell two writes apart. Measured on the
    operator's own machine, 2026-11-30: **146 of 200** writes that
    followed each other shared one mtime.

    So the version could stay the same when the image changed, and the
    image is served with ``Cache-Control: public, max-age=31536000,
    immutable`` -- a replaced avatar could keep showing the OLD portrait
    for a YEAR. The shipped test that catches exactly this ("a replaced
    avatar gets a new version") was flaky, because it measured the
    clock and not the image.

    A content hash changes exactly when the image changes and never
    otherwise, and the same bytes always get the same URL -- which is
    what an immutable cache wants.
    """
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    except OSError:
        return ""


def list_files() -> list[tuple[str, str, str]]:
    """Every stored avatar as ``(key, filename, version)``."""
    d = avatars_dir()
    if not d.is_dir():
        return []
    out: list[tuple[str, str, str]] = []
    for p in sorted(d.iterdir()):
        if not p.is_file():
            continue
        stem, _, ext = p.name.rpartition(".")
        if not stem:
            continue
        out.append((stem, p.name, version_for(p)))
    return out
