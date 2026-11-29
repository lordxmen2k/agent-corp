"""The ops self-test: the TLS wiring and the media briefs.

Two things are checked here, and both of them are regressions rather
than features:

* **The TLS wiring.** The dashboard's nginx config has to serve HTTPS
  when the operator supplies a certificate, keep serving plain HTTP when
  they do not, and keep injecting the control plane's API key on BOTH.
  The bind address must stay on the loopback: the dashboard holds the
  API key, and exposing the port is a decision somebody has to make out
  loud.

* **The media briefs.** The eval set covers an image deliverable, a
  motion deliverable and a video deliverable. Each of those briefs has
  to LOAD, has to be SATISFIABLE (its reference deliverable passes it)
  and has to BITE (a broken deliverable fails it). A brief that passes
  everything is not a regression guard.

    python scripts/ops_self_test.py

Prints one line per check and a final PASS or FAIL. Exit code 0 means
every check passed.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EVALS = REPO / "evals"
sys.path.insert(0, str(EVALS))

import rubric  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append((name, bool(ok), detail))
    print(f"  [{'ok  ' if ok else 'FAIL'}] {name}"
          f"{(' -- ' + detail) if detail else ''}")
    return bool(ok)


# ---- the TLS wiring ------------------------------------------------------

COMPOSE = REPO / "docker-compose.yml"
NGINX = REPO / "dashboard" / "nginx.conf"
ENTRYPOINT = REPO / "dashboard" / "entrypoint.sh"


def compose_text() -> str:
    return COMPOSE.read_text(encoding="utf-8")


def check_compose() -> None:
    print("1. the compose file")
    text = compose_text()
    try:
        import yaml
        data = yaml.safe_load(text)
        check("the compose file parses", isinstance(data, dict))
    except ImportError:
        check("the compose file parses (yaml not installed: text check only)",
              True, "PyYAML is not installed")
    except Exception as exc:  # noqa: BLE001
        check("the compose file parses", False, str(exc))
        return

    check("the default bind address is still the loopback",
          "${BIND_ADDR:-127.0.0.1}:${DASHBOARD_PORT:-8080}:80" in text)
    # v2.2.355: THE DASHBOARD'S PORT IS AN ENV VAR, and its DEFAULT is
    # still 8080. The operator's own machine may already have that port
    # -- a local model server of theirs does -- and a dashboard that
    # cannot bind is a dashboard that does not come up.
    check("the default dashboard port is still 8080",
          "${DASHBOARD_PORT:-8080}" in text)
    # Every default the bind address is given must be the loopback. The
    # comment in the compose file may MENTION 0.0.0.0 as the thing an
    # operator can deliberately choose; what must not happen is that it
    # is the default.
    defaults = re.findall(r"\$\{BIND_ADDR:-([^}]*)\}", text)
    check("every bind address defaults to the loopback",
          bool(defaults) and all(d == "127.0.0.1" for d in defaults),
          str(defaults))
    check("HTTPS is published on 443 in the container",
          "${BIND_ADDR:-127.0.0.1}:${TLS_PORT:-8443}:443" in text)
    check("the certificate mount is read-only",
          "./config/tls:/etc/agent-corp/tls:ro" in text)
    check("the dashboard is told the public HTTPS port",
          "AGENT_CORP_PUBLIC_HTTPS_PORT" in text)

    # The resolved service, when the file parses.
    try:
        import yaml
        service = (yaml.safe_load(text) or {}).get("services", {}).get("dashboard", {})
        ports = service.get("ports") or []
        published = [str(p) for p in ports]
        check("the dashboard publishes both ports",
              any(":80" in p for p in published)
              and any(":443" in p for p in published), str(published))
        volumes = [str(v) for v in (service.get("volumes") or [])]
        check("the TLS volume is mounted read-only",
              any(":/etc/agent-corp/tls:ro" in v for v in volumes))
    except Exception as exc:  # noqa: BLE001
        check("the dashboard service is well formed", False, str(exc))


def check_nginx() -> None:
    print("2. the nginx template")
    text = NGINX.read_text(encoding="utf-8")
    check("the plain HTTP block is marked",
          "@@BEGIN_HTTP_PLAIN@@" in text and "@@END_HTTP_PLAIN@@" in text)
    check("the redirect block is marked",
          "@@BEGIN_HTTP_REDIRECT@@" in text and "@@END_HTTP_REDIRECT@@" in text)
    check("the HTTPS block is marked",
          "@@BEGIN_TLS@@" in text and "@@END_TLS@@" in text)
    check("the HTTPS block listens on 443 with TLS",
          "listen 443 ssl;" in text)
    check("the HTTPS block names a certificate and a key",
          "ssl_certificate @@TLS_CERT@@;" in text
          and "ssl_certificate_key @@TLS_KEY@@;" in text)
    check("plain HTTP redirects to HTTPS",
          re.search(r"return\s+30[18]\s+https://", text) is not None)

    # THE API KEY, on both blocks. A server block that proxies /api
    # without the key is a dashboard that works over HTTP and 401s over
    # HTTPS.
    plain = _block(text, "@@BEGIN_HTTP_PLAIN@@", "@@END_HTTP_PLAIN@@")
    tls = _block(text, "@@BEGIN_TLS@@", "@@END_TLS@@")
    check("the plain HTTP block injects the API key",
          'proxy_set_header X-API-Key "@@AGENT_CORP_API_KEY@@";' in plain)
    check("the HTTPS block injects the API key too",
          'proxy_set_header X-API-Key "@@AGENT_CORP_API_KEY@@";' in tls)
    check("the HTTPS block proxies /api",
          "location /api/" in tls and "proxy_pass $control_plane;" in tls)


def _block(text: str, begin: str, end: str) -> str:
    start = text.find(begin)
    stop = text.find(end)
    if start < 0 or stop < 0:
        return ""
    return text[start:stop]


def check_entrypoint() -> None:
    print("3. the entrypoint")
    text = ENTRYPOINT.read_text(encoding="utf-8")
    check("the entrypoint looks for a certificate and a key",
          "server.crt" in text and "server.key" in text)
    check("the entrypoint takes the TLS block out when there is no cert",
          re.search(r"/@@BEGIN_TLS@@/,/@@END_TLS@@/d", text) is not None)
    check("the entrypoint takes the redirect block out when there is no cert",
          re.search(r"/@@BEGIN_HTTP_REDIRECT@@/,/@@END_HTTP_REDIRECT@@/d",
                    text) is not None)
    check("the entrypoint takes the plain block out when there IS a cert",
          re.search(r"/@@BEGIN_HTTP_PLAIN@@/,/@@END_HTTP_PLAIN@@/d",
                    text) is not None)
    check("the entrypoint fills the certificate and the key in",
          "@@TLS_CERT@@" in text and "@@TLS_KEY@@" in text)


# ---- the media briefs ----------------------------------------------------

NEW_BRIEFS = ("harborlight-wordmark", "fennwick-motion-banner",
              "saltcreek-teaser-package")


def break_harborlight(files: dict[str, str]) -> dict[str, str]:
    """The wordmark stops being live text."""
    out = dict(files)
    out["harborlight-wordmark.svg"] = out["harborlight-wordmark.svg"].replace(
        "<text", "<converted-to-outlines")
    return out


def break_fennwick(files: dict[str, str]) -> dict[str, str]:
    """The banner stops looping."""
    out = dict(files)
    out["fennwick-motion-banner.svg"] = out["fennwick-motion-banner.svg"].replace(
        'repeatCount="indefinite"', 'repeatCount="1"')
    return out


def break_saltcreek(files: dict[str, str]) -> dict[str, str]:
    """The subtitle file loses a cue."""
    out = dict(files)
    srt = out["saltcreek-teaser.srt"]
    marker = "\n11\n00:00:17,000 --> 00:00:18,500"
    out["saltcreek-teaser.srt"] = srt.replace(marker, "")
    return out


BREAKERS = {
    "harborlight-wordmark": break_harborlight,
    "fennwick-motion-banner": break_fennwick,
    "saltcreek-teaser-package": break_saltcreek,
}


def check_briefs() -> None:
    print("4. the media briefs")
    briefs = rubric.load_briefs()
    ids = [b.get("id") for b in briefs]
    check("the eval set loads", len(briefs) >= 31, f"{len(briefs)} briefs")
    check("the brief ids are unique", len(set(ids)) == len(ids))
    for wanted in NEW_BRIEFS:
        check(f"the brief {wanted} is in the set", wanted in ids)

    for wanted in NEW_BRIEFS:
        brief = rubric.brief_by_id(wanted, briefs)
        files = rubric.expected_files(brief)
        check(f"{wanted}: it names the files it wants",
              bool(files) and len(files) == len(
                  (brief.get("rubric") or {}).get("required_files") or []))
        check(f"{wanted}: the reference deliverable is there",
              all(bool(body) for body in (files or {}).values()))

        entry = rubric.expected_path(brief)
        content = entry.read_text(encoding="utf-8", errors="replace") \
            if entry.exists() else ""
        result = rubric.score(brief, content, path=str(entry), files=files)
        check(f"{wanted}: the reference deliverable passes its own rubric",
              result["passed"],
              f"total={result['total']} failed={result['failed_gates']} "
              f"issues={result['issues'][:2]}")

        broken = BREAKERS[wanted](files or {})
        broken_result = rubric.score(brief, content, path=str(entry),
                                     files=broken)
        check(f"{wanted}: a broken deliverable FAILS the brief",
              not broken_result["passed"],
              f"total={broken_result['total']} "
              f"failed={broken_result['failed_gates']}")


def main() -> int:
    check_compose()
    check_nginx()
    check_entrypoint()
    check_briefs()

    failed = [name for name, ok, _ in CHECKS if not ok]
    print()
    if failed:
        print(f"FAIL: {len(failed)} of {len(CHECKS)} checks failed:")
        for name in failed:
            print(f"  - {name}")
        return 1
    print(f"PASS: {len(CHECKS)} checks -- the TLS wiring is in place and the "
          f"media briefs load, score and bite.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
