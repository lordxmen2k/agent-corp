"""A MANIFEST THAT POINTS AT FILES THE PACKAGE DOES NOT CONTAIN.

v2.2.314. Found LIVE, in the customer's own job (company ``b0882d0f5ac3``,
job ``44c4247c-b201-4c5f-aa68-6a773cb85135``), on the deployed v2.2.313
build on 2026-11-22.

The LumiGreet package declares 28 files. One of them is
``frontend/public/manifest.webmanifest`` and it names three icons:

    "icons": [
      {"src": "/icons/icon-192.png", "sizes": "192x192"},
      {"src": "/icons/icon-512.png", "sizes": "512x512"},
      {"src": "/icons/icon-maskable-512.png", "sizes": "512x512"}
    ]

NONE of the three is in the package. The only image in the package is
``lumigreet.svg``, and a 370 KB ``image-0.png`` sits unreferenced at the
job root -- so the worker wrote an icon, but not at the path the manifest
names, and nobody noticed.

The QC passed the manifest. The static checker banned the word
"placeholder", looked for unfilled template slots and read the required
sections -- and none of those can see that a manifest points at three
files that are not there. A PWA with no icons is not a PWA, and the
customer's brief asked for a working app.

THE RULE
--------
A file a manifest points at must be IN THE PACKAGE. The customer receives
a zip: an icon that is not in the zip does not exist, whatever the
source tree would have produced at build time.

WHAT IS NOT A REFERENCE
-----------------------
A web manifest also holds ROUTES, and a route is not a file:

    "start_url": "/",          -- a route, not an asset
    "scope": "/dashboard/",     -- a route, not an asset
    "id": "/?source=pwa"        -- an identifier, not an asset

Only a reference that names an ASSET (it ends with an asset suffix) is
checked, and only under the ``icons`` and ``screenshots`` lists -- those
are the keys whose ``src`` is always a file. ``shortcuts[].icons[].src``
is covered too, because a shortcut's icons are icons.

The check is a FUNCTION of the content and the folder, with no kernel
state in it, so the QC path and the package path can never disagree
about what a manifest means.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Iterable

#: The suffixes a local ASSET reference may carry. A reference that does
#: not end with one of these is a route, an identifier or something the
#: web platform resolves itself -- and it is not this check's business.
ASSET_SUFFIXES: tuple[str, ...] = (
    ".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif", ".ico", ".bmp",
    ".avif", ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp3", ".mp4",
    ".webm", ".js", ".mjs", ".css", ".html", ".htm", ".json", ".txt",
    ".xml", ".webmanifest", ".map", ".wasm",
)

#: The manifest files this check understands.
MANIFEST_SUFFIXES: tuple[str, ...] = (".webmanifest",)

#: The lists whose ``src`` is always a file.
_ASSET_LISTS = ("icons", "screenshots")


def is_manifest(path: str) -> bool:
    """True when ``path`` names a web manifest."""
    name = str(path or "").rsplit("/", 1)[-1].lower()
    if name.endswith(MANIFEST_SUFFIXES):
        return True
    # "manifest.json" is the other name the web platform accepts.
    return name == "manifest.json"


def _collect_asset_sources(node: Any, out: list[str]) -> None:
    """The ``src`` of every icon and screenshot in a manifest."""
    if isinstance(node, dict):
        src = node.get("src")
        if isinstance(src, str) and src.strip():
            out.append(src.strip())
        for key, value in node.items():
            if key != "src":
                _collect_asset_sources(value, out)
    elif isinstance(node, list):
        for item in node:
            _collect_asset_sources(item, out)


def local_references(content: str) -> list[str]:
    """The local assets a manifest points at.

    Only the ``icons`` and ``screenshots`` lists are read: their ``src``
    is a file. Everything else in a manifest -- ``start_url``,
    ``scope``, ``id`` -- is a route or an identifier, and a check that
    flagged those would fail every manifest ever written.
    """
    try:
        data = json.loads(content or "")
    except Exception:  # noqa: BLE001 -- a broken manifest is not a crash
        return []
    refs: list[str] = []
    if not isinstance(data, (dict, list)):
        return []

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key in _ASSET_LISTS and isinstance(value, list):
                    for item in value:
                        _collect_asset_sources(item, refs)
                else:
                    _walk(value)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(data)
    out: list[str] = []
    for ref in refs:
        low = ref.lower()
        if low.startswith(("http://", "https://", "data:", "//", "mailto:",
                           "tel:", "blob:", "#")):
            continue
        if not low.endswith(ASSET_SUFFIXES):
            continue
        if ref not in out:
            out.append(ref)
    return out


def _is_in_the_job_tree(rel: str) -> bool:
    """True when the path is INSIDE the job's own tree.

    v2.2.323. THE RULE LIVES IN ``paths``.

    "Is this path part of the job" is a question about PATHS, and
    ``paths`` is the one module that answers questions about paths -- so
    the rule lives there and this module asks it. Two modules that each
    carried their own copy of one rule is how the two copies drifted.

    v2.2.322. WHY THIS EXISTS

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.321 build, 2026-11-22. The worker wrote one of the three
    PWA icons into a NESTED job folder::

        <job folder>/jobs/44c4247c-.../frontend/public/icons/icon-512.png

    The icon exists, and its name ends with "icons/icon-512.png" -- so the
    suffix match below found it and said the package HOLDS the icon. It
    does not: the declared file ``frontend/public/icons/icon-512.png`` was
    not there at all, and the package would have shipped with the icon
    buried in a ``jobs/`` tree nobody serves.

    And the same suffix match is what tells the job WHERE the icon
    belongs: it resolved the reference to the nested path, so the owed
    file was owed at ``jobs/<job>/frontend/public/icons/icon-512.png``,
    the piece wrote it there, and the job looped for ever on a path that
    names the job folder twice.

    So the rule is the packer's rule (v2.2.321): the package is the job's
    OWN tree, and a member whose path starts with ``jobs/`` is not part
    of it.
    """
    from .paths import is_in_the_job_tree

    return is_in_the_job_tree(rel)


def _exists_in(folder: Path, ref: str) -> bool:
    """True when the package holds the file the reference names."""
    rel = ref.lstrip("/")
    if not rel:
        return False
    if (folder / rel).exists():
        return True
    # The reference may be resolved against a sub-root -- a manifest
    # under "public/" is served from that folder -- so the file may sit
    # anywhere in the package under that name.
    tail = rel.lstrip("./")
    if not tail:
        return False
    try:
        for path in folder.rglob("*"):
            if not path.is_file():
                continue
            try:
                rel_path = path.relative_to(folder).as_posix()
            except ValueError:  # pragma: no cover -- a broken symlink
                continue
            # v2.2.322. A nested job folder is not part of this tree.
            if not _is_in_the_job_tree(rel_path):
                continue
            if rel_path.endswith(tail):
                return True
    except Exception:  # noqa: BLE001
        return False
    return False


def missing_references(content: str, folder: str | Path,
                       is_owned: Callable[[str], bool] | None = None) -> list[str]:
    """The assets a manifest points at that the package does not hold.

    ``is_owned`` is an optional escape: it answers "is this file owed by
    a piece that has not written it yet?". A file that is owed is not
    missing -- it is late.
    """
    root = Path(folder)
    if not root.is_dir():
        return []
    out: list[str] = []
    for ref in local_references(content):
        if _exists_in(root, ref):
            continue
        if is_owned is not None:
            try:
                if is_owned(ref):
                    continue
            except Exception:  # noqa: BLE001
                pass
        out.append(ref)
    return out


def describe(missing: Iterable[str]) -> list[str]:
    """The failure messages, in the kernel's voice."""
    return [f"the manifest references {ref!r}, which is not in the package"
            for ref in missing]


def _resolve_asset(folder: Path, base: str, tail: str) -> str:
    """Where the asset a reference names belongs, in the package.

    A manifest is SERVED FROM ITS OWN FOLDER: a web manifest under
    ``frontend/public/`` is served at the app's root, so
    ``/icons/icon-192.png`` is ``frontend/public/icons/icon-192.png`` in
    the package. The package root is the other candidate.

    The file that is ALREADY there wins over either -- so the path the
    kernel names is the path the file is on, and not a second copy of it
    in a folder nobody reads from.
    """
    candidates = ([f"{base}/{tail}"] if base else []) + [tail]
    for cand in candidates:
        try:
            if (folder / cand).is_file():
                return cand
        except OSError:  # pragma: no cover -- unreadable mount
            pass
    # The same suffix match the existence check uses: the file may sit
    # anywhere in the package under that name.
    #
    # v2.2.322. But NOT in a nested job folder: that is not the package,
    # and a path that names the job folder is not a path inside it.
    try:
        for path in sorted(folder.rglob("*")):
            if not path.is_file():
                continue
            try:
                rel_path = path.relative_to(folder).as_posix()
            except ValueError:  # pragma: no cover -- a broken symlink
                continue
            if not _is_in_the_job_tree(rel_path):
                continue
            if rel_path.endswith(tail):
                return rel_path
    except Exception:  # noqa: BLE001 -- a broken mount is not a crash
        pass
    return candidates[0]


def referenced_asset_paths(folder: str | Path, manifest_rel: str,
                           content: str) -> list[str]:
    """The PACKAGE paths the assets a manifest names resolve to.

    v2.2.318. The existence check (``missing_references``) can see that a
    manifest points at three files the package does not hold. It could not
    say WHERE those files belong, and so the job could not owe them: the
    kernel's write gate only allows the paths the CONTRACT names, and the
    contract is closed over the customer's words.

    So this answers the other half of the question -- "if the job owes
    this asset, which file is it?" -- and it answers it the way the web
    platform would: the manifest is served from its own folder, so
    ``/icons/icon-192.png`` in ``frontend/public/manifest.webmanifest`` is
    ``frontend/public/icons/icon-192.png`` in the package.
    """
    refs = local_references(content)
    if not refs:
        return []
    root = Path(folder)
    rel = str(manifest_rel or "").replace("\\", "/").strip("/")
    base = rel.rsplit("/", 1)[0] if "/" in rel else ""
    out: list[str] = []
    for ref in refs:
        tail = str(ref or "").lstrip("/")
        if not tail:
            continue
        resolved = _resolve_asset(root, base, tail)
        if resolved and resolved not in out:
            out.append(resolved)
    return out
