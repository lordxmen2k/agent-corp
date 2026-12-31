"""The ONE list of files that ship to the container.

The deploy script and the drift check MUST agree on this list. When they
had two separate lists, a kernel module could be changed on the host,
pass every test, and never reach the container -- the live runtime kept
running the old code while the repo said otherwise. That is exactly the
class of bug this project keeps hitting, so there is now one list and
both scripts import it.

``scripts/check_drift.py --source-only`` uses this manifest to prove that
every kernel module is actually shipped, so a NEW module cannot be
forgotten the way ``budgets.py`` was.
"""
from __future__ import annotations

KERNEL = "/usr/local/lib/python3.12/site-packages/agentkernel"

# (repo-relative source, path inside the container)
PAIRS: list[tuple[str, str]] = [
    ("agentkernel/agentkernel/agent.py", f"{KERNEL}/agent.py"),
    ("agentkernel/agentkernel/bus.py", f"{KERNEL}/bus.py"),
    ("agentkernel/agentkernel/budgets.py", f"{KERNEL}/budgets.py"),
    ("agentkernel/agentkernel/brief.py", f"{KERNEL}/brief.py"),
    # v2.2.147: the ASK COUNTER -- one reader, one writer, one place.
    # The "which file is owed" ask is bounded by this cap, and a module
    # that is not in this list does not reach the container: the live
    # runtime would keep the old, unbounded copy.
    ("agentkernel/agentkernel/set_nudges.py", f"{KERNEL}/set_nudges.py"),
    # v2.2.55: the deliverable PACKAGE -- the manifest, the archive
    # builder, the verifier and the "does it actually run" probe. A
    # module that is not in this list does not reach the container, and
    # the live runtime would quietly keep doing single-file deliverables.
    ("agentkernel/agentkernel/package.py", f"{KERNEL}/package.py"),
    # v2.2.68: the deliverable CONSISTENCY checker -- does the page's
    # markup match the stylesheet's class names, does the script query
    # elements that exist, does the page load only files that are in the
    # deliverable. A module that is not in this list does not reach the
    # container, and the live runtime would keep shipping pages whose
    # files disagree with each other.
    ("agentkernel/agentkernel/static_check.py", f"{KERNEL}/static_check.py"),
    # v2.2.275: the PRODUCTION findings. ``static_check.py`` imports it
    # (``from .production import production_findings``), so a kernel
    # image without it dies on the import the moment the static check
    # asks a question the production module answers.
    ("agentkernel/agentkernel/production.py", f"{KERNEL}/production.py"),
    # v2.2.57: the plan RECONCILER -- the piece the COO replaced must
    # stop being the job. A module that is not in this list does not
    # reach the container, and the live runtime would quietly keep the
    # orphans of a replaced plan blocking the job forever.
    ("agentkernel/agentkernel/plan_reconcile.py", f"{KERNEL}/plan_reconcile.py"),
    # v2.2.78: the CHANGE REQUESTS -- the record of what the customer
    # asked for about a finished job, the version snapshot that keeps
    # the old deliverable downloadable, and the reopen that produces the
    # next version. A module that is not in this list does not reach the
    # container, and the live runtime would keep refusing to change a
    # shipped job.
    ("agentkernel/agentkernel/changes.py", f"{KERNEL}/changes.py"),
    # v2.2.384: THE ENDPOINT THE CUSTOMER NAMED IS CALLED. The reader of
    # the endpoints the customer named, and the reader that CALLS the
    # delivered app. A module that is not in this list does not reach the
    # container, and the live runtime would keep shipping packages whose
    # endpoint answers 422.
    ("agentkernel/agentkernel/endpoint.py", f"{KERNEL}/endpoint.py"),
    # v2.2.90: the ONE place that knows where a job's files live. The
    # kernel and the worker used to disagree about the folder -- the
    # worker's CWD is the company root, so a relative "jobs/<task>/x"
    # meant a different folder to the worker than to the kernel, and an
    # absolute path escaped the workspace entirely. A module that is not
    # in this list does not reach the container, and the live runtime
    # would keep writing files the kernel never reads.
    ("agentkernel/agentkernel/paths.py", f"{KERNEL}/paths.py"),
    # v2.2.92: IMAGE deliverables. A poster is not text, and the text
    # checks cannot see it -- a zero-byte .png passes every text rule.
    # This module reads the real bytes and says what the picture is, so
    # the kernel can check an image and SHOW it to the reviewer.
    ("agentkernel/agentkernel/imagecheck.py", f"{KERNEL}/imagecheck.py"),
    # v2.2.314: A MANIFEST THAT POINTS AT FILES THE PACKAGE DOES NOT
    # CONTAIN. The one reader of what a web manifest means -- the QC path
    # and the package path both go through it, so they cannot disagree.
    ("agentkernel/agentkernel/manifestcheck.py", f"{KERNEL}/manifestcheck.py"),
    # v2.2.316: WHAT A WORKER IS TOLD TO FIX, AND WHETHER IT IS ANYTHING.
    # The one reader of "do these notes name a defect the worker can
    # repair?" -- the brief, the plan payload and the qc_fail event all go
    # through it, so a hollow verdict cannot come back wrapped and be
    # mistaken for feedback.
    ("agentkernel/agentkernel/verdicts.py", f"{KERNEL}/verdicts.py"),
    # v2.2.318: THE LOCKFILE IS THE RESOLVER'S OUTPUT. A module the kernel
    # imports at run time and the image does not carry is a feature that
    # exists only on the developer's machine (the v2.2.133 lesson), so the
    # resolver ships with the kernel.
    ("agentkernel/agentkernel/npmlock.py", f"{KERNEL}/npmlock.py"),
    # v2.2.320: A FILE THE DELIVERABLE POINTS AT. The one reader of what a
    # tool's config flag means -- the write gate, the plan and the batch
    # check all go through it, so they cannot disagree about what the job
    # owes. A module the kernel imports at run time and the image does not
    # carry is a feature that exists only on the developer's machine.
    ("agentkernel/agentkernel/configcheck.py", f"{KERNEL}/configcheck.py"),
    # v2.2.322: A FILE THAT STOPS IN THE MIDDLE OF A LINE IS NOT A
    # DELIVERABLE. The one reader of "is this text a whole file?" -- the QC
    # path, the owed-file reader and the write gate all go through it, so
    # they cannot disagree about which files are broken. A module the
    # kernel imports at run time and the image does not carry is a feature
    # that exists only on the developer's machine.
    ("agentkernel/agentkernel/complete.py", f"{KERNEL}/complete.py"),
    # v2.2.373: A FILE THAT CANNOT BE IMPORTED IS NOT A DELIVERABLE. The
    # one reader of "can this file be imported?" -- the QC's deterministic
    # check, the delivery gate and the owed-file reader all go through it,
    # so they cannot disagree about which files cannot run. A module the
    # kernel imports at run time and the image does not carry is a check
    # that exists only on the developer's machine.
    ("agentkernel/agentkernel/importable.py", f"{KERNEL}/importable.py"),
    ("agentkernel/agentkernel/drafts.py", f"{KERNEL}/drafts.py"),
    ("agentkernel/agentkernel/pools.py", f"{KERNEL}/pools.py"),
    ("agentkernel/agentkernel/model_client.py", f"{KERNEL}/model_client.py"),
    # v2.2.355: THE PROVIDER CONTRACT. The one reader of which provider
    # serves a model id, and the rule that decides which links a chain
    # may carry. The model client imports it at run time and the company
    # runtime asks it which models it may talk to, so a module the
    # image does not carry is a company that talks to a provider the
    # operator switched off.
    ("agentkernel/agentkernel/provider_chain.py", f"{KERNEL}/provider_chain.py"),
    # v2.2.341: A PROVIDER'S WINDOW. The module that reads
    # ``<PROVIDER>_CONTEXT_TOKENS`` and says how much of the window the
    # prompt may take. The agent imports it at run time, so a module the
    # image does not carry is a prompt that never fits -- and a local
    # model server that refuses every long turn.
    ("agentkernel/agentkernel/context_budget.py", f"{KERNEL}/context_budget.py"),
    ("agentkernel/agentkernel/prompts.py", f"{KERNEL}/prompts.py"),
    # v2.2.357: THE COMPANY'S STANDING POLICY. The one reader of whether
    # a company must never decline a job, and the prompt text that policy
    # puts in front of the agents. The kernel imports it at run time, so
    # a module the image does not carry is a company that can still
    # refuse a job.
    ("agentkernel/agentkernel/company_policy.py", f"{KERNEL}/company_policy.py"),
    ("agentkernel/agentkernel/roster.py", f"{KERNEL}/roster.py"),
    ("agentkernel/agentkernel/tools.py", f"{KERNEL}/tools.py"),
    ("agentkernel/agentkernel/task_flow.py", f"{KERNEL}/task_flow.py"),
    ("agentkernel/agentkernel/stall.py", f"{KERNEL}/stall.py"),
    ("agentkernel/agentkernel/task_store.py", f"{KERNEL}/task_store.py"),
    ("agentkernel/agentkernel/task.py", f"{KERNEL}/task.py"),
    ("agentkernel/agentkernel/message.py", f"{KERNEL}/message.py"),
    ("agentkernel/agentkernel/meter.py", f"{KERNEL}/meter.py"),
    ("agentkernel/agentkernel/state.py", f"{KERNEL}/state.py"),
    ("agentkernel/agentkernel/secrets_loader.py", f"{KERNEL}/secrets_loader.py"),
    ("agentkernel/agentkernel/triage.py", f"{KERNEL}/triage.py"),
    # v2.2.133: the TYPED human interrupts. A module the kernel imports
    # at run time and the image does not carry is an interrupt that
    # cannot be raised in production -- the feature would pass every
    # test on the host and never exist for a customer.
    ("agentkernel/agentkernel/interrupts.py", f"{KERNEL}/interrupts.py"),
    # v2.2.133: the REWINDABLE checkpoints and the per-call TRACING.
    # Same rule as the interrupts: a module the kernel imports at run
    # time and the image does not carry is a feature that exists only
    # on the developer's machine.
    ("agentkernel/agentkernel/rewind.py", f"{KERNEL}/rewind.py"),
    ("agentkernel/agentkernel/tracing.py", f"{KERNEL}/tracing.py"),
    # v2.2.167: the README every shipped job carries. Same rule as the
    # interrupts and the tracing: a module the kernel imports at run
    # time and the image does not carry is a README that exists only on
    # the developer's machine -- so every job that ships from the image
    # would ship without one.
    ("agentkernel/agentkernel/readme.py", f"{KERNEL}/readme.py"),
    ("agentkernel/agentkernel/__init__.py", f"{KERNEL}/__init__.py"),
    # The role cards are DATA the kernel reads at import time. A card
    # that is edited on the host but not shipped means the live runtime
    # judges the deliverable against the old criteria.
    #
    # The card LOADER (``role_cards/__init__.py``) is code, not data, and
    # it was missing from this list: a change to how a card renders (the
    # COO's roster block) passed every test on the host and never
    # reached the container. The drift check only scanned the top level
    # of the package, so it did not notice either.
    ("agentkernel/agentkernel/role_cards/__init__.py", f"{KERNEL}/role_cards/__init__.py"),
    ("agentkernel/agentkernel/role_cards/copywriter.yaml", f"{KERNEL}/role_cards/copywriter.yaml"),
    ("agentkernel/agentkernel/role_cards/designer.yaml", f"{KERNEL}/role_cards/designer.yaml"),
    ("agentkernel/agentkernel/role_cards/integrator.yaml", f"{KERNEL}/role_cards/integrator.yaml"),
    ("agentkernel/agentkernel/role_cards/programmer.yaml", f"{KERNEL}/role_cards/programmer.yaml"),
    ("agentkernel/agentkernel/role_cards/report_writer.yaml", f"{KERNEL}/role_cards/report_writer.yaml"),
    ("agentkernel/agentkernel/role_cards/reconciler.yaml", f"{KERNEL}/role_cards/reconciler.yaml"),
    ("agentkernel/agentkernel/role_cards/categorizer.yaml", f"{KERNEL}/role_cards/categorizer.yaml"),
    ("control-plane/app/main.py", "/app/app/main.py"),
    ("control-plane/app/v2_api.py", "/app/app/v2_api.py"),
    ("control-plane/app/thread_dispatch.py", "/app/app/thread_dispatch.py"),
    ("control-plane/app/thread_activity.py", "/app/app/thread_activity.py"),
    # v2.2.62: the ONE reader for the message log. It was three copies
    # and they drifted; if it is not shipped, the control plane dies on
    # boot with an ImportError.
    ("control-plane/app/log_tail.py", "/app/app/log_tail.py"),
    # v2.2.65: the API key check. It is imported by main.py's
    # middleware, so a control plane without it dies on boot.
    ("control-plane/app/auth.py", "/app/app/auth.py"),
    ("control-plane/app/bot_models.py", "/app/app/bot_models.py"),
    ("control-plane/app/avatars.py", "/app/app/avatars.py"),
    ("control-plane/app/docker_ops.py", "/app/app/docker_ops.py"),
    # v2.2.282: the adoption. It is imported by main.py (the recreate and
    # the boot) and by v2_api.py (the resume), so a control plane without
    # it dies on boot -- and the jobs stranded by an earlier recreate
    # would stay stranded for ever.
    ("control-plane/app/adoption.py", "/app/app/adoption.py"),
    # v2.2.275: the modules the CONTROL PLANE imports at run time and the
    # image does not carry.
    #
    # The same rule as the kernel's modules, and the same bug: a module
    # that is not in this list does not reach the container, so the live
    # runtime imports the OLD tree -- or nothing at all.
    #
    # ``backup.py`` is imported by main.py's backup loop AND by the
    # backup route in v2_api.py: without it the loop fails every tick.
    # ``auto_brief.py`` is imported by the new-job route, and it imports
    # ``pdf_text.py`` itself -- so a job opened from a PDF brief dies on
    # an ImportError with the brief in the customer's hands.
    # ``reviews.py`` is the review record the dashboard reads.
    #
    # The drift check only scans the KERNEL package for missing modules,
    # which is why these four slipped through it: the check could not
    # see them. They are here now, and the check is widened below.
    ("control-plane/app/backup.py", "/app/app/backup.py"),
    ("control-plane/app/auto_brief.py", "/app/app/auto_brief.py"),
    ("control-plane/app/pdf_text.py", "/app/app/pdf_text.py"),
    ("control-plane/app/reviews.py", "/app/app/reviews.py"),
    # v2.2.396: the office CONVERSATION and the operator's VOICE. It is
    # imported by the two routes in v2_api.py, so a control plane without
    # it answers 500 to "type a message" and to a voice message.
    ("control-plane/app/office_chat.py", "/app/app/office_chat.py"),
    # The EVAL RUBRIC and the eval set. The control plane scores a
    # live job with the SAME module the eval uses -- not a copy of
    # it -- so both have to reach the container. Without them the
    # score endpoint cannot judge a job and says so, instead of
    # guessing a number.
    ("evals/rubric.py", "/app/evals/rubric.py"),
    ("evals/briefs.json", "/app/evals/briefs.json"),
    ("company-image/app/main.py", "/company-image/app/main.py"),
]

# The kernel package directory, relative to the repo root. Every .py file
# directly inside it must appear in PAIRS, or it will not reach the
# container and the live runtime will run stale code.
KERNEL_PACKAGE_DIR = "agentkernel/agentkernel"

# Files that legitimately live in the package but are not shipped as
# modules: ``_catalog_compat`` is a private shim, ``agent.py.bak`` is a
# leftover backup, and ``__pycache__`` is noise.
KERNEL_PACKAGE_EXCLUDE = {"__init__.py", "agent.py.bak", "_catalog_compat.py"}
