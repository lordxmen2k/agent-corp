"""A deliverable is a PACKAGE: every file, listed, and one archive.

Why this exists
---------------
A freelancer does not hand you a paragraph. They hand you a folder of
files and a zip of it. The product was doing the paragraph: a job's
deliverable was ONE file at ONE path, so the only jobs the company could
take were the ones whose whole output was prose -- twenty markdown
briefs, one shape, no evidence about anything else.

The contract is now:

* every file the worker wrote is **listed** (a manifest: path, size,
  sha256, kind), and
* all of them are packed into **one archive** (zip, tar or tar.gz).

The archive is what the customer downloads. The manifest is what the
reviewer reads, so the reviewer knows a landing page is a page plus a
stylesheet plus a script and not one file with the right name.

Why ADDITIVE
------------
The single-file contract is not replaced. A job's ``deliverable_path``
still names the primary artifact the QC reviews and the watchdog
ships -- that path is referenced in 132 places across the kernel and
replacing it is how a product stops shipping. The package is produced
*alongside* it, and it is produced BY THE KERNEL, not by the model:
a model that is asked to zip its own work will forget a file, and a
deliverable that quietly misses half its files is worse than no
package at all.

Determinism
-----------
The manifest is sorted by path and hashed with sha256, so the same
folder always produces the same manifest. The archive excludes the
archive and the manifest themselves (a package that contains itself is
a corrupt package), and it never contains an absolute path or a ``..``.
"""
from __future__ import annotations

import hashlib
import os
import tarfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

#: The archive formats a deliverable may be packed into.
PACKAGE_FORMATS = ("zip", "tar", "tar.gz")

#: The default when the brief does not say.
DEFAULT_PACKAGE_FORMAT = "zip"

#: Never packed: the archive itself, its manifest, and the kernel's own
#: scratch files. A package that contains itself is a corrupt package.
#:
#: v2.2.175. THE KERNEL'S OWN CONVERSATION IS NOT PART OF THE DELIVERABLE.
#:
#: Live proof -- the Neuragreet web-app job (13f6a6c9), deployed
#: 2026-10-27. The job folder holds the six files the customer asked for
#: AND ``conversation.jsonl``: the kernel's own transcript of its own
#: agents talking to each other. It was 43 MB, it was packed into
#: ``deliverable.zip`` (8.7 MB), and the reviewer's verdict was the one
#: that caught it -- "the job folder currently also contains
#: conversation.jsonl, a 14,046,112-byte internal transcript of our own
#: agent conversation, and the zip has been built from the whole folder.
#: That internal log must not ship."
#:
#: The reviewer was right, and no worker could fix it: the ARCHIVE is
#: built by the kernel, from the whole folder. So the kernel has to
#: leave its own working files out of the customer's package.
#:
#: The same rule as the archive and the manifest: the kernel's own files
#: are not the deliverable, and a deliverable that carries them is not
#: the customer's work.
EXCLUDED_NAMES = frozenset({
    "MANIFEST.txt",
    "manifest.json",
    ".revisions",
    ".tmp",
    # v2.2.269. THE DEPENDENCY TREE IS NOT THE DELIVERABLE.
    #
    # A job that runs ``npm install`` inside its own folder leaves
    # ``node_modules`` there -- 173 MB and 8,511 files in the LumiGreet
    # job (8d350c8a). The customer's archive is built from the job
    # folder, so the dependency tree would ship: a quarter of a gigabyte
    # of files that are reproducible from ``package-lock.json`` and are
    # not the customer's work.
    #
    # It is also a lie in the consistency check: the deliverable is what
    # ships (v2.2.268), and a page that links to ``/favicon.ico`` must
    # not be satisfied by ``node_modules/pino/favicon.ico``.
    "node_modules",
    # v2.2.175: the kernel's own transcript of its own agents.
    "conversation.jsonl",
})

#: Files bigger than this are listed but not hashed or read.
MAX_HASH_BYTES = 64 * 1024 * 1024

#: The human-readable manifest that goes INSIDE the archive.
MANIFEST_NAME = "MANIFEST.txt"


class PackageError(Exception):
    """The deliverable could not be packaged."""


@dataclass
class FileEntry:
    """One file in the deliverable."""

    path: str            # relative to the job folder, POSIX separators
    size: int
    sha256: str = ""
    kind: str = "text"   # "text" | "binary"
    lines: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "size": self.size,
            "sha256": self.sha256,
            "kind": self.kind,
            "lines": self.lines,
        }


@dataclass
class Manifest:
    """The list of every file in the deliverable."""

    format: str = DEFAULT_PACKAGE_FORMAT
    package: str = ""            # the archive path, relative to the job
    file_count: int = 0
    total_bytes: int = 0
    files: list[FileEntry] = field(default_factory=list)
    # v2.2.78: which VERSION of the deliverable this is. Version 1 is
    # the first delivery; a customer change request produces the next
    # one, and the earlier version stays downloadable. The manifest is
    # the document the customer reads, so the version belongs on it.
    version: int = 1
    # The contract the KERNEL ENFORCED for this deliverable: which
    # files it must have, which one is the entry point, which strings
    # it must carry. The kernel is the only component that knows it --
    # it is declared in the subtask's spec and checked at hand-off --
    # and the manifest is the one kernel-written document the product
    # already reads. So the contract is recorded HERE, at ship time.
    #
    # A job that declared no contract has an EMPTY one. Nothing is
    # invented: a manifest that claims a contract nobody declared is
    # worse than a manifest that claims none.
    contract: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "package": self.package,
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            "version": self.version,
            "contract": dict(self.contract or {}),
            "files": [f.as_dict() for f in self.files],
        }

    def paths(self) -> list[str]:
        return [f.path for f in self.files]


def _json_safe(value: Any) -> Any:
    """The value as plain JSON data, or ``None`` when it cannot be one.

    The manifest is written with ``json.dumps``, so everything in it has
    to be a plain type. A contract is read out of a spec -- data the
    kernel does not own -- so one odd value in it must not be allowed
    to stop a job from shipping: the archive and the file list ARE the
    deliverable, and the contract is extra information about it.

    A tuple becomes a list (it is the same thing to JSON) and anything
    else that is not plain data is DROPPED rather than guessed at. A
    bool survives as true/false: it is an int to Python and JSON keeps
    it apart from the number 1.
    """
    if isinstance(value, (str, int, float)):
        return value
    if isinstance(value, (list, tuple)):
        out: list[Any] = []
        for item in value:
            safe = _json_safe(item)
            if safe is not None:
                out.append(safe)
        return out
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            safe = _json_safe(item)
            if safe is not None:
                out[str(key)] = safe
        return out
    return None


def _contract_json(contract: Any) -> dict[str, Any]:
    """A contract as the plain dict the manifest carries.

    An empty contract means the job declared none. That is a fact, not
    a failure, so it is never filled in with something plausible.
    """
    if not isinstance(contract, dict):
        return {}
    safe = _json_safe(contract)
    return safe if isinstance(safe, dict) else {}


def normalise_format(fmt: str | None) -> str:
    """The archive format for a job, defaulting to zip.

    Unknown formats are a REFUSAL, not a silent fallback: packing a
    tar.gz when the brief asked for a zip and saying nothing is how a
    customer's pipeline breaks.
    """
    want = str(fmt or DEFAULT_PACKAGE_FORMAT).strip().lower().lstrip(".")
    if want in ("tar.gz", "tgz"):
        want = "tar.gz"
    if want not in PACKAGE_FORMATS:
        raise PackageError(
            f"unknown package format {fmt!r}; supported: "
            + ", ".join(PACKAGE_FORMATS))
    return want


def _is_text(path: Path) -> bool:
    """Text or binary, by content -- not by extension."""
    try:
        with path.open("rb") as fh:
            chunk = fh.read(4096)
    except OSError:
        return False
    if b"\x00" in chunk:
        return False
    try:
        chunk.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            for block in iter(lambda: fh.read(65536), b""):
                h.update(block)
    except OSError:
        return ""
    return h.hexdigest()


def _entry_for(path: Path, rel: str) -> FileEntry:
    """The manifest entry for one file."""
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    text = _is_text(path)
    lines = 0
    if text and size <= MAX_HASH_BYTES:
        try:
            lines = len(path.read_text(encoding="utf-8",
                                       errors="replace").splitlines())
        except OSError:
            lines = 0
    return FileEntry(
        path=rel,
        size=size,
        sha256=_sha256(path) if size <= MAX_HASH_BYTES else "",
        kind="text" if text else "binary",
        lines=lines,
    )


def declared_names(contract: dict[str, Any] | None) -> set[str]:
    """The file names a contract declares, in the forms they are written.

    v2.2.271. ONE reader for "what the customer asked for".

    Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: the
    contract names ".env.example" and ".github/workflows/ci.yml", and
    the package dropped both because their names begin with a dot.
    """
    out: set[str] = set()
    for raw in (contract or {}).get("required_files") or []:
        text = str(raw or "").strip()
        if not text:
            continue
        out.add(text)
        out.add(text.lstrip("./"))
    return out


def _is_bytecode(rel: str) -> bool:
    """True when the path is Python's COMPILED CACHE.

    v2.2.370. THE PACKER PACKS THE DELIVERABLE, NOT THE JOB FOLDER.

    A worker that RUNS its module makes Python write
    ``data/__pycache__/fetcher.cpython-312.pyc``. The packer does not
    know that file from the contract, and it packed it: 15,532 of the
    delivered package's 37,267 bytes were the worker's own bytecode, and
    the reviewer's request carried 15,529 characters of it.

    A ``.pyc`` is a build artefact of the machine that ran the code, not
    the code the customer asked for. It is not in the contract, and it
    is never the deliverable.

    ONE reader, so the manifest, the listing and the archive cannot
    disagree about what a compiled cache is.
    """
    parts = str(rel or "").replace("\\", "/").split("/")
    if "__pycache__" in parts:
        return True
    return parts[-1].lower().endswith(".pyc")


def _is_hidden(rel: str) -> bool:
    """True when a path has a hidden part (".github/workflows/ci.yml")."""
    return any(p.startswith(".") for p in str(rel or "").split("/"))


def collect_files(root: Path, exclude: Iterable[str] = (),
                  declared: Iterable[str] = ()) -> list[FileEntry]:
    """Every file under ``root``, as manifest entries, sorted by path.

    Hidden files, the kernel's own sidecar directories and anything the
    caller excludes are left out. The order is by path so the manifest
    is byte-identical for the same folder.

    v2.2.271. A DECLARED FILE SHIPS, EVEN WHEN ITS NAME IS HIDDEN. The
    kernel's own sidecars are hidden (``.revisions``, ``.tmp``), and the
    rule "a hidden path is not the deliverable" was written for them.
    But the CUSTOMER's deliverable has hidden parts too -- ".env.example"
    and the CI workflows under ".github/" -- and the contract NAMES them.
    """
    root = Path(root)
    excluded = {str(e) for e in exclude} | set(EXCLUDED_NAMES)
    entries: list[FileEntry] = []
    if not root.is_dir():
        return entries
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        parts = rel.split("/")
        if _is_hidden(rel) and rel not in declared:
            continue
        if _is_bytecode(rel) and rel not in declared:
            continue
        if rel in excluded or parts[0] in excluded:
            continue
        if path.suffix.lower() in (".zip", ".tar", ".gz", ".tgz"):
            # An archive in the source folder is an INPUT (a zip the
            # customer supplied), not a deliverable file of its own.
            if rel.endswith((".tar.gz", ".tgz", ".tar", ".zip")) and \
                    rel not in excluded:
                pass  # keep it: it may be a legitimate input asset
        try:
            size = path.stat().st_size
        except OSError:
            continue
        text = _is_text(path)
        lines = 0
        if text and size <= MAX_HASH_BYTES:
            try:
                lines = len(path.read_text(encoding="utf-8",
                                           errors="replace").splitlines())
            except OSError:
                lines = 0
        entries.append(FileEntry(
            path=rel,
            size=size,
            sha256=_sha256(path) if size <= MAX_HASH_BYTES else "",
            kind="text" if text else "binary",
            lines=lines,
        ))
    entries.sort(key=lambda e: e.path)
    return entries


def render_manifest_text(manifest: Manifest) -> str:
    """The human-readable listing that goes inside the archive."""
    out = [
        "DELIVERABLE MANIFEST",
        "=" * 60,
        f"files      : {manifest.file_count}",
        f"total bytes: {manifest.total_bytes}",
        f"format     : {manifest.format}",
        f"version    : {manifest.version}",
        "",
    ]
    width = max((len(f.path) for f in manifest.files), default=10)
    for f in manifest.files:
        digest = f.sha256[:12] if f.sha256 else "-" * 12
        out.append(f"  {f.path:<{width}}  {f.size:>10}  {digest}  {f.kind}")
    if not manifest.files:
        out.append("  (no files)")
    out.append("")
    out.append("Every file listed above is included in this archive.")
    return "\n".join(out)


def list_files(root: Path, exclude: Iterable[str] = (),
               declared: Iterable[str] = ()) -> list[str]:
    """The paths of every file under ``root``, relative and sorted.

    A light listing -- no hashing -- for the checks that only need to
    know WHAT is there. Hashing every file on every check would make a
    QC pass cost a full read of a video.

    v2.2.271. Same rule as ``collect_files``: a DECLARED file is listed
    even when its name is hidden, so the listing and the archive agree.
    """
    root = Path(root)
    excluded = {str(e) for e in exclude} | set(EXCLUDED_NAMES)
    out: list[str] = []
    if not root.is_dir():
        return out
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        parts = rel.split("/")
        if _is_hidden(rel) and rel not in declared:
            continue
        if _is_bytecode(rel) and rel not in declared:
            continue
        if rel in excluded or parts[0] in excluded:
            continue
        out.append(rel)
    out.sort()
    return out


def build_manifest(root: Path, fmt: str = DEFAULT_PACKAGE_FORMAT,
                   package_rel: str = "") -> Manifest:
    """The manifest for a job folder."""
    fmt = normalise_format(fmt)
    files = collect_files(root)
    return Manifest(
        format=fmt,
        package=package_rel,
        file_count=len(files),
        total_bytes=sum(f.size for f in files),
        files=files,
    )


def _the_shipped_name(rel: str, prefix: str, plain: set[str]) -> str | None:
    """The name this path SHIPS under -- or None when it does not ship.

    v2.2.326. ONE READER, so the packer and the verifier cannot disagree.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.325 build, 2026-11-22. The packer re-roots a path that
    names the job folder twice (v2.2.321), so the archive and its manifest
    hold ``frontend/public/icons/icon-512.png``. The VERIFIER did not: it
    compared the archive against the RAW folder listing, so it reported::

        jobs/<job>/frontend/public/icons/icon-512.png is in the deliverable
            folder but not in the package
        frontend/public/icons/icon-512.png is in the package but not in
            the deliverable folder

    Two false problems about one file that was in the package all along --
    and the delivery was blocked on them.

    THE RULE

    The package is the JOB'S OWN TREE. A member whose path starts with
    ``jobs/`` is not part of that tree, and when its second segment is THIS
    job's id it is a file the job owes, written at the path the worker was
    given -- so it ships at the path the job owes.

    When the declared path already has a file, that file wins: the doubled
    copy is a copy, and the customer gets ONE file.

    ``plain`` is the set of names the job's own tree already holds. It is
    the WHOLE of it -- the reader compares against every name in the
    member list, so the declared path wins whatever order the members
    were walked in.
    """
    if not prefix:
        return str(rel)
    parts = str(rel or "").split("/")
    if not parts or parts[0] != "jobs":
        return str(rel)
    # A nested job path is not part of the job's own tree.
    if not str(rel).startswith(prefix):
        return None
    alt = str(rel)[len(prefix):]
    if not alt or alt in plain:
        return None
    return alt


def _reroot_the_doubled_paths(members: list[tuple[Path, str]],
                              job_id: str) -> list[tuple[Path, str]]:
    """A PATH THAT NAMES THE JOB FOLDER TWICE IS THE SAME FILE.

    v2.2.321. WHY THIS EXISTS

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.320 build, 2026-11-22. The worker wrote a PNG with a
    script, and the script ran with the JOB FOLDER as its working
    directory, so the path it used -- the canonical one, "jobs/<id>/<rel>" --
    landed the file here::

        <job folder>/jobs/44c4247c-.../frontend/public/icons/icon-512.png

    A path that names the job folder twice. The customer received a package
    whose icon sat inside a nested ``jobs/`` tree, the declared file was not
    there at all, and the package check (v2.2.314) was right to fail it.

    v2.2.326. THE DECISION IS IN ONE PLACE.

    ``_the_shipped_name`` is the reader, and the verifier asks it the same
    question the packer asked -- so the two cannot disagree about what the
    package holds.
    """
    if not job_id:
        return members
    prefix = "jobs/%s/" % str(job_id)
    plain = {rel for _path, rel in members if not str(rel).startswith("jobs/")}
    out: list[tuple[Path, str]] = []
    for path, rel in members:
        name = _the_shipped_name(rel, prefix, plain)
        if name is None:
            continue
        out.append((path, name))
    out.sort(key=lambda p: p[1])
    return out


def _the_excluded_artifacts(root: Path, archive_name: str) -> set[str]:
    """The files the packer leaves OUT of the archive, and why.

    v2.2.326. ONE READER, so the packer and the verifier see the same tree.

    The archive itself and its manifest sidecar live IN the deliverable
    folder -- an archive cannot contain itself -- and a file that has a
    manifest sidecar next to it is a package the kernel built, not a source
    file of the deliverable.

    The verifier used to strip the archive and its sidecar by hand and
    nothing else, so the two sides of the comparison disagreed about every
    other file the packer leaves out.
    """
    name = str(archive_name or "")
    excluded = {name, name + ".manifest.json"}
    if not name:
        return excluded
    try:
        sidecars = {p.relative_to(root).as_posix()
                    for p in root.rglob("*.manifest.json")}
    except Exception:  # noqa: BLE001 -- a broken mount is not a crash
        return excluded
    for rel in sidecars:
        if rel.endswith(".manifest.json"):
            excluded.add(rel[:-len(".manifest.json")])
    return excluded


def the_shipped_file(root: Path, name: str, job_id: str = "") -> Path | None:
    """The FILE that ships under this name -- or None. (v2.2.328) ONE reader.

    Live proof -- the customer's LumiGreet job (44c4247c), measured on the
    deployed v2.2.327 build, 2026-11-22. The worker wrote the 512 icon
    with a script that ran in the JOB FOLDER, so the bytes landed at::

        <job folder>/jobs/44c4247c-.../frontend/public/icons/icon-512.png

    The PACKER re-roots that path (v2.2.321), so the archive and the
    manifest hold ``frontend/public/icons/icon-512.png`` -- the right
    name, the right bytes, a real 512x512 PNG. The DELIVERY GATE asked
    the deliverable FOLDER, found nothing at the declared path, and said
    the file was MISSING -- so a deliverable that was complete could not
    be delivered.

    So the gate asks the PACKER's reader. The answer is the same for the
    packer, the verifier and the gate, because it is ONE reader: the
    name a path ships under is decided by ``_the_shipped_name``.
    """
    root = Path(root)
    if not root.is_dir():
        return None
    wanted = str(name or "").strip()
    if not wanted:
        return None
    prefix = "jobs/%s/" % str(job_id or "")
    members: list[tuple[Path, str]] = []
    plain: set[str] = set()
    try:
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            members.append((path, rel))
            if not rel.startswith("jobs/"):
                plain.add(rel)
    except OSError:
        return None
    for path, rel in members:
        if _the_shipped_name(rel, prefix, plain) == wanted:
            return path
    return None


def _safe_members(root: Path, exclude: Iterable[str] = (),
                  declared: Iterable[str] = (),
                  job_id: str = "") -> list[tuple[Path, str]]:
    """(absolute path, archive-relative name) for everything to pack.

    v2.2.271. A DECLARED file is packed even when its name is hidden.
    """
    root = Path(root)
    excluded = {str(e) for e in exclude}
    out: list[tuple[Path, str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        parts = rel.split("/")
        if _is_hidden(rel) and rel not in declared:
            continue
        if _is_bytecode(rel) and rel not in declared:
            continue
        if rel in EXCLUDED_NAMES or parts[0] in EXCLUDED_NAMES:
            continue
        if rel in excluded or any(parts[0] == e for e in excluded):
            continue
        if rel.startswith("MANIFEST."):
            continue
        out.append((path, rel))
    out.sort(key=lambda p: p[1])
    # v2.2.321. A path that names the job folder twice is the same file.
    out = _reroot_the_doubled_paths(out, str(job_id or ""))
    return out


def package_directory(root: Path, out_path: Path,
                      fmt: str = DEFAULT_PACKAGE_FORMAT,
                      exclude: Iterable[str] = (),
                      version: int = 1,
                      contract: dict[str, Any] | None = None,
                      job_id: str = "") -> Manifest:
    """Pack a job folder into one archive and write its manifest.

    Writes ``out_path`` (the archive), ``<out_path>.manifest.json``
    (the machine-readable listing) and puts a ``MANIFEST.txt`` inside
    the archive. Returns the manifest.

    The archive and the manifest are excluded from the archive's own
    contents: a package that contains itself is a corrupt package.

    ``version`` is which version of the deliverable this is (v2.2.78).

    ``contract`` is the deliverable contract the kernel enforced: the
    files the deliverable must have, its entry point, the strings it
    must carry. It is recorded on the manifest so the product can
    measure the delivered work against what was DECLARED, and it is
    recorded HERE because the kernel is the only component that knows
    the contract. A contract that cannot be written as JSON is dropped
    rather than fatal -- the archive and the file list are the
    deliverable, and the contract is extra information about it.
    """
    root = Path(root)
    out_path = Path(out_path)
    fmt = normalise_format(fmt)
    if not root.is_dir():
        raise PackageError(f"nothing to package: {root} is not a directory")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    excluded = {str(e) for e in exclude}
    # v2.2.326. ONE reader for what the packer leaves out: the archive, its
    # manifest sidecar, and every file that HAS a manifest sidecar (a zip
    # the kernel built, not a source file of the deliverable). A zip the
    # CUSTOMER supplied has no sidecar, so it stays in the package.
    excluded |= _the_excluded_artifacts(root, out_path.name)
    # v2.2.271. The contract says what the customer asked for, and a
    # DECLARED file ships even when its name is hidden.
    members = _safe_members(root, excluded, declared_names(contract),
                             job_id=str(job_id or ""))
    # The manifest must describe EXACTLY what is in the archive, so it is
    # built from the member list rather than from a second walk of the
    # folder. A manifest that lists files the archive does not contain
    # (or the other way round) is a manifest nobody can trust.
    files = [_entry_for(path, rel) for path, rel in members]
    manifest = Manifest(
        format=fmt,
        package=out_path.name,
        file_count=len(files),
        total_bytes=sum(f.size for f in files),
        files=files,
        version=int(version),
        contract=_contract_json(contract),
    )
    # The manifest is written BEFORE the archive so the text inside the
    # archive is the listing of exactly what is in it.
    manifest_text = render_manifest_text(manifest)

    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    try:
        if tmp.exists():
            tmp.unlink()
        if fmt == "zip":
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(MANIFEST_NAME, manifest_text)
                for path, rel in members:
                    zf.write(path, rel)
        else:
            mode = "w:gz" if fmt == "tar.gz" else "w"
            with tarfile.open(tmp, mode) as tf:
                info = tarfile.TarInfo(MANIFEST_NAME)
                data = manifest_text.encode("utf-8")
                info.size = len(data)
                info.mtime = 0
                import io
                tf.addfile(info, io.BytesIO(data))
                for path, rel in members:
                    tf.add(path, arcname=rel)
        os.replace(tmp, out_path)
    except PackageError:
        raise
    except Exception as e:  # noqa: BLE001
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise PackageError(f"could not build the {fmt} package: {e}") from e

    manifest.package = out_path.name
    try:
        out_path.with_name(out_path.name + ".manifest.json").write_text(
            __import__("json").dumps(manifest.as_dict(), indent=2),
            encoding="utf-8")
    except OSError:
        pass
    return manifest


def verify_package(archive: Path, manifest: Manifest,
                   folder: Path | None = None,
                   declared: Iterable[str] = (),
                   job_id: str = "") -> tuple[bool, list[str]]:
    """Check that the archive really contains what the manifest claims.

    The individual files are always downloadable, so a corrupt archive is
    an inconvenience and not a loss. But the customer should be told
    which one it is: "the zip is broken, download the files" is a
    different message from "your deliverable is missing three files".

    When ``folder`` is given, the folder is checked against the manifest
    too: a package built before the last edit is a STALE package, and
    shipping it means shipping yesterday's work.

    v2.2.326. THE FOLDER IS READ THE WAY THE PACKER READ IT.

    The comparison used to be made against the RAW folder listing, while
    the archive and the manifest were built from the RE-ROOTED member
    list. So a file the worker wrote at a path that names the job folder
    twice was in the package and "not in the deliverable folder" at the
    same time -- two false problems about one file, and the delivery was
    blocked on them.

    So the folder is read through ``_safe_members`` -- the packer's own
    reader, with the same exclusions and the same re-rooting -- and the
    two sides of the comparison are the same tree by construction.

    ``job_id`` is the job this package belongs to: without it a path that
    names the job folder twice cannot be re-rooted, and the old behaviour
    stands.

    Returns ``(ok, problems)``. An empty problem list means the
    archive opens and every listed file is inside it at the right size.
    """
    archive = Path(archive)
    problems: list[str] = []
    if not archive.exists():
        return False, [f"the archive {archive.name} does not exist"]
    try:
        with zipfile.ZipFile(archive) as zf:
            bad = zf.testzip()
            if bad is not None:
                problems.append(f"the archive is corrupt at {bad}")
            names = {n for n in zf.namelist() if not n.endswith("/")}
            sizes = {n: zf.getinfo(n).file_size for n in names}
    except zipfile.BadZipFile as e:
        return False, [f"the archive is not a readable zip: {e}"]
    except Exception as e:  # noqa: BLE001
        return False, [f"the archive could not be read: {e}"]

    listed = {f.path for f in manifest.files}
    missing = sorted(listed - names)
    extra = sorted(n for n in names - listed - {MANIFEST_NAME})
    for path in missing:
        problems.append(f"{path} is listed in the manifest but not in the archive")
    for path in extra:
        problems.append(f"{path} is in the archive but not in the manifest")
    for entry in manifest.files:
        got = sizes.get(entry.path)
        if got is not None and got != entry.size:
            problems.append(
                f"{entry.path} is {got} bytes in the archive but {entry.size} "
                "in the manifest")

    if folder is not None:
        root = Path(folder)
        excluded = _the_excluded_artifacts(root, archive.name)
        on_disk = {rel for _path, rel in _safe_members(
            root, excluded, declared, job_id=str(job_id or ""))}
        for path in sorted(on_disk - listed):
            problems.append(
                f"{path} is in the deliverable folder but not in the package")
        for path in sorted(listed - on_disk):
            problems.append(
                f"{path} is in the package but not in the deliverable folder")
    return not problems, problems


def serve_and_probe(folder: Path, entry: str = "index.html",
                    expect_status: int = 200, expect_text: str = "",
                    timeout: float = 10.0) -> tuple[bool, list[str]]:
    """Serve a folder and fetch it -- does the deliverable actually RUN?

    This is the check that separates a document from a product. A
    landing page that says "the hero section goes here" passes every
    text check there is and is worth nothing; a page that answers HTTP
    200 with a real <h1> is a page somebody can publish.

    The server is a throwaway on an ephemeral port, started in a thread
    and stopped again. It serves the folder as a static site, which is
    what a static deliverable is.

    Returns ``(ok, problems)``.
    """
    import http.server
    import socketserver
    import threading
    import urllib.error
    import urllib.request

    folder = Path(folder)
    problems: list[str] = []
    target = folder / str(entry or "index.html")
    if not target.is_file():
        return False, [f"the entry point {entry!r} is not in the deliverable"]

    handler = _make_static_handler(folder)
    try:
        httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
    except OSError as e:
        return False, [f"could not start a local server for the deliverable: {e}"]
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{port}/{entry.lstrip('/')}"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                status = resp.status
                body = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            status = e.code
            body = ""
        except Exception as e:  # noqa: BLE001
            return False, [f"the deliverable did not answer: {e}"]
    finally:
        httpd.shutdown()
        httpd.server_close()

    if status != expect_status:
        problems.append(
            f"the deliverable answered HTTP {status}, expected {expect_status}")
    if expect_text and expect_text.lower() not in body.lower():
        problems.append(
            f"the delivered page does not contain {expect_text!r}")
    return not problems, problems


def _make_static_handler(folder: Path):
    """A static file handler bound to one folder."""
    import http.server

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(folder), **kw)

        def log_message(self, *a, **kw):  # silence the stderr spam
            return

    return Handler


def list_package(archive: Path) -> list[str]:
    """The names inside an archive, sorted. Empty when it cannot be read."""
    archive = Path(archive)
    try:
        if archive.suffix.lower() == ".zip":
            with zipfile.ZipFile(archive) as zf:
                return sorted(n for n in zf.namelist() if not n.endswith("/"))
        with tarfile.open(archive) as tf:
            return sorted(m.name for m in tf.getmembers() if m.isfile())
    except Exception:  # noqa: BLE001
        return []


def extract_package(archive: Path, dest: Path) -> list[str]:
    """Extract an archive into ``dest``. Returns the extracted names.

    Refuses an archive whose members escape ``dest``: a deliverable
    that a customer opens must not be able to write outside the folder
    it was extracted into.
    """
    archive = Path(archive)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    written: list[str] = []
    if archive.suffix.lower() == ".zip":
        with zipfile.ZipFile(archive) as zf:
            for name in zf.namelist():
                if name.endswith("/"):
                    continue
                target = (dest / name).resolve()
                if not str(target).startswith(str(dest_resolved)):
                    raise PackageError(
                        f"the archive contains an unsafe path: {name!r}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(name) as src, target.open("wb") as out:
                    out.write(src.read())
                written.append(name)
    else:
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                target = (dest / member.name).resolve()
                if not str(target).startswith(str(dest_resolved)):
                    raise PackageError(
                        f"the archive contains an unsafe path: {member.name!r}")
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    continue
                with src, target.open("wb") as out:
                    out.write(src.read())
                written.append(member.name)
    return sorted(written)
