"""A LOCKFILE IS THE RESOLVER'S OUTPUT, NOT SOMETHING YOU TYPE (v2.2.318).

Found LIVE on the customer's own job, measured on the deployed v2.2.317
build, 2026-11-22: the LumiGreet job
``44c4247c-b201-4c5f-aa68-6a773cb85135`` (Software Developer Corp
``b0882d0f5ac3``).

WHAT HAPPENED

The QC rejected the lockfile with a verdict that is exactly right::

    FAIL -- the lockfile is hand-written and not installable: it lists only
    the direct deps, with no transitive closure and no integrity hashes, so
    the exact command a reviewer would run (`npm ci`) aborts.

The kernel then asked the worker to "write the file now:
write_file(path=..., content=...)". And that instruction is a dead end.
The QC asked for the FULL TRANSITIVE CLOSURE with the REAL integrity
hashes -- measured on this very ``package.json`` that is **382 packages**
and **184 893 bytes** of lockfile. A model cannot type that, and it
cannot be faked: the integrity hashes are the registry's SHA-512 of each
tarball, so they are either the real ones or they are wrong.

Forty pieces tried to produce that lockfile. The kernel refused the tool
that could produce it and pointed at the one that cannot.

THE RULE

A deliverable is written by the tool that can PRODUCE it.

* A TEXT deliverable is written by ``write_file``: the model authors it.
* A BINARY deliverable is written by ``run_python``: the model writes the
  real bytes.
* A LOCKFILE is written by the RESOLVER: the content is computed from the
  dependency tree and the registry, not by an author. So the kernel runs
  npm itself -- the real npm, the one the customer will run -- and the
  file that lands is the file npm produces.

This module is that resolver. It does not invent the lockfile: it runs
npm over the job's own ``package.json`` and copies npm's own output to
the path the job owes.

The npm the product needs is not in the image (there is no node and no
npm), and the container cannot install one at runtime from a package
manager. But node itself is a download, and the node distribution SHIPS
npm with it -- so the resolver fetches node once into a shared cache
folder and then runs npm from there.

Measured live in the deployed container, 2026-11-22, on the customer's own
``package.json``: node v22.14.0 fetched in 1.5 s, and::

    $ npm install --package-lock-only --ignore-scripts
    up to date in 15s
    -> package-lock.json: 184 893 bytes, lockfileVersion 3,
       382 packages, 381 with an integrity hash

against the hand-written file the job had: 13 176 bytes, 26 packages,
**0** integrity hashes.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

#: The lockfiles npm itself produces. A file with any other name is not
#: something this resolver may write.
LOCKFILE_NAMES = ("package-lock.json", "npm-shrinkwrap.json")

#: The node distribution that ships npm with it. Pinned so the resolver's
#: output does not change under the product's feet.
NODE_VERSION = "v22.14.0"
NODE_URL = "https://nodejs.org/dist/{v}/node-{v}-linux-x64.tar.xz"

#: ``--package-lock-only`` writes the lockfile and NOTHING else: no
#: ``node_modules``, no lifecycle scripts, no audit, no funding prompt.
NPM_ARGS = ("install", "--package-lock-only", "--ignore-scripts",
            "--no-audit", "--no-fund")

#: npm resolved this project's whole closure in 15 s. The budget is
#: generous because the FIRST call also has to fetch node.
RESOLVE_TIMEOUT_S = 600.0

_UA = {"User-Agent": "agent-corp/1.0"}


def is_a_lockfile(name: str) -> bool:
    """True when the file is one of npm's lockfiles.

    v2.2.318. The NAME is the whole question: a file called
    ``package-lock.json`` is the resolver's output and nothing else --
    it is not a file a model writes by hand.
    """
    base = os.path.basename(str(name or "").strip().lower())
    return base in LOCKFILE_NAMES


def cache_dir() -> Path:
    """The shared folder the toolchain is cached in.

    v2.2.318. The cache is under the DATA ROOT, not under a company, so
    the two companies share one copy of node: it is 120 MB extracted and
    it is the same bytes for everybody.
    """
    from .paths import data_root
    return Path(data_root()) / ".toolcache"


def _download(url: str, dest: Path, timeout: float = 180.0) -> None:
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        with open(dest, "wb") as fh:
            shutil.copyfileobj(resp, fh)


def _extract(tar_path: Path, into: Path) -> None:
    with tarfile.open(tar_path, "r:xz") as tf:
        try:
            tf.extractall(into, filter="data")
        except TypeError:  # noqa: PERF203 -- python < 3.12 has no filter=
            tf.extractall(into)


def ensure_node(cache: Path | None = None) -> Path:
    """The folder holding ``node`` and ``npm``, fetching them if needed.

    Returns the ``bin`` folder. The node distribution ships npm with it,
    so one download gives the product both.
    """
    cache = Path(cache) if cache is not None else cache_dir()
    bin_dir = cache / "node" / "bin"
    if (bin_dir / "node").exists() and (bin_dir / "npm").exists():
        return bin_dir
    cache.mkdir(parents=True, exist_ok=True)
    tar_path = cache / ("node-%s.tar.xz" % NODE_VERSION)
    if not tar_path.exists():
        _download(NODE_URL.format(v=NODE_VERSION), tar_path)
    unpacked = cache / ("node-%s-linux-x64" % NODE_VERSION)
    if not unpacked.is_dir():
        _extract(tar_path, cache)
    target = cache / "node"
    if target.is_dir() and not (target / "bin" / "npm").exists():
        shutil.rmtree(target, ignore_errors=True)
    if not target.is_dir():
        shutil.move(str(unpacked), str(target))
    return bin_dir


def summarize_lockfile(text: str) -> dict[str, Any]:
    """What a lockfile actually contains.

    v2.2.318. The numbers the QC cares about, read from the file: how
    many packages the closure has, and how many of them carry the
    registry's integrity hash. A lockfile with packages but no integrity
    hashes is the broken one this whole rule exists for.
    """
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001 -- a broken lockfile is a fact, not a crash
        return {"packages": 0, "integrity": 0, "lockfileVersion": 0}
    if not isinstance(data, dict):
        return {"packages": 0, "integrity": 0, "lockfileVersion": 0}
    packages = data.get("packages")
    packages = packages if isinstance(packages, dict) else {}
    integrity = sum(1 for value in packages.values()
                    if isinstance(value, dict) and value.get("integrity"))
    version = data.get("lockfileVersion")
    return {
        "packages": len(packages),
        "integrity": integrity,
        "lockfileVersion": version if isinstance(version, int) else 0,
    }


async def resolve_lockfile(job_dir: Path, out_path: Path, *,
                           timeout_s: float = RESOLVE_TIMEOUT_S,
                           node_bin: Path | None = None) -> dict[str, Any]:
    """Produce the REAL lockfile at ``out_path``, the way npm produces it.

    The job's own ``package.json`` is resolved against the npm registry
    and npm's own output is written to ``out_path``. Nothing else in the
    job's folder is touched: npm runs in a temporary folder, so the
    deliverable gains exactly one file -- the one it was owed.
    """
    job_dir = Path(job_dir)
    out_path = Path(out_path)
    manifest = job_dir / "package.json"
    if not manifest.is_file():
        return {"error": (
            "there is no package.json next to %s, so there is nothing to "
            "resolve. A lockfile is the resolver's output for a manifest."
            % out_path.name)}
    try:
        bin_dir = Path(node_bin) if node_bin is not None \
            else await asyncio.to_thread(ensure_node)
    except Exception as exc:  # noqa: BLE001 -- the network can fail
        return {"error": (
            "npm could not be made available (%s: %s). The registry is "
            "reachable but the node distribution is not, so the lockfile "
            "cannot be resolved here." % (type(exc).__name__, exc))}
    npm = bin_dir / "npm"
    if not npm.exists():
        return {"error": (
            "npm is not available at %s, so the lockfile cannot be "
            "resolved." % npm)}
    env = dict(os.environ)
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    env["npm_config_cache"] = str(cache_dir() / "npmcache")
    env["npm_config_audit"] = "false"
    env["npm_config_fund"] = "false"
    env["npm_config_update_notifier"] = "false"
    with tempfile.TemporaryDirectory(prefix="agent-corp-lock-") as tmp:
        work = Path(tmp)
        shutil.copy2(manifest, work / "package.json")
        npmrc = job_dir / ".npmrc"
        if npmrc.is_file():
            shutil.copy2(npmrc, work / ".npmrc")
        try:
            proc = await asyncio.create_subprocess_exec(
                str(npm), *NPM_ARGS, cwd=str(work), env=env,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        except Exception as exc:  # noqa: BLE001
            return {"error": "npm could not be started: %s: %s" % (
                type(exc).__name__, exc)}
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(),
                                                   timeout=timeout_s)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
            return {"error": (
                "npm did not finish in %d seconds, so the lockfile was NOT "
                "written. The registry may be unreachable." % timeout_s)}
        if proc.returncode != 0:
            detail = (err_b or b"").decode("utf-8", "replace").strip()
            if not detail:
                detail = (out_b or b"").decode("utf-8", "replace").strip()
            return {"error": (
                "npm could not resolve the dependencies in package.json, so "
                "the lockfile was NOT written. npm said: %s" % (detail[-1500:]))}
        produced = work / "package-lock.json"
        if not produced.is_file():
            return {"error": (
                "npm finished but wrote no lockfile, so nothing was written "
                "to %s." % out_path.name)}
        text = produced.read_text(encoding="utf-8")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    info = summarize_lockfile(text)
    return {
        "ok": True,
        "path": str(out_path),
        "bytes": len(text.encode("utf-8")),
        "packages": info["packages"],
        "integrity": info["integrity"],
        "lockfileVersion": info["lockfileVersion"],
    }
