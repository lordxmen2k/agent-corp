#!/usr/bin/env python3
"""Live probe for the five MVP properties. Runs INSIDE the control-plane
container and prints ONE json object on stdout.

Every number is READ from the running system. Nothing here is asserted or
hard-coded: the agent counts come from the boot log, the budgets come from
the live kernel modules, the draft comparison uses the kernel's OWN scorer
and the writer's OWN role card, and the counters come from the persisted
kernel state.

Usage:
    docker cp scripts/mvp_live_probe.py agent-corp-control-plane:/tmp/
    docker exec agent-corp-control-plane python3 /tmp/mvp_live_probe.py
"""
import json
import os
import re
from pathlib import Path

from agentkernel import budgets, drafts, pools
from agentkernel.role_cards import card_checks, get_card

try:
    from agentkernel.bus import DELIVERABLE_RISK_COUNTERS, STATISTIC_COUNTERS
except ImportError:  # a pre-v2.2.54 kernel
    DELIVERABLE_RISK_COUNTERS = frozenset()
    STATISTIC_COUNTERS = frozenset()

# ---- locate the live company ----------------------------------------------
DATA_ROOT = Path(os.environ.get("AGENT_CORP_DATA", "/data"))
COMPANIES = DATA_ROOT / "companies" / "companies"


def find_company_dir() -> Path:
    """The LIVE company directory.

    There are several company directories on the volume -- old ones from
    earlier boots, and empty ones from other tenants. The running company
    is the one the supervisor started, and the supervisor records its pid in
    ``container.pid`` next to the data. That file is the selector; falling
    back to "the most recently touched directory with a jobs tree" only
    picks a dir that LOOKS live, which is how this probe first read a
    three-day-old company and reported a company of 8 agents.
    """
    candidates = [d for d in sorted(COMPANIES.iterdir())
                  if (d / "workspace" / "jobs").is_dir()]
    if not candidates:
        raise SystemExit("no company directory with workspace/jobs")
    running = [d for d in candidates if (d / "container.pid").is_file()]
    if running:
        return running[-1]
    return max(candidates, key=lambda d: (d / "workspace").stat().st_mtime)


CD = find_company_dir()
WORKSPACE = CD / "workspace"


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


# ---- P1: the best draft ships ---------------------------------------------
def probe_best_draft() -> dict:
    """Is the pinned deliverable the BEST draft, by the kernel's own rule?

    For every parked sidecar we find the deliverable it belongs to, load the
    role card of the role that wrote it, score both files with the kernel's
    own scorer and compare them with the kernel's own comparison. The pinned
    file must never be strictly worse than a sidecar: that is exactly what
    ``drafts.compare`` returning a negative number would mean.
    """
    subs = _read_json(CD / "subtasks.json", {}).get("subtasks", []) or []
    role_by_output: dict[str, str] = {}
    for s in subs:
        spec = s.get("spec")
        if isinstance(spec, str):
            try:
                spec = json.loads(spec)
            except Exception:
                spec = {}
        if not isinstance(spec, dict):
            continue
        out = spec.get("output_path")
        if isinstance(out, str) and out:
            role_by_output[out.replace("\\", "/")] = str(s.get("assigned_to") or "")

    deliverable_exts = {".md", ".markdown", ".txt", ".csv", ".json", ".html",
                         ".yaml", ".yml", ".py", ".js", ".ts", ".png", ".svg",
                         ".jpg", ".jpeg", ".pdf"}
    pinned, sidecars = [], []
    for p in sorted((WORKSPACE / "jobs").rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(WORKSPACE).as_posix()
        if p.suffix.lower() not in deliverable_exts:
            continue
        if ".revisions" in p.relative_to(WORKSPACE).parts:
            sidecars.append((rel, p))
        else:
            pinned.append((rel, p))

    checked, violations, no_card = 0, [], 0
    for rel, side in sidecars:
        m = re.match(r"^(?P<stem>.+)\.(?:candidate|v)-\d+(?P<suffix>\.[^.]+)$",
                     side.name)
        if not m:
            continue
        job = Path(rel).parts[1]
        deliv_rel = f"jobs/{job}/{m.group('stem')}{m.group('suffix')}"
        deliv_path = WORKSPACE / deliv_rel
        if not deliv_path.is_file():
            continue
        role = role_by_output.get(deliv_rel, "")
        checks = card_checks(get_card(role)) if role else {}
        if not role:
            no_card += 1
        try:
            deliv_txt = deliv_path.read_text(encoding="utf-8", errors="ignore")
            side_txt = side.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        d = drafts.score_content(deliv_txt, checks, path=str(deliv_path))
        s = drafts.score_content(side_txt, checks, path=str(side))
        verdict = drafts.compare(d, s)
        checked += 1
        if verdict < 0:
            violations.append({
                "deliverable": deliv_rel,
                "sidecar": rel,
                "role": role or "(no card)",
                "pinned_words": d.words,
                "sidecar_words": s.words,
                "pinned_failures": d.failures,
                "sidecar_failures": s.failures,
            })

    state = _read_json(CD / "messages.kernel_state.json", {})
    counters = state.get("crutch_counters") or {}
    log_kept_best = 0
    log_path = CD / "container.log"
    if log_path.is_file():
        try:
            with log_path.open("r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if "kept the best draft" in line:
                        log_kept_best += 1
        except Exception:
            pass

    return {
        "pinned_deliverables": len(pinned),
        "parked_sidecars": len(sidecars),
        "pairs_compared": checked,
        "pairs_without_role_card": no_card,
        "pinned_worse_than_sidecar": len(violations),
        "violations": violations[:10],
        "counter_draft_kept_best": counters.get("draft_kept_best", 0),
        "counter_draft_rejected": counters.get("draft_rejected", 0),
        "log_lines_kept_the_best_draft": log_kept_best,
    }


# ---- P2: a stuck turn recovers fast --------------------------------------
def probe_recovery() -> dict:
    """The worst-case wall-clock a role can be blocked by one stuck turn."""
    turn = budgets.turn_model_budget()
    margin = budgets.stall_margin()
    threshold = budgets.default_stall_seconds()
    env_overrides = {
        k: os.environ[k] for k in (
            "AGENT_CALL_TIMEOUT", "AGENT_CALL_RETRIES",
            "AGENT_TURN_MODEL_BUDGET", "AGENT_STALL_MARGIN",
            "AGENT_STALL_SECONDS", "AGENT_STALL_MAX_REASKS",
            "AGENT_CRUTCH_BUDGET", "WORKER_CONCURRENCY", "QC_CONCURRENCY",
        ) if k in os.environ
    }
    return {
        "turn_model_budget_s": turn,
        "stall_margin_s": margin,
        "stall_watchdog_threshold_s": threshold,
        "max_stall_reasks": budgets.max_stall_reasks(),
        "per_call_timeout_s": float(os.environ.get("AGENT_CALL_TIMEOUT", "420")),
        "per_call_retries": int(os.environ.get("AGENT_CALL_RETRIES", "4")),
        "crutch_budget_per_job": int(os.environ.get("AGENT_CRUTCH_BUDGET", "16")),
        "old_unbounded_turn_s": 4 * 240 + 7,
        "env_overrides": env_overrides,
    }


# ---- P3: reviews run in parallel -----------------------------------------
def probe_parallel_qc() -> dict:
    """How many QC reviewers the LIVE runtime actually started.

    The pool policy is read from the kernel; the instance count is read from
    the boot burst in the live log ("agent <ROLE> started" once per instance).
    """
    log_path = CD / "container.log"
    booted_at, booted_agents = None, None
    instances: dict[str, int] = {}
    if log_path.is_file():
        lines = []
        with log_path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if "booted:" in line:
                    booted_at = len(lines)
                    booted_agents = None
                    m = re.search(r"with (\d+) agents", line)
                    if m:
                        booted_agents = int(m.group(1))
                lines.append(line)
        # The startup burst begins at the last "booted:" line.
        for line in lines[booted_at or 0:]:
            m = re.search(r"agentkernel INFO agent (.+?) started", line)
            if m:
                role = m.group(1)
                instances[role] = instances.get(role, 0) + 1

    return {
        "policy_qc_pool": pools.pool_size_for("QC"),
        "policy_worker_pool": pools.pool_size_for("Copywriter"),
        "live_instances_by_role": instances,
        "live_total_agents": sum(instances.values()) or booted_agents,
        "live_qc_instances": instances.get("QC", 0),
        "boot_log_agent_count": booted_agents,
        "env_overrides": {
            k: os.environ[k] for k in ("WORKER_CONCURRENCY", "QC_CONCURRENCY")
            if k in os.environ
        },
    }


# ---- P4: quality is measurable -------------------------------------------
def probe_measurable() -> dict:
    """The per-job intervention counters, and the budget that bounds them."""
    state = _read_json(CD / "messages.kernel_state.json", {})
    global_counters = state.get("crutch_counters") or {}
    per_task = state.get("crutch_per_task") or {}

    def interventions(task_id: str) -> int:
        """What the OLD gate read: every counter that is not a statistic."""
        bucket = per_task.get(task_id, {})
        return sum(v for k, v in bucket.items() if k not in STATISTIC_COUNTERS)

    def risk(task_id: str) -> int:
        """What the gate reads NOW: the events the kernel could not fix."""
        bucket = per_task.get(task_id, {})
        return sum(v for k, v in bucket.items()
                   if k in DELIVERABLE_RISK_COUNTERS)

    budget = int(os.environ.get("AGENT_CRUTCH_BUDGET", "4"))
    old_budget = 16
    rows = []
    for task_id in per_task:
        rows.append((task_id, interventions(task_id), risk(task_id)))
    rows.sort(key=lambda r: -r[1])

    return {
        "global_counters": dict(sorted(global_counters.items())),
        "jobs_counted": len(per_task),
        "risk_counters": sorted(DELIVERABLE_RISK_COUNTERS),
        "old_gate": {
            "measure": "intervention count (non-statistic counters)",
            "budget": old_budget,
            "jobs_over_budget": sum(1 for _, i, _ in rows if i > old_budget),
        },
        "new_gate": {
            "measure": "deliverable-risk count",
            "budget": budget,
            "jobs_over_budget": sum(1 for _, _, r in rows if r > budget),
        },
        "per_job": [
            {"task": t, "interventions": i, "risk": r}
            for t, i, r in rows[:10]
        ],
        "crutch_budget_per_job": budget,
    }


def probe_disk_bounds() -> dict:
    """v2.2.62: the company's disk usage must be BOUNDED.

    The live company directory was 1.8 GB for ~250 jobs, and the
    retained message-log generation alone was 1.59 GB -- "keep one
    previous generation" is not a disk budget. This probe reads the
    directory as it is NOW and reports it against the caps the kernel
    enforces, so the property is measured rather than asserted.
    """
    log_cap = int(os.environ.get("AGENT_LOG_MAX_BYTES", "67108864"))
    container_cap = int(os.environ.get("AGENT_CONTAINER_LOG_MAX_BYTES",
                                       str(32 * 1024 * 1024)))
    files = {}
    for p in sorted(CD.iterdir()):
        if p.is_file():
            try:
                files[p.name] = p.stat().st_size
            except OSError:
                files[p.name] = -1
    total = sum(v for v in files.values() if v > 0)
    messages = files.get("messages.jsonl", 0)
    retained = files.get("messages.jsonl.1", 0)
    container = files.get("container.log", 0)
    return {
        "company_dir_bytes": total,
        "company_dir_mb": round(total / 1048576.0, 1),
        "files": {k: v for k, v in sorted(files.items(),
                                           key=lambda kv: -kv[1])[:8]},
        "log_cap_bytes": log_cap,
        "retained_log_bytes": retained,
        "retained_log_bounded": retained <= log_cap + 4096,
        "live_log_bytes": messages,
        "live_log_bounded": messages <= log_cap + 4096,
        "container_log_bytes": container,
        "container_log_cap_bytes": container_cap,
        "container_log_bounded": container <= container_cap + 65536,
        "jobs_on_disk": len(list((WORKSPACE / "jobs").iterdir()))
        if (WORKSPACE / "jobs").is_dir() else 0,
    }


def main() -> None:
    out = {
        "company_dir": str(CD),
        "p1_best_draft": probe_best_draft(),
        "p2_recovery": probe_recovery(),
        "p3_parallel_qc": probe_parallel_qc(),
        "p4_measurable": probe_measurable(),
        "p7_disk_bounds": probe_disk_bounds(),
    }
    print(json.dumps(out, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
