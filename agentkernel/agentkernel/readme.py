"""The README every shipped job carries.

v2.2.167. The customer asked for it: a job that ships should say **what
was done**, and -- for code -- **how it works** and **how to use it**.

This module renders that README from the job's OWN RECORD: the brief it
was given, the pieces that were planned, the files that were produced,
the contract the kernel enforced, and the QC's verdict on each piece.
The kernel writes it at DELIVERY, so it is ALWAYS there -- it is not a
model's account of what it was asked to do, and it cannot be forgotten.

Three rules this module keeps:

* **Nothing is invented.** Every line comes from the record. A job with
  no pieces says so; a job with no contract says so. A README that
  claims work nobody did is worse than no README.
* **It is written at DELIVERY, not at hand-off.** The QC reviews the
  deliverable as it was handed over. Adding a file the customer did not
  ask for, at the moment a rule is judging the package, would give the
  rule something to trip over. So the README joins the package when the
  job ships -- after the rule has ruled.
* **It is regenerated, never appended.** A second delivery of the same
  job rewrites the file, so the README describes the package the
  customer is downloading NOW and not the one from the first attempt.
* **v2.2.311. IT NEVER OVERWRITES WHAT THE CUSTOMER ASKED FOR.** When the
  customer's own brief DECLARES a README, that file is the deliverable's
  own -- a project's README, with the project's setup in it -- and the
  kernel leaves it exactly as the worker wrote it.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

#: The name of the file the customer opens first.
README_NAME = "README.md"

#: How much of the brief to quote. The whole brief can be long, and a
#: README that quotes a whole brief is a second copy of it.
BRIEF_LINES = 40


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _state_name(piece: Any) -> str:
    state = getattr(piece, "state", "")
    return str(getattr(state, "value", state) or "")


def _file_rows(files: list[Any]) -> list[str]:
    """One line per file: name, size, lines."""
    rows: list[str] = []
    for entry in files:
        path = str(getattr(entry, "path", "") or "")
        if not path:
            continue
        size = int(getattr(entry, "size", 0) or 0)
        lines = int(getattr(entry, "lines", 0) or 0)
        kind = str(getattr(entry, "kind", "") or "")
        rows.append(f"| `{path}` | {size:,} bytes | "
                    f"{lines if lines else '-'} | {kind} |")
    return rows


def _piece_rows(pieces: list[Any]) -> list[str]:
    """One line per piece: role, what it built, and how the QC ruled."""
    rows: list[str] = []
    for piece in pieces:
        role = _text(getattr(piece, "assigned_to", "")) or "a role"
        title = _text(getattr(piece, "title", "")) or "(no title)"
        verdict = _text(getattr(piece, "last_verdict", ""))
        state = _state_name(piece)
        outcome = verdict or state or "unknown"
        path = _text(getattr(piece, "deliverable_path", ""))
        produced = f" `{path.rsplit('/', 1)[-1]}`" if path else ""
        rows.append(f"| {role} | {title} |{produced} | {outcome} |")
    return rows


def _how_to_use(contract: dict[str, Any], files: list[Any]) -> list[str]:
    """How the customer opens and uses what they downloaded.

    The contract names the ENTRY POINT, so the instructions are built
    from the entry point and the files that are really there -- not from
    a guess about what a file with this extension does.
    """
    out: list[str] = []
    entry = _text(contract.get("entry"))
    names = [str(getattr(f, "path", "") or "") for f in files]
    base = [n.rsplit("/", 1)[-1] for n in names]
    code = [n for n in base
            if n.endswith((".html", ".htm", ".js", ".jsx", ".ts", ".tsx",
                           ".py", ".css", ".json", ".md", ".csv", ".txt",
                           ".yaml", ".yml", ".sh"))]
    if entry:
        out.append(f"**Start here:** `{entry}`.")
        if entry.endswith((".html", ".htm")):
            out.append("")
            out.append("Open it in any modern browser -- there is nothing to "
                       "install and nothing to build:")
            out.append("")
            out.append("```")
            out.append(f"open {entry}          # macOS")
            out.append(f"xdg-open {entry}      # Linux")
            out.append(f"start {entry}         # Windows")
            out.append("```")
        elif entry.endswith((".py",)):
            out.append("")
            out.append("It runs with Python 3:")
            out.append("")
            out.append("```")
            out.append(f"python3 {entry}")
            out.append("```")
        elif entry.endswith((".js", ".jsx", ".ts", ".tsx")):
            out.append("")
            out.append("It runs on Node.js:")
            out.append("")
            out.append("```")
            out.append(f"node {entry}")
            out.append("```")
    else:
        out.append("This deliverable declares no entry point, so there is "
                   "no single file to open first. The files below are the "
                   "whole of it.")
    if code:
        out.append("")
        out.append("Every file in the package, and what it is:")
        out.append("")
        for n in sorted(code):
            out.append(f"- `{n}`")
    return out


def _how_it_works(pieces: list[Any], files: list[Any],
                  contract: dict[str, Any]) -> list[str]:
    """How the thing works: who built what, and what is inside."""
    out: list[str] = []
    if pieces:
        out.append("The work was split into pieces, and each piece was "
                   "reviewed before it was accepted:")
        out.append("")
        for piece in pieces:
            role = _text(getattr(piece, "assigned_to", "")) or "a role"
            title = _text(getattr(piece, "title", "")) or "(no title)"
            path = _text(getattr(piece, "deliverable_path", ""))
            verdict = _text(getattr(piece, "last_verdict", ""))
            notes = _text(getattr(piece, "last_notes", ""))
            out.append(f"- **{role}** -- {title}")
            if path:
                out.append(f"  - produced `{path.rsplit('/', 1)[-1]}`")
            if verdict:
                out.append(f"  - review: {verdict}")
            if notes:
                first = notes.strip().splitlines()[0][:400]
                out.append(f"  - note: {first}")
        out.append("")
    else:
        out.append("This job was delivered without a piece breakdown.")
        out.append("")
    required = contract.get("required_files") or []
    if required:
        out.append("The deliverable was held to this contract -- these "
                   "files had to be present, and the entry point had to "
                   "answer:")
        out.append("")
        for name in required:
            out.append(f"- `{name}`")
        contains = contract.get("contains")
        if contains:
            if isinstance(contains, str):
                contains = [contains]
            for c in contains:
                out.append(f"- and it had to contain: `{c}`")
        out.append("")
    if files:
        total = sum(int(getattr(f, "size", 0) or 0) for f in files)
        out.append(f"**{len(files)} file(s), {total:,} bytes** in total.")
    return out


def render_readme(*, title: str, brief: str, pieces: list[Any],
                  files: list[Any], contract: dict[str, Any],
                  quality_bar: float | None = None) -> str:
    """The README text for one shipped job."""
    out: list[str] = []
    out.append(f"# {title or 'This deliverable'}")
    out.append("")
    out.append("This file was written by the kernel when the job shipped. "
               "It describes what was asked, what was done, and how to use "
               "what you downloaded.")
    out.append("")

    out.append("## What was asked")
    out.append("")
    text = (brief or "").strip()
    if text:
        quoted = text.splitlines()[:BRIEF_LINES]
        for line in quoted:
            out.append(f"> {line}" if line.strip() else ">")
        if len(text.splitlines()) > BRIEF_LINES:
            out.append(">")
            out.append("> *(the brief continues -- this is the first "
                       f"{BRIEF_LINES} lines)*")
    else:
        out.append("The job carried no brief text.")
    out.append("")
    # v2.2.276: THE QUALITY BAR, with the promise it is. The customer
    # chose this number before the job started, so it belongs next to
    # the brief it was chosen for.
    bar = quality_bar
    if bar is not None:
        out.append(f"**The quality bar for this job was {float(bar):.2f} "
                   f"out of 1.00.** It was set when the job was opened, and "
                   f"the work was judged against it.")
        out.append("")

    out.append("## What was done")
    out.append("")
    rows = _piece_rows(pieces)
    if rows:
        out.append("| Role | Piece | Produced | Outcome |")
        out.append("| --- | --- | --- | --- |")
        out.extend(rows)
    else:
        out.append("No piece breakdown was recorded for this job.")
    out.append("")

    out.append("## What is in this package")
    out.append("")
    frows = _file_rows(files)
    if frows:
        out.append("| File | Size | Lines | Kind |")
        out.append("| --- | --- | --- | --- |")
        out.extend(frows)
    else:
        out.append("The package is empty.")
    out.append("")

    out.append("## How to use it")
    out.append("")
    usage = _how_to_use(contract, files)
    out.extend(usage)
    out.append("")

    out.append("## How it works")
    out.append("")
    out.extend(_how_it_works(pieces, files, contract))
    out.append("")
    out.append("---")
    out.append("")
    out.append("_Every statement above comes from the job's own record: the "
               "brief it was given, the pieces that were planned, the files "
               "that were produced and the review each piece received._")
    out.append("")
    return "\n".join(out)


def write_job_readme(ctx: Any, task_id: str) -> str:
    """Write the README for a job that is shipping. Returns its path.

    Never raises: a deliverable that cannot get a README still ships,
    because the FILES are the deliverable and a missing guide is not a
    reason to withhold the work.
    """
    try:
        from . import brief as brief_contract
        from . import package as _pkg

        task = ctx.tasks.get(task_id)
        if task is None:
            return ""
        folder = _job_folder(ctx, task_id)
        if not folder.is_dir():
            return ""
        try:
            pieces = list(ctx.tasks.all_subtasks(parent_id=task_id) or [])
        except Exception:  # noqa: BLE001
            pieces = []
        spec = getattr(task, "spec", None) or {}
        brief = brief_contract.brief_text(spec)
        contract = brief_contract.contract_for(spec)
        if not contract:
            for piece in pieces:
                contract = brief_contract.contract_for(
                    getattr(piece, "spec", None) or {})
                if contract:
                    break
        # v2.2.311. THE CUSTOMER'S README IS THE CUSTOMER'S.
        #
        # The kernel writes a README at delivery so the archive carries a
        # guide to what is in it. When the customer's own brief DECLARES a
        # README, that file is the deliverable's own -- a project's README,
        # with the project's setup in it -- and the kernel must not replace
        # it with a package inventory.
        #
        # Live proof -- the customer's LumiGreet job (44c4247c),
        # 2026-11-21: the brief declares 28 files and "README.md" is one
        # of them. The worker wrote a 36,825-byte LumiGreet README ("A
        # private, invite-only social web app for small trusted circles")
        # and the delivery step was one command away from overwriting it
        # with "DELIVERABLE MANIFEST ... What is in this package".
        _contract = contract if isinstance(contract, dict) else {}
        _declared = {str(n).strip()
                     for n in (_contract.get("required_files") or [])}
        if README_NAME in _declared:
            _mine = folder / README_NAME
            if _mine.exists():
                return str(_mine)
        files = _pkg.collect_files(folder)
        bar = None
        try:
            raw_bar = spec.get("quality_bar")
            if raw_bar is not None:
                bar = float(raw_bar)
        except (TypeError, ValueError):
            bar = None
        text = render_readme(
            title=_text(getattr(task, "title", "")),
            brief=brief,
            pieces=pieces,
            files=files,
            contract=contract if isinstance(contract, dict) else {},
            quality_bar=bar,
        )
        path = folder / README_NAME
        path.write_text(text, encoding="utf-8")
        return str(path)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger("agentkernel").exception(
            "could not write the README for %s", str(task_id)[:8])
        return ""


def _job_folder(ctx: Any, task_id: str) -> Path:
    """The folder that holds a job's deliverable.

    The company root comes from ``paths.resolve_company_root`` -- the ONE
    answer every reader, writer and job folder goes through, so the
    README is written next to the files it describes.
    """
    from . import paths as job_paths
    root = job_paths.resolve_company_root(str(ctx.company_id or ""))
    return Path(root) / "workspace" / "jobs" / str(task_id)
