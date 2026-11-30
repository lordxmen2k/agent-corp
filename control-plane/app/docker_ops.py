"""Docker orchestration: spawn, stop, restart, delete company containers.

If the docker SDK isn't available (sandbox / no Docker host), the
operations fall back to a "subprocess" mode that runs the company
container in-process. This lets the system boot end-to-end in
environments without Docker (CI, local dev on macOS without Docker
Desktop, etc.) while keeping the production path identical.

v0.8.18: subprocess mode is now backed by a process supervisor
(in-memory registry keyed by company_id). On control-plane boot
and every 30 seconds thereafter, the supervisor walks the company
table and respawns any subprocess that died — which is what was
happening on every ``up`` cycle before, because the subprocesses
are children of the control-plane container and get reaped when
it exits. See respawn_all_dead() for the entry point and
control-plane/app/main.py:supervisor_loop for the caller.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("agent-corp.docker")


# v2.2.62: the cap on a company's stdout log.
#
# The live company sat on a 217 MB container.log for ~250 jobs. The
# subprocess writes to it in APPEND mode for the life of the company,
# so the only way to bound it without breaking the handle is to trim
# IN PLACE: keep the tail, overwrite the file from the start.
CONTAINER_LOG_MAX_BYTES = int(
    os.environ.get("AGENT_CONTAINER_LOG_MAX_BYTES", str(32 * 1024 * 1024)))


def _trim_container_log(path: Path, keep_bytes: int | None = None) -> bool:
    """Trim a company's stdout log IN PLACE, keeping its tail.

    v2.2.62. The subprocess holds this file open in append mode, so the
    file must keep its identity: replacing it (rename) would leave the
    subprocess writing into an unlinked inode and the disk would keep
    growing. So the trim rewrites the file's CONTENTS: the tail moves
    to the front, and the file is truncated to that size.

    The tail is kept because the head of a 217 MB log is from a job
    nobody is looking at any more.

    Never raises. A trim that fails leaves the file as it was.
    """
    keep = CONTAINER_LOG_MAX_BYTES if keep_bytes is None else int(keep_bytes)
    try:
        size = path.stat().st_size
    except OSError:
        return False
    if size <= keep:
        return False
    try:
        with open(path, "r+b") as fh:
            fh.seek(size - keep)
            fh.readline()  # drop the partial first line
            tail = fh.read()
        header = (f"# trimmed {size} -> {len(tail)} bytes by agent-corp "
                  f"(the head of this log was dropped)\n").encode("utf-8")
        with open(path, "r+b") as fh:
            fh.seek(0)
            fh.write(header)
            fh.write(tail)
            fh.truncate()
        log.info("trimmed %s from %d to %d bytes", path.name, size,
                 len(tail) + len(header))
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("could not trim %s: %s", path, e)
        return False


@dataclass
class ContainerInfo:
    container_id: str | None
    network_alias: str
    port: int
    backend: str          # "docker" or "subprocess"
    # v0.8.4: the URL the control plane uses to reach this company.
    # - Docker mode: f"http://{network_alias}:{port}" (company is on
    #   the bridge network with this alias; the random host port
    #   is NOT reachable from inside other containers).
    # - Subprocess mode: f"http://localhost:{port}" (subprocess is
    #   on the control plane's host loopback).
    base_url: str = ""


# v0.8.18: registry of live subprocesses. Keyed by company_id.
# Populated by _spawn_subprocess; consulted by respawn_all_dead and
# the periodic supervisor loop in main.py. The registry is the
# source of truth for "is this company alive right now?" — the
# container.pid file on the volume is just a hint that can go stale
# (e.g. when the control plane exits and a different process later
# inherits the PID by chance).
@dataclass
class _SubprocessRecord:
    proc: subprocess.Popen
    company_id: str
    volume: Path
    port: int
    network_alias: str
    base_url: str


_subprocess_registry: dict[str, _SubprocessRecord] = {}
_registry_lock = threading.Lock()


def _company_url(network_alias: str, port: int, backend: str) -> str:
    """Compute the URL the control plane should use to reach the company.

    In docker mode the company is on the bridge network with the
    given alias; reaching it via `localhost` from the control-plane
    container doesn't work (localhost = the control-plane container's
    own loopback, not the host's). The alias is the right address.

    In subprocess mode the company process runs on the control plane's
    own host loopback, so `localhost:{port}` is correct.
    """
    if backend == "docker":
        return f"http://{network_alias}:{port}"
    return f"http://localhost:{port}"


def _docker_available() -> bool:
    try:
        import docker  # type: ignore
        c = docker.from_env()
        c.ping()
        return True
    except Exception as e:
        # v0.8.11: log the reason so a silent fallback to subprocess
        # mode (which gives every company an unreachable localhost
        # base_url) is visible in the boot log.
        import logging
        logging.getLogger("agent-corp.docker").warning(
            "docker mode unavailable, falling back to subprocess: %s",
            e,
        )
        return False


USE_DOCKER = _docker_available()
import logging
logging.getLogger("agent-corp.docker").info(
    "spawn backend: %s", "docker" if USE_DOCKER else "subprocess"
)


def find_free_port(preferred: int = 7000) -> int:
    """Bind to port 0 to let the OS pick, then return it."""
    s = socket.socket()
    s.bind(("", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def create_volume(company_id: str, base_data_dir: Path) -> Path:
    v = base_data_dir / "companies" / company_id
    v.mkdir(parents=True, exist_ok=True)
    (v / "workspace").mkdir(exist_ok=True)
    (v / "agents").mkdir(exist_ok=True)
    return v


def write_company_config(volume: Path, config: dict[str, Any]) -> None:
    (volume / "company.json").write_text(json.dumps(config, indent=2), encoding="utf-8")


def patch_company_config(volume: Path, changes: dict[str, Any]) -> dict[str, Any]:
    """v2.2.357. Change a few facts in the company's own company.json.

    The file is the company's SOURCE OF TRUTH at run time: the kernel
    reads it for the company's policy and for the scope the agents judge
    a brief against, and the company runtime booted from it. So the
    control plane writes the same facts here that it writes in the
    database -- one company, one set of facts.

    The write is a MERGE. A patch that changes the policy must not drop
    the personas, the guardrails or the capabilities on the way.
    """
    p = volume / "company.json"
    config: dict[str, Any] = {}
    if p.exists():
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                config = loaded
        except Exception:
            config = {}
    for key, value in changes.items():
        if key == "never_decline":
            policy = config.get("policy")
            policy = dict(policy) if isinstance(policy, dict) else {}
            policy["never_decline"] = bool(value)
            config["policy"] = policy
        else:
            config[key] = value
    write_company_config(volume, config)
    return config


def write_providers(volume: Path, providers: dict[str, str]) -> None:
    # providers is {provider: api_key}
    (volume / "providers.json").write_text(json.dumps(providers, indent=2), encoding="utf-8")
    try:
        os.chmod(volume / "providers.json", 0o600)
    except Exception:
        pass


# ---- subprocess registry helpers (v0.8.18) ----

def _register_subprocess(rec: _SubprocessRecord) -> None:
    """Add (or replace) the registry entry for rec.company_id.

    If an old entry exists for the same company, this terminates
    its process — we never want two live subprocesses for the same
    company (port conflict + duplicate agent loops)."""
    with _registry_lock:
        old = _subprocess_registry.get(rec.company_id)
        if old is not None and old.proc is not rec.proc:
            try:
                if old.proc.poll() is None:
                    old.proc.terminate()
            except Exception:
                pass
        _subprocess_registry[rec.company_id] = rec


def _unregister_subprocess(company_id: str) -> None:
    with _registry_lock:
        _subprocess_registry.pop(company_id, None)


def get_subprocess_record(company_id: str) -> _SubprocessRecord | None:
    """Return the live subprocess record for a company, or None.

    A record is "live" iff its proc.poll() is None (the process
    hasn't exited). Dead records are pruned as a side effect so
    the supervisor sees a clean view of the world."""
    with _registry_lock:
        rec = _subprocess_registry.get(company_id)
        if rec is None:
            return None
        if rec.proc.poll() is not None:
            _subprocess_registry.pop(company_id, None)
            return None
        return rec


def list_managed_subprocesses() -> list[str]:
    """Return the company_ids of all currently-live subprocesses."""
    with _registry_lock:
        live: list[str] = []
        for cid, rec in list(_subprocess_registry.items()):
            if rec.proc.poll() is None:
                live.append(cid)
            else:
                _subprocess_registry.pop(cid, None)
        return live


def reset_registry_for_tests() -> None:
    """Clear the in-memory registry. Tests only — never call from
    production code. Subprocesses are NOT terminated; callers that
    want to clean up should call stop_company_container first."""
    with _registry_lock:
        _subprocess_registry.clear()


# ---- spawn ----

def spawn_company_container(
    company_id: str,
    volume: Path,
    network_alias: str,
    port: int,
    image: str = "agent-corp-company:latest",
) -> ContainerInfo:
    """Spawn a company container.

    In Docker mode: docker run with --network-alias, volume mount, port publish.
    In subprocess mode: launch the company app as a background subprocess that
    listens on the given port. The subprocess path is what powers the dev /
    sandbox experience.
    """
    if USE_DOCKER:
        try:
            import docker  # type: ignore
            client = docker.from_env()
            # v0.8.3: pass through any provider API keys that are
            # present in our env. The control plane inherits them
            # from docker-compose env interpolation (or the host
            # shell), but the spawned company container does NOT
            # inherit them by default. Without this, every company
            # booted via docker mode hits RealModelClient with an
            # empty key and 401s on the first model call.
            env: dict[str, str] = {
                "COMPANY_ID": company_id,
                "COMPANY_PORT": str(port),
                "AGENT_CORP_DATA": "/data",
            }
            for k, v in os.environ.items():
                if k.endswith("_API_KEY") and v:
                    env[k] = v
            # v2.2.158: the operator's provider connections, under the
            # same rule as the subprocess path -- the connection the
            # operator set wins over the deployment's env.
            _apply_connection_registry(env)
            # v2.0: also tell the Bot where to find the secrets config
            # file so it can pick up keys we don't have inline.
            bot_volumes = {str(volume): {"bind": "/data", "mode": "rw"}}
            secrets_file = os.environ.get("AGENT_CORP_SECRETS_FILE", "/etc/agent-corp/secrets.env")
            host_secrets = os.environ.get("AGENT_CORP_SECRETS_HOST")
            if host_secrets and Path(host_secrets).is_file():
                env["AGENT_CORP_SECRETS_FILE"] = secrets_file
                bot_volumes[host_secrets] = {"bind": secrets_file, "mode": "ro"}
            container = client.containers.run(
                image=image,
                name=f"agent-corp-company-{company_id}",
                network="agent-corp-net",
                environment=env,
                volumes=bot_volumes,
                ports={f"{port}/tcp": port},
                detach=True,
                remove=True,
            )
            return ContainerInfo(
                container_id=container.id,
                network_alias=network_alias,
                port=port,
                backend="docker",
                base_url=_company_url(network_alias, port, "docker"),
            )
        except Exception as e:
            log.warning("docker spawn failed, falling back to subprocess: %s", e)
    # subprocess fallback
    info = _spawn_subprocess(company_id, volume, network_alias, port)
    info.base_url = _company_url(network_alias, port, info.backend)
    return info


def _apply_connection_registry(env: dict[str, str], company_key_vars: set[str] | None = None) -> None:
    """Merge the operator's provider connections into the company's env.

    v2.2.158. The rule, in one line:

        a company's own key (providers.json)
            > the operator's stored connection key
            > the deployment's env

    The company's own key wins, because the company asked for that key
    by name. The operator's connection key wins over the deployment's
    env, because that is the whole point of the feature: the operator
    edits the connection in the product, and the company runs under
    what the operator set -- not under whatever the deployment
    happened to be started with.

    A DISABLED connection contributes nothing at all, and a connection
    with no endpoint never clears an env var the deployment already
    set.

    v2.2.355. AND A DISABLED PROVIDER IS OUT -- FOR EVERYBODY.

    The registry only carries what is ENABLED, so on its own it can
    only ADD. But the company's environment was inherited from the
    control plane, and the deployment's key for a provider the
    operator DISABLED was in it already. "Disabled" means the operator
    took that provider out of the wiring: a company that still held
    the key would keep calling it, and the product would say
    "disabled" while the cloud did the work.

    So the disabled providers' variables are REMOVED -- the
    deployment's key, the connection's key, AND the company's own key
    for that provider. A provider the operator took out of the
    deployment is out of the deployment, not only out of the
    connection. The company's own key still wins among the keys that
    ARE wired.
    """
    company_key_vars = company_key_vars or set()
    try:
        from app.connections import spawn_env

        registry = spawn_env()
    except Exception as e:  # noqa: BLE001
        # The registry is an addition, not a requirement: a control
        # plane that cannot read it still starts the company.
        log.warning("could not read the connection registry: %s", e)
        return
    for env_key, value in registry.items():
        if env_key.endswith("_API_KEY") and env_key in company_key_vars:
            continue
        env[env_key] = value
    # v2.2.355. A DISABLED PROVIDER IS OUT. See the docstring above.
    for provider in _disabled_connection_providers():
        for suffix in ("_API_KEY", "_BASE_URL", "_PROBE_MODEL"):
            env.pop(f"{provider.upper()}{suffix}", None)


def _disabled_connection_providers() -> list[str]:
    """The providers whose connection the operator has DISABLED.

    The list of connections is the operator's own switchboard, so it
    is the only thing that knows which providers are out. A control
    plane that cannot read it cannot take a provider out -- and says
    so rather than pretending the company is wired.
    """
    try:
        from app.connections import list_connections
    except Exception as e:  # noqa: BLE001
        log.warning("could not read the connection registry: %s", e)
        return []
    return [str(c.get("provider") or "") for c in list_connections()
            if not c.get("enabled")]


def _spawn_subprocess(company_id: str, volume: Path, network_alias: str, port: int) -> ContainerInfo:
    """Spawn the company as a local subprocess. For dev + sandbox.

    The subprocess is `python -m app.main` with the company ID + port
    in the env. It will listen on 0.0.0.0:port and serve the company
    HTTP API + WebSocket.

    v0.8.18: registers the spawned process in _subprocess_registry
    so the supervisor can find it again on the next control-plane
    boot / mid-flight crash.
    """
    # look for the company image in the workspace
    project_root = Path(__file__).resolve().parents[2]
    company_app = project_root / "company-image" / "app" / "main.py"
    if not company_app.exists():
        raise FileNotFoundError(f"company app not found at {company_app}")
    log_path = volume / "container.log"
    # v2.2.62: the company's stdout log is bounded too.
    #
    # The live company's container.log was 217 MB for ~250 jobs. The
    # subprocess holds this file open in APPEND mode, so the trim has
    # to happen IN PLACE -- replacing the file would leave the
    # subprocess writing into an unlinked inode and the disk would keep
    # growing anyway.
    _trim_container_log(log_path)
    log_fp = open(log_path, "a", encoding="utf-8")
    env = os.environ.copy()
    env.update({
        "COMPANY_ID": company_id,
        "COMPANY_PORT": str(port),
        "COMPANY_NETWORK_ALIAS": network_alias,
        "AGENT_CORP_DATA": str(volume.parent.parent),  # root data dir
    })
    # v2.2.4: point the company subprocess at the CONTROL PLANE's Bot DB.
    # AGENT_CORP_DATA for the subprocess is the companies root (where the
    # company volume lives), so the default resolution would open the
    # empty /data/companies/control-plane.sqlite stub instead of the real
    # DB — and every per-Bot setting (model chain, thinking mode) would
    # be invisible to the runtime.
    try:
        cp_data = Path(os.environ.get("AGENT_CORP_DATA", "/data"))
        env["AGENT_CORP_BOT_DB"] = str(cp_data / "control-plane.sqlite")
    except Exception:
        pass
    # Pass API keys from the volume's providers.json via env vars
    #
    # v2.2.158: the keys set here are the COMPANY's own keys, and they
    # win over everything else -- see _apply_connection_registry.
    company_key_vars: set[str] = set()
    providers_path = volume / "providers.json"
    if providers_path.exists():
        try:
            providers = json.loads(providers_path.read_text(encoding="utf-8"))
            for prov, key in providers.items():
                env_var = f"{prov.upper()}_API_KEY"
                if key and not env.get(env_var):
                    env[env_var] = key
                    company_key_vars.add(env_var)
        except Exception as e:
            log.warning("could not load providers.json: %s", e)
    # Always pass through any pre-existing API key env vars (e.g. the one the
    # control plane was launched with). This is essential for the dev / sandbox
    # case where the subprocess needs to inherit keys that weren't written to
    # providers.json because the user supplied them via env, not the dashboard.
    #
    # v2.2.355: this comes BEFORE the registry, and that order is the
    # rule. The operator's connection beats the deployment's env -- that
    # is the whole point of the feature -- and a DISABLED connection has
    # to be able to take its provider out of the company's env, which it
    # can only do if nothing puts the key back afterwards.
    for k, v in os.environ.items():
        if k.endswith("_API_KEY") and v and not env.get(k):
            env[k] = v
    # v2.2.158: the operator's provider connections, merged under the
    # rule above -- the company's own key first, then the connection
    # the operator set, then the deployment's env.
    _apply_connection_registry(env, company_key_vars)
    proc = subprocess.Popen(
        [sys.executable, "-m", "app.main"],
        # Start the company subprocess with cwd on its own volume so that
        # any relative-path file writes (e.g. agent `write_file` calls
        # with paths like "drafts/foo.md") land on the volume, not in the
        # project source tree. Without this, every company's draft files
        # end up scattered in /workspace/ after a multi-company run.
        #
        # We also prepend the company-image PARENT directory to PYTHONPATH
        # so `app.main` is importable — cwd is on the volume, not the
        # source tree, so the implicit cwd-based import no longer works.
        # We need the PARENT (e.g. /workspace/company-image) so Python can
        # find the `app` package, not the `app/` directory itself.
        cwd=str(volume),
        env={**env, "PYTHONPATH": str(company_app.parent.parent) + os.pathsep + env.get("PYTHONPATH", "")},
        stdout=log_fp,
        stderr=subprocess.STDOUT,
    )
    # write the PID so we can kill later
    (volume / "container.pid").write_text(str(proc.pid), encoding="utf-8")
    # v0.8.18: register with the in-memory registry so the supervisor
    # can find this subprocess again on the next control-plane boot
    # (or mid-flight crash detection). The registry is the source
    # of truth for "is this company alive right now?" — the PID file
    # is just a hint that can go stale.
    base_url = _company_url(network_alias, port, "subprocess")
    _register_subprocess(_SubprocessRecord(
        proc=proc,
        company_id=company_id,
        volume=volume,
        port=port,
        network_alias=network_alias,
        base_url=base_url,
    ))
    return ContainerInfo(
        container_id=f"subprocess-{proc.pid}",
        network_alias=network_alias,
        port=port,
        backend="subprocess",
        # filled in by the caller via _company_url
        base_url="",
    )


def _pid_alive(pid: int) -> bool:
    """Is this pid still running? WITHOUT signalling it.

    v2.2.44. ``os.kill(pid, 0)`` is the POSIX way to ask "does this
    process exist?", and on Windows it is the opposite: CPython maps any
    signal other than CTRL_C_EVENT / CTRL_BREAK_EVENT to
    ``TerminateProcess(handle, signal)``. So ``os.kill(pid, 0)`` on
    Windows TERMINATES the process with exit code 0, and it never
    raises ProcessLookupError. The old liveness loop was therefore
    both wrong and dangerous -- it killed a process it meant to look
    at.

    This asks the question without touching the process: on Windows it
    opens a SYNCHRONIZE handle (which needs no terminate rights) and
    checks the exit code; on POSIX the old behaviour is correct.
    """
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            SYNCHRONIZE = 0x00100000
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = k32.OpenProcess(
                SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION,
                False, pid)
            if not handle:
                return False
            try:
                code = wintypes.DWORD()
                if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                STILL_ACTIVE = 259
                return code.value == STILL_ACTIVE
            finally:
                k32.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # It exists; we just may not signal it.
        return True
    return True


def stop_company_container(volume: Path) -> bool:
    """Stop the company subprocess that belongs to ``volume``.

    v2.2.44. The company is stopped through the REGISTRY, not through
    the PID file.

    The PID file was always a hint -- the module's own comment says so
    ("the PID file is just a hint that can go stale"). But it was the
    thing we KILLED, and a stale PID on Windows is a loaded gun:

    * ``os.kill(pid, 15)`` on a PID the OS has already recycled opens
      whatever process now owns that PID with PROCESS_ALL_ACCESS and
      terminates it. The live boot test lost its own test process
      this way -- no traceback, no output, just gone.
    * ``os.kill(pid, 0)`` is not a liveness check on Windows at all; it
      is TerminateProcess with exit code 0. The old loop meant to ASK
      whether the company was still alive, and KILLED it instead.

    So: if the registry knows the process, we use the process object
    (``proc.terminate()`` / ``proc.kill()``), which can only ever hit
    the process we started. The PID file is a fallback for a company
    whose registry entry is gone -- a control-plane restart -- and even
    then it is verified with ``_pid_alive`` first.
    """
    company_id = volume.name
    pid_file = volume / "container.pid"
    rec = get_subprocess_record(company_id)
    stopped = False

    if rec is not None and rec.proc.poll() is None:
        # The registry has the real process object. Use it: it cannot
        # possibly refer to an unrelated process.
        try:
            rec.proc.terminate()
            try:
                rec.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                rec.proc.kill()
                try:
                    rec.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            stopped = True
        except Exception as e:  # noqa: BLE001
            log.warning("stop failed for %s: %s", company_id, e)
    else:
        # No registry record -- a company started by an earlier control
        # plane. The PID file is the only handle we have, and it may
        # be stale, so it is used carefully.
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
        except Exception:  # noqa: BLE001
            pid = None
        if pid and _pid_alive(pid):
            try:
                if os.name == "nt":
                    os.kill(pid, signal.SIGTERM)
                else:
                    os.kill(pid, 15)
                for _ in range(50):
                    if not _pid_alive(pid):
                        break
                    time.sleep(0.1)
                else:
                    if os.name == "nt":
                        os.kill(pid, signal.SIGTERM)
                    else:
                        os.kill(pid, 9)
                stopped = True
            except Exception as e:  # noqa: BLE001
                log.warning("stop failed for %s (pid %s): %s",
                            company_id, pid, e)
        elif pid:
            log.info("stop: %s (pid %s) is already gone", company_id, pid)

    try:
        pid_file.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
    _unregister_subprocess(company_id)
    return stopped


def is_container_running(volume: Path) -> bool:
    """v0.8.18: prefer the in-memory registry (authoritative) over
    the PID file (a stale hint). Falls back to the PID file for
    subprocesses that were spawned in a previous control-plane
    process whose registry is empty (i.e. just after a restart).

    v0.8.20: even if the PID/file says alive, do a 1-second TCP probe
    to the company's stored port. If the port refuses, treat the
    subprocess as dead so the supervisor respawns it. This catches
    the case where the OS pid got reused and the pid_file is stale
    even though `os.kill(pid, 0)` succeeds.
    """
    rec = get_subprocess_record(volume.name)
    if rec is not None and rec.proc.poll() is None:
        # Active record AND child still alive. Probe the port as a
        # belt-and-suspenders check; if it refuses, kill the record.
        from app.db import make_session  # local import avoids cycles
        s = make_session()
        try:
            row = s.query(Company).filter_by(id=volume.name).first()
        finally:
            s.close()
        if row and not _port_responsive(row.container_port):
            _unregister_subprocess(volume.name)
            try:
                rec.proc.terminate()
            except Exception:
                pass
            return False
        return True
    pid_file = volume / "container.pid"
    if not pid_file.exists():
        return False
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        os.kill(pid, 0)
    except (ProcessLookupError, ValueError):
        return False
    # PID exists AND is alive — but maybe it was reused by an
    # unrelated process. Probe the port too.
    from app.db import make_session
    s = make_session()
    try:
        row = s.query(Company).filter_by(id=volume.name).first()
    finally:
        s.close()
    if row and not _port_responsive(row.container_port):
        # Likely a stale pid file. Treat as dead so the supervisor
        # respawns.
        try:
            pid_file.unlink(missing_ok=True)
        except Exception:
            pass
        return False
    return True


def _port_responsive(port: int, timeout: float = 1.0) -> bool:
    """Quick TCP connect to localhost:port. Used to detect live
    subprocesses whose PID file is lying."""
    import socket as _socket
    if not port:
        return False
    try:
        with _socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def delete_company_volume(volume: Path) -> None:
    """Stop the container if running, then nuke the volume."""
    stop_company_container(volume)
    import shutil
    if volume.exists():
        shutil.rmtree(volume, ignore_errors=True)


# ---- supervisor (v0.8.18) ----

def respawn_subprocess(
    company_id: str,
    volume: Path,
    network_alias: str,
    port: int | None = None,
) -> ContainerInfo | None:
    """Spawn (or re-spawn) the subprocess for a company.

    Idempotent: if a live subprocess is already registered for
    ``company_id``, returns its ContainerInfo without spawning a
    new one. Otherwise kills any stale registry entry, picks a
    fresh free port (or uses the supplied ``port``), spawns a new
    ``python -m app.main`` child, and returns the new ContainerInfo.

    Returns ``None`` if the company app's source is missing on disk
    (the same precondition that made the original create-company
    call fail — we don't fabricate a different one for the respawn).
    """
    existing = get_subprocess_record(company_id)
    if existing is not None:
        return ContainerInfo(
            container_id=f"subprocess-{existing.proc.pid}",
            network_alias=existing.network_alias,
            port=existing.port,
            backend="subprocess",
            base_url=existing.base_url,
        )
    if port is None:
        port = find_free_port()
    info = _spawn_subprocess(company_id, volume, network_alias, port)
    # _spawn_subprocess leaves base_url="" for the caller to fill in
    # (mirrors the existing spawn_company_container contract); fill it
    # here so respawn_subprocess returns a fully-populated ContainerInfo.
    info.base_url = _company_url(network_alias, port, info.backend)
    return info


def respawn_all_dead(
    session_factory: Callable[[], Any],
) -> dict[str, list[str]]:
    """Walk the company table and respawn every dead subprocess.

    This is the entry point the control-plane lifespan calls on boot,
    and the supervisor loop calls every 30 seconds. It guarantees that
    companies survive control-plane container restarts: even though
    the subprocesses are children of the control-plane container and
    get reaped when it exits, the next boot walks the company table
    and re-spawns them on fresh ports, patching base_url as it goes.

    ``session_factory`` is a callable that returns a SQLAlchemy
    Session (e.g. ``session_scope`` from app.db). The supervisor
    doesn't import app.db directly so this module stays decoupled
    from the FastAPI request lifecycle.

    Returns a summary dict::

        {
          "respawned":      [<company_id>, ...],   # newly spawned this call
          "already_running":[<company_id>, ...],   # found alive in registry
          "skipped":        [<company_id>, ...],   # superseded / no volume / spawn error
        }

    Side effects:
      * patches the matching Company row's ``base_url``, ``container_id``,
        ``container_port``, and ``status`` (to 'running')
      * logs a single INFO line per respawn (so the user can grep
        ``agent-corp.docker`` in the control-plane logs)
    """
    # Imported here (not at module top) so this module is still
    # importable in test environments where app.db isn't on sys.path.
    from app.db import Company

    respawned: list[str] = []
    already_running: list[str] = []
    skipped: list[str] = []
    stopped: list[str] = []

    s = session_factory()
    try:
        rows = s.query(Company).all()
        # Snapshot the ids so we don't keep the session open while
        # spawning subprocesses (which can take a few seconds each).
        snapshot = [(r.id, r.status, r.volume_path, r.network_alias) for r in rows]
    finally:
        s.close()

    for cid, status, volume_path, network_alias in snapshot:
        if status in ("superseded", "deleted"):
            skipped.append(cid)
            continue
        volume = Path(volume_path)
        if not volume.exists():
            # v2.2.72: a company whose VOLUME IS GONE cannot be started.
            #
            # There is nothing to start it from, so the row stayed in
            # "starting" for ever: the dashboard showed a company that
            # was booting, and the supervisor logged a WARNING about it
            # every 30 seconds, for ever. That warning is what the
            # operator's log view shows, so it pushed the real warnings
            # out of sight -- a dead row shouting every 30 seconds.
            #
            # So the row is marked STOPPED (the status the dashboard
            # already renders as a neutral badge, and the status that
            # says the truth: this company is not running and will not
            # start), and the reason is logged ONCE. If the volume comes
            # back, the supervisor starts the company again and the row
            # returns to "running" -- the state is derived from the
            # world, not remembered.
            stopped.append(cid)
            skipped.append(cid)
            try:
                s2 = session_factory()
                try:
                    row = s2.query(Company).filter_by(id=cid).first()
                    if row is not None and row.status != "stopped":
                        row.status = "stopped"
                        row.updated_at = datetime.now().timestamp()
                        s2.commit()
                        log.warning(
                            "supervisor: company %s has no volume at %s -- "
                            "marked stopped; it cannot be started without "
                            "its data. Recreate it to bring it back.",
                            cid, volume,
                        )
                finally:
                    s2.close()
            except Exception:  # noqa: BLE001
                log.exception(
                    "supervisor: could not mark company %s stopped", cid)
            continue

        # v2.2.62: bound the company's stdout log. The supervisor
        # already walks every company every 30 seconds, so this is the
        # natural place to keep the disk from growing without bound: the
        # live company's container.log was 217 MB for ~250 jobs.
        _trim_container_log(volume / "container.log")

        existing = get_subprocess_record(cid)
        if existing is not None:
            # Belt-and-suspenders: even if the child is alive, check
            # the HTTP port. If the port refuses, the child is a zombie
            # (Python process alive but the HTTP server didn't open).
            # Treat as dead so we respawn.
            s2 = session_factory()
            try:
                row2 = s2.query(Company).filter_by(id=cid).first()
                port = row2.container_port if row2 else 0
            finally:
                s2.close()
            if not _port_responsive(port):
                log.warning(
                    "supervisor: company %s alive but port %s refuses; "
                    "treating as dead and respawning",
                    cid, port,
                )
                try:
                    existing.proc.terminate()
                except Exception:
                    pass
                _unregister_subprocess(cid)
                # fall through to respawn
            else:
                already_running.append(cid)
                continue

        # Pick a fresh free port. Reusing the old container_port
        # would race with whatever the previous (now-dead) child
        # was holding it on; the old child is gone in 99.9% of
        # cases but we don't gamble.
        try:
            port = find_free_port()
            info = respawn_subprocess(cid, volume, network_alias or f"company-{cid}", port)
            if info is None:
                skipped.append(cid)
                continue
            # Patch the DB row with the new URL/container_id/port
            s2 = session_factory()
            try:
                row = s2.query(Company).filter_by(id=cid).first()
                if row is not None:
                    row.base_url = info.base_url
                    row.container_id = info.container_id
                    row.container_port = info.port
                    row.status = "running"
                    row.updated_at = datetime.now().timestamp()
                    s2.commit()
            finally:
                s2.close()
            respawned.append(cid)
            log.info(
                "supervisor: respawned company %s on port %s (base_url=%s)",
                cid, info.port, info.base_url,
            )
        except FileNotFoundError as e:
            # Company app source missing — same error create_company
            # would have hit. Skip without crashing the supervisor.
            log.warning("supervisor: cannot respawn %s: %s", cid, e)
            skipped.append(cid)
        except Exception as e:
            log.warning("supervisor: failed to respawn %s: %s", cid, e)
            skipped.append(cid)

    log.info(
        "supervisor: respawned=%d already_running=%d skipped=%d stopped=%d",
        len(respawned), len(already_running), len(skipped), len(stopped),
    )
    return {
        "respawned": respawned,
        "already_running": already_running,
        "skipped": skipped,
        "stopped": stopped,
    }