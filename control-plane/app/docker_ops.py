"""Docker orchestration: spawn, stop, restart, delete company containers.

If the docker SDK isn't available (sandbox / no Docker host), the
operations fall back to a "subprocess" mode that runs the company
container in-process. This lets the system boot end-to-end in
environments without Docker (CI, local dev on macOS without Docker
Desktop, etc.) while keeping the production path identical.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("agent-corp.docker")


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


def write_providers(volume: Path, providers: dict[str, str]) -> None:
    # providers is {provider: api_key}
    (volume / "providers.json").write_text(json.dumps(providers, indent=2), encoding="utf-8")
    try:
        os.chmod(volume / "providers.json", 0o600)
    except Exception:
        pass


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
            container = client.containers.run(
                image=image,
                name=f"agent-corp-company-{company_id}",
                network="agent-corp-net",
                environment=env,
                volumes={str(volume): {"bind": "/data", "mode": "rw"}},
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


def _spawn_subprocess(company_id: str, volume: Path, network_alias: str, port: int) -> ContainerInfo:
    """Spawn the company as a local subprocess. For dev + sandbox.

    The subprocess is `python -m app.main` with the company ID + port
    in the env. It will listen on 0.0.0.0:port and serve the company
    HTTP API + WebSocket.
    """
    # look for the company image in the workspace
    project_root = Path(__file__).resolve().parents[2]
    company_app = project_root / "company-image" / "app" / "main.py"
    if not company_app.exists():
        raise FileNotFoundError(f"company app not found at {company_app}")
    log_path = volume / "container.log"
    log_fp = open(log_path, "a", encoding="utf-8")
    env = os.environ.copy()
    env.update({
        "COMPANY_ID": company_id,
        "COMPANY_PORT": str(port),
        "COMPANY_NETWORK_ALIAS": network_alias,
        "AGENT_CORP_DATA": str(volume.parent.parent),  # root data dir
    })
    # Pass API keys from the volume's providers.json via env vars
    providers_path = volume / "providers.json"
    if providers_path.exists():
        try:
            providers = json.loads(providers_path.read_text(encoding="utf-8"))
            for prov, key in providers.items():
                env_var = f"{prov.upper()}_API_KEY"
                if key and not env.get(env_var):
                    env[env_var] = key
        except Exception as e:
            log.warning("could not load providers.json: %s", e)
    # Always pass through any pre-existing API key env vars (e.g. the one the
    # control plane was launched with). This is essential for the dev / sandbox
    # case where the subprocess needs to inherit keys that weren't written to
    # providers.json because the user supplied them via env, not the dashboard.
    for k, v in os.environ.items():
        if k.endswith("_API_KEY") and v and not env.get(k):
            env[k] = v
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
    return ContainerInfo(
        container_id=f"subprocess-{proc.pid}",
        network_alias=network_alias,
        port=port,
        backend="subprocess",
        # filled in by the caller via _company_url
        base_url="",
    )


def stop_company_container(volume: Path) -> bool:
    pid_file = volume / "container.pid"
    if not pid_file.exists():
        return False
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        os.kill(pid, 15)
        # give it 5s to die cleanly
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                pid_file.unlink(missing_ok=True)
                return True
            time.sleep(0.1)
        # SIGKILL
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass
        pid_file.unlink(missing_ok=True)
        return True
    except Exception as e:
        log.warning("stop failed: %s", e)
        return False


def is_container_running(volume: Path) -> bool:
    pid_file = volume / "container.pid"
    if not pid_file.exists():
        return False
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, ValueError):
        return False


def delete_company_volume(volume: Path) -> None:
    """Stop the container if running, then nuke the volume."""
    stop_company_container(volume)
    import shutil
    if volume.exists():
        shutil.rmtree(volume, ignore_errors=True)
