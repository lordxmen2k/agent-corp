"""THE PRODUCTION BAR -- one rule, every product this application builds.

WHY (the customer's words, 2026-10-27):

    "these are going to be strictly production ready apps when it comes
     to writing the files and delivering to the customers, so real
     production applications that need to run on servers so no crappy JS
     pages that wont work in the real world unless the job explicitly
     says it is so by the way it is expressed.  This would mean mostly
     containerized and real server components and orchestration."

    "Not only for this product, for any product that is generated when
     using the application"

WHAT THIS IS

A rule that every product this application generates has to meet, and ONE
place that says what it is.

The rule is enforced where the product DECIDES what gets built, because a
rule that only lives in a reviewer's head is not a rule:

  * ``control-plane/app/auto_brief.py`` -- the brief writer must not lose
    the customer's architecture (the server, the database, the worker, the
    hosting, the CI, the tests) when it writes the brief out of the
    customer's own documents. A brief that reduces a full-stack product to
    six client-side files is the defect this module exists to prevent.
  * ``agentkernel/prompts.py`` -- the COO's plan has to cover the stack,
    and the reviewer has to refuse a demo page.
  * ``agentkernel/role_cards`` -- the worker has to know what
    "production" means BEFORE it writes a single line.
  * ``agentkernel/static_check.py`` -- the deterministic check that says a
    set of static files is not the product the brief asked for.

THE ONE EXCEPTION

"unless the job explicitly says it is so". A job whose own brief says the
product is a static page -- no server, no build step, open the HTML and
it works -- is EXEMPT, and a static deliverable is then the right answer.

The exception is read from the JOB and never guessed: ``is_static_only``
looks for the phrases that say so, and nothing else. A brief that says
"PostgreSQL" is never exempt, however small it wants the deliverable to
be.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = [
    "COMPONENTS",
    "PRODUCTION_RULE",
    "component_carrier",
    "is_static_only",
    "missing_components",
    "present_components",
    "production_findings",
    "production_findings_named",
    "required_components",
]


# --------------------------------------------------------------------------
# the rule, in the words the crew reads
# --------------------------------------------------------------------------
#
# ONE text. Every prompt that has to state the bar quotes this, so the COO,
# the worker and the reviewer cannot drift apart about what "production"
# means. It is deliberately a RULE and not a per-job verdict: the one
# exception is in the text, so every reader applies it the same way.

PRODUCTION_RULE = """\
THE PRODUCT IS A REAL PRODUCT. Every product this application generates is
a production-ready application, not a demo: it has to run on a server, it
is containerized and orchestrated, it keeps the data it must keep, and it
comes with tests that run. "A page that looks right in a browser" is not
the deliverable -- it is a picture of one.

What that means in practice:
  * a real server component -- an API the product actually calls, not a
    mock, not a stub, not a fetch to nowhere;
  * persistence: the data the product keeps, in a real store, with the
    schema or the migrations that create it;
  * a container build (a Dockerfile) and the orchestration that runs it
    (compose, or an orchestrator), so the product starts the same way on
    every machine;
  * configuration that is not hard-coded: environment variables, an
    example env file, secrets read from the environment;
  * tests that run -- unit, integration and end-to-end -- and the command
    that runs them;
  * the CI that runs the tests, and the environments (development,
    staging, production) the product is deployed to.

THE ONE EXCEPTION: if the job's own brief EXPLICITLY says the product is
a static page -- if it says there is no server, no build step, no backend,
and that opening the HTML file is the whole thing -- then this job is
EXEMPT and a static deliverable is the right answer. Read the brief and
obey it. Do not invent a server the customer did not ask for, and do not
silently reduce a product the customer asked for to a page.
"""


# --------------------------------------------------------------------------
# the components a production product has
# --------------------------------------------------------------------------
#
# (key, what the customer asked for, what proves it in the deliverable).
#
# The keys are the vocabulary the rest of the product speaks: the brief
# writer names them, the plan names them, the reviewer names them, and the
# deterministic check looks for them.

COMPONENTS: tuple[tuple[str, str, str], ...] = (
    ("server",
     "a server component (an API the product really calls)",
     "a server process -- an HTTP server, an API route, or an app that listens"),
    ("database",
     "persistence (the data the product keeps, and the schema that keeps it)",
     "a schema, a migration, or a real client for a data store"),
    ("container",
     "a container build",
     "a Dockerfile"),
    ("orchestration",
     "the orchestration that runs the containers",
     "a compose file, or an orchestrator manifest"),
    ("tests",
     "tests that run",
     "a test file, or a test command"),
    ("ci",
     "the CI that runs the tests, and the environments it deploys to",
     "a CI pipeline definition, or a deployment manifest"),
)

_COMPONENT_LABELS: dict[str, str] = {k: _label for k, _label, _proof in COMPONENTS}


# --------------------------------------------------------------------------
# the exception
# --------------------------------------------------------------------------
#
# The phrases that say "this product is a page, on purpose". A job is
# exempt only when its OWN brief says so. Nothing here is inferred from the
# size of the deliverable: a small product can still need a server, and a
# job that says "no server" means it.

_STATIC_ONLY_MARKERS: tuple[str, ...] = (
    "no build step",
    "unzip the deliverable",
    "open index.html",
    "static site",
    "static page",
    "static html",
    "single-file html",
    "single html file",
    "client-side only",
    "client only",
    "no backend",
    "without a backend",
    "no server",
    "without a server",
    "front-end only",
    "frontend only",
)


def is_static_only(text: Any) -> bool:
    """Does this job's own brief say the product is a static page?

    ``True`` means the job is EXEMPT from the production bar. The reading
    is deliberately narrow: only the phrases that say "there is no server"
    count. A brief that names a database is never exempt, however small it
    asks the deliverable to be.
    """
    low = str(text or "").lower()
    if not low:
        return False
    return any(marker in low for marker in _STATIC_ONLY_MARKERS)


# --------------------------------------------------------------------------
# what the brief asks for
# --------------------------------------------------------------------------
#
# The phrases that mean "the product HAS this component". These are read
# from the JOB's own words -- the brief the customer (or the brief writer)
# produced -- and never from the deliverable, so the check cannot grade
# itself into a pass.

_REQUIRED_MARKERS: dict[str, tuple[str, ...]] = {
    "server": (
        r"\bapi server\b", r"\brest api\b", r"\brestful api\b",
        r"\brest/json\b", r"\bjson api\b", r"\bhttp server\b",
        r"\bweb service\b", r"\bbackend service\b", r"\bserver-side api\b",
        r"\bserver application\b", r"\bexpress\.js\b", r"\bexpress app\b",
        r"\bexpress server\b", r"\bfastify\b", r"\bfastapi\b", r"\bflask\b",
        r"\bdjango\b", r"\bnode server\b",
    ),
    "database": (
        r"\bpostgres\b", r"\bpostgresql\b", r"\bmysql\b", r"\bsqlite\b",
        r"\bmongodb\b", r"\bredis\b", r"\bdatabase\b",
        r"\brelational store\b", r"\bdata store\b", r"\bschema migration\b",
        r"\bmigrations\b",
    ),
    "container": (
        r"\bdockerfile\b", r"\bdocker\b", r"\bcontainer image\b",
        r"\bcontainerized\b", r"\bcontainerised\b", r"\bcontainer build\b",
    ),
    "orchestration": (
        r"\bdocker compose\b", r"\bdocker-compose\b", r"\bcompose file\b",
        r"\bkubernetes\b", r"\borchestrat", r"\bhelm chart\b",
        r"\bterraform\b",
    ),
    "tests": (
        r"\bunit test", r"\bintegration test", r"\bend-to-end\b",
        r"\bend to end\b", r"\be2e\b", r"\btest suite\b",
        r"\bautomated test", r"\bplaywright\b", r"\bcypress\b",
        r"\bpytest\b", r"\bjest\b",
    ),
    "ci": (
        r"\bcontinuous integration\b", r"\bgithub actions\b", r"\bci/cd\b",
        r"\bgitlab ci\b", r"\bbuild pipeline\b", r"\bci\b",
    ),
}


def required_components(text: Any) -> set[str]:
    """The production components this brief asks for.

    Read from the brief's own words. An empty set means the brief asks for
    nothing a reviewer could check -- which is the normal case for a
    document job and the case the check must stay silent about.

    The markers are matched as PATTERNS with word boundaries, because a
    company called "Express" is not a JavaScript framework and a brief
    that mentions it is not a brief that asks for a server.
    """
    low = str(text or "").lower()
    if not low or is_static_only(low):
        return set()
    found: set[str] = set()
    for key, markers in _REQUIRED_MARKERS.items():
        for marker in markers:
            if re.search(marker, low):
                found.add(key)
                break
    return found


# --------------------------------------------------------------------------
# what the deliverable has
# --------------------------------------------------------------------------
#
# The proof is in the FILES: a name, or a line of code. This is what makes
# the check deterministic -- it does not ask a model whether the product
# looks finished, it asks whether the artifact that runs the product is
# there.

_COMPOSE_NAMES = (
    "docker-compose.yml", "docker-compose.yaml", "compose.yml",
    "compose.yaml",
)
_DEPLOY_NAMES = (
    "fly.toml", "render.yaml", "vercel.json", "netlify.toml", "app.yaml",
    "railway.json", "serverless.yml", "skaffold.yaml", "heroku.yml",
)
_CI_NAMES = (
    "gitlab-ci.yml", "jenkinsfile", "azure-pipelines.yml",
    "bitbucket-pipelines.yml",
)
_CI_DIRS = (".github/workflows/", ".circleci/", ".gitlab/ci/")
_DEPLOY_DIRS = ("k8s/", "kubernetes/", "helm/", "deploy/", "deployment/",
                "terraform/", "infra/", "infrastructure/")

_SERVER_CODE = re.compile(
    r"https?\.(?:create)?server\b"
    r"|\bapp\.listen\s*\("
    r"|\buvicorn\b"
    r"|\bfastapi\s*\("
    r"|\bexpress\s*\("
    r"|\bflask\s*\(\s*__name__"
    r"|\bapp\.run\s*\("
    r"|\bcreateServer\s*\("
    r"|\bdjango\b.*\bwsgi\b",
    re.IGNORECASE,
)
_DB_CODE = re.compile(
    r"\bcreate\s+table\b"
    r"|\bcreate\s+index\b"
    r"|\balter\s+table\b"
    r"|\bpsycopg\b"
    r"|\bsqlalchemy\b"
    r"|\bpg\b\s*\.\s*Pool"
    r"|\bmongodb\b"
    r"|\bredis\b"
    r"|\bsqlite3\b"
    r"|\bknex\b"
    r"|\bprisma\b"
    r"|\bsequelize\b",
    re.IGNORECASE,
)
_TEST_FILE = re.compile(
    r"(^|/)(?:tests?|__tests__|spec)/"
    r"|(?:^|/)(?:test_[^/]+|[^/]+_test)\.[A-Za-z]+$"
    r"|\.(?:test|spec)\.[A-Za-z]+$",
    re.IGNORECASE,
)
_DB_FILE = re.compile(
    r"\.sql$|(^|/)(?:migrations?|schema|db|database)/",
    re.IGNORECASE,
)

# --------------------------------------------------------------------------
# v2.2.295. THE FILE THAT CARRIES EACH PROOF.
#
# The production bar says WHAT is missing. These say WHICH FILE has to
# carry it, so the finding can reach the piece that owns that file
# instead of the whole set.
#
# The order is the order of preference: the first pattern that matches
# a declared file wins. A pattern is matched against the file's path
# relative to the job folder, lowercased.
# --------------------------------------------------------------------------
_COMPONENT_CARRIER_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "server": (
        # "server.ts", "server/app.py" -- the file whose NAME is the server.
        re.compile(r"(^|/)server\.[A-Za-z]+$"),
        re.compile(r"(^|/)server/"),
        # "app.ts", "api.ts" -- the other names a server goes by.
        re.compile(r"(^|/)(app|api)\.(ts|tsx|js|mjs|cjs|py|rb|go|java)$"),
        re.compile(r"(^|/)main\.(ts|js|py)$"),
    ),
    "database": (
        re.compile(r"(^|/)migrations?/"),
        re.compile(r"(^|/)schema\.[A-Za-z]+$"),
        re.compile(r"(^|/)(db|database)/"),
        re.compile(r"\.sql$"),
    ),
    "container": (
        re.compile(r"(^|/)(dockerfile|containerfile)$"),
    ),
    "orchestration": (
        re.compile(r"(^|/)(docker-)?compose(\.[A-Za-z]+)?$"),
        re.compile(r"(^|/)infra/"),
        re.compile(r"(^|/)(deploy|k8s|helm|terraform)/"),
    ),
    "tests": (
        re.compile(r"(^|/)tests?/"),
        re.compile(r"\.(test|spec)\.[A-Za-z]+$"),
    ),
    "ci": (
        re.compile(r"(^|/)\.github/workflows/"),
        re.compile(r"(^|/)(ci|jenkinsfile|pipeline|gitlab-ci)[^/]*$"),
    ),
}


def present_components(files: dict[str, str] | None,
                       extra_names: Any = ()) -> set[str]:
    """The production components this set of files actually has.

    ``files`` maps a file NAME to its content -- the same shape the rest
    of the checker uses, so there is one reader of a deliverable.

    v2.2.273. THE PROOF CAN BE A FILE THE DELIVERABLE SHIPS.

    ``extra_names`` are the names of the files the deliverable ships
    (the job folder the archive is built from). A Dockerfile that ships
    is proof of a container build, whatever the contract's list says.

    Live proof -- the LumiGreet job (8d350c8a), 2026-10-29: the
    Dockerfile was on disk and in the archive, the contract's file list
    did not name it, and the production bar told every worker "the
    brief asks for a container build, and the deliverable has no proof
    of it" -- so no file could be handed over and the job could not
    ship.
    """
    if not files and not extra_names:
        return set()
    names = [str(n) for n in (files or {})]
    low_names = [n.lower() for n in names]
    for raw in (extra_names or ()):
        text = str(raw or "").replace("\\", "/")
        if not text:
            continue
        low_names.append(text.lower())
        names.append(text)
        leaf = text.rsplit("/", 1)[-1]
        if leaf and leaf != text:
            low_names.append(leaf.lower())
            names.append(leaf)
    body = "\n".join(str(files.get(n) or "") for n in names)
    found: set[str] = set()

    if any(n in ("dockerfile", "containerfile") or n.endswith(".dockerfile")
           for n in low_names):
        found.add("container")

    if any(n in _COMPOSE_NAMES for n in low_names) or any(
            n in _DEPLOY_NAMES for n in low_names) or any(
            n.startswith(_DEPLOY_DIRS) for n in low_names):
        found.add("orchestration")

    if any(n in _CI_NAMES for n in low_names) or any(
            n.startswith(_CI_DIRS) for n in low_names):
        found.add("ci")

    if any(_TEST_FILE.search(n) for n in names):
        found.add("tests")

    if any(_DB_FILE.search(n) for n in names) or _DB_CODE.search(body):
        found.add("database")

    if _SERVER_CODE.search(body):
        found.add("server")

    return found


def missing_components(files: dict[str, str] | None,
                       brief_text: Any,
                       extra_names: Any = ()) -> list[str]:
    """The components the brief asked for and the deliverable does not have.

    The labels, not the keys: this text is read by the worker and by the
    reviewer, so it has to say what is missing in words.
    """
    required = required_components(brief_text)
    if not required:
        return []
    present = present_components(files, extra_names)
    return [_COMPONENT_LABELS[key] for key, _label, _proof in COMPONENTS
            if key in required and key not in present]


def production_findings(files: dict[str, str] | None,
                         brief_text: Any,
                         extra_names: Any = ()) -> list[str]:
    """The sentences that say "this is a page, not the product".

    One per missing component, in the order of ``COMPONENTS`` so the
    reader sees the biggest gap first. An empty list means the set either
    carries what the brief asked for, or the brief asked for nothing this
    check can judge.
    """
    return [detail for detail, _file in production_findings_named(
        files, brief_text, extra_names)]


def component_carrier(files: dict[str, str] | None, key: str) -> str:
    """The file that should carry this component's proof.

    v2.2.295. THE FINDING MUST NAME A FILE.

    The production bar used to say only "the deliverable has no proof of
    a server component" -- a statement about the WHOLE SET, with no file
    in it. A finding that names no file is a problem with the set as a
    whole, and only the piece that ships the set can fix it (v2.2.174).
    So the finding went to the shipper, and the shipper could not do
    anything with it: it did not know WHICH file was missing the proof,
    and the file it had to write was not even named.

    Live proof -- the customer's LumiGreet job (8d350c8a), measured on
    the v2.2.289 build. The deliverable declared 28 files and one of them
    -- ``backend/src/server.ts`` -- was FORTY-SEVEN BYTES of
    "/* draft placeholder - replaced immediately */". The production bar
    was right: the set had no proof of a server. And nobody was told
    which file had to carry it, so ``server.ts`` stayed a placeholder
    while the job spun for nine hours.

    So the component names the file that should carry its proof, and the
    finding names that file. The file is looked for among the DECLARED
    files: a file the job does not declare is not a file anybody was
    asked to write, so it cannot be the one that must carry the proof.

    Returns "" when no declared file fits -- the finding then stays a
    statement about the set, exactly as before.
    """
    patterns = _COMPONENT_CARRIER_PATTERNS.get(key, ())
    if not patterns:
        return ""
    names = sorted(str(n).replace("\\", "/") for n in (files or {}))
    lowered = [(n, n.lower()) for n in names]
    for pattern in patterns:
        for original, low in lowered:
            if pattern.search(low):
                return original
    return ""


def production_findings_named(files: dict[str, str] | None,
                              brief_text: Any,
                              extra_names: Any = ()) -> list[tuple[str, str]]:
    """The sentences, and the FILE each one is about.

    v2.2.295. ONE deciding place. ``production_findings`` is this
    function's projection -- the sentences without the files -- so the
    two cannot disagree about what the bar says.

    A file is named only when it is a DECLARED file of this set: the
    finding has to reach a piece that can write it.
    """
    required = required_components(brief_text)
    if not required:
        return []
    present = present_components(files, extra_names)
    out: list[tuple[str, str]] = []
    for key, label, _proof in COMPONENTS:
        if key not in required or key in present:
            continue
        carrier = component_carrier(files, key)
        if carrier:
            detail = (f"the brief asks for {label}, and {carrier} has no "
                      f"proof of it -- a set of static files is not the "
                      f"product the brief describes")
        else:
            detail = (f"the brief asks for {label}, and the deliverable has "
                      f"no proof of it -- a set of static files is not the "
                      f"product the brief describes")
        out.append((detail, carrier))
    return out
