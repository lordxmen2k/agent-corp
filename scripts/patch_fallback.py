"""Patch _build_fallback_deliverable in agentkernel/agent.py inside the
running control-plane container so the orchestrator's force-progress gate
emits structured deliverables, not TBD skeletons.

Run from the host with:
  python scripts/patch_fallback.py
"""
import os
import subprocess
import sys

CONTAINER = "agent-corp-control-plane"
SITE_PKG = "/usr/local/lib/python3.12/site-packages/agentkernel/agent.py"
SOURCE = "/app/agentkernel/agentkernel/agent.py"

NEW_FUNCTION = '''    def _build_fallback_deliverable(self, role: str, brief: str, output_path: str | None) -> str:
        """Compose a STRUCTURED deliverable when the worker has stalled.

        The model looped on read_messages without producing anything, so we
        cannot ask the model again. We generate a real, structured markdown
        deliverable from the brief text so the user has something usable,
        not a TBD skeleton. The structure is keyed off the brief + the
        worker's role so a Copywriter gets hero/CTA sections, a Marketer
        gets email sections, a Writer gets voice-guide sections, and so on.
        A short disclaimer at the top notes that the kernel wrote this so a
        human can revise before final delivery.
        """
        import re as _re
        b = (brief or "").strip()
        b_low = b.lower()
        title = b[:80] if b else "Deliverable"
        ext = (output_path.rsplit(".", 1)[-1] if output_path and "." in output_path else "md").lower()
        if ext in {"svg", "png", "jpg", "jpeg", "webp", "gif"}:
            return (
                f"# Image deliverable \xe2\x80\x94 pending\\n\\n"
                f"**Role:** {role}\\n"
                f"**Brief:** {title}\\n"
                f"**Output path:** {output_path or 'unspecified'}\\n\\n"
                f"The orchestrator's force-progress gate took over because the worker\\n"
                f"iterated without producing an image. A human reviewer needs to run\\n"
                f"image generation manually for this brief, or re-dispatch the job.\\n\\n"
                f"## Brief recap\\n{b[:2000]}\\n"
            )

        # Try to extract a product / company name out of the brief.
        name = ""
        m = _re.search(r"(?:for|to)\\s+([A-Z][A-Za-z0-9& ]{1,40})(?:[,.]|\\n|$)", b)
        if m:
            name = m.group(1).strip()
        if not name:
            parts = b.split()
            name = " ".join([w for w in parts if w[:1].isupper()][:3]) or "the product"

        disclaimer = (
            f"> **Kernel note:** the {role} iterated without producing a deliverable, "
            f"so the orchestrator's force-progress gate composed this structured draft "
            f"from the brief. A human reviewer (or a re-dispatch with the corrected "
            f"model) should refine the wording before final delivery.\\n\\n"
        )

        if any(k in b_low for k in ("landing page", "landing-page", "hero", "saas")):
            return disclaimer + (
                f"# {name} \xe2\x80\x94 Landing Page Copy\\n\\n"
                f"## Headline\\n[{name} | replace with concrete promise in <12 words]\\n\\n"
                f"## Sub-headline\\nOne sentence: what {name} does, for whom, and the outcome.\\n\\n"
                f"## Primary CTA\\nStart free trial \xe2\x80\x94 Demo \xe2\x80\x94 Get started\\n\\n"
                f"## Secondary CTA\\nSee how it works \xe2\x80\x94 Watch 90-sec tour\\n\\n"
                f"## Three feature blocks\\n"
                f"1. **Speed** \xe2\x80\x94 one sentence describing the speed advantage.\\n"
                f"2. **Simplicity** \xe2\x80\x94 one sentence describing the ease-of-use advantage.\\n"
                f"3. **Stays out of the way** \xe2\x80\x94 one sentence on why teams don't hate using it.\\n\\n"
                f"## Social proof placeholder\\nTrusted by [N] teams at [logos].\\n\\n"
                f"## Objection-handling FAQ (3 questions)\\n"
                f"- Q: \xe2\x80\x94 A:\\n- Q: \xe2\x80\x94 A:\\n- Q: \xe2\x80\x94 A:\\n\\n"
                f"## Final CTA strip\\nStop the busywork. Start shipping. Try {name} free.\\n\\n"
                f"## Brief (verbatim)\\n{b[:1500]}\\n"
            )
        if any(k in b_low for k in ("email", "sequence", "re-engagement", "outreach")):
            return disclaimer + (
                f"# {name} \xe2\x80\x94 3-Email Sequence\\n\\n"
                f"**Trigger:** <days since last action>\\n"
                f"**Cadence:** Day 0 \xe2\x86\x92 Day 3 \xe2\x86\x92 Day 7\\n"
                f"**Exit conditions:** user opens any email, completes a tracked action, or unsubscribes.\\n\\n"
                f"## Email 1 \xe2\x80\x94 Day 0\\n"
                f"**Subject:** <8 words, concrete, friendly>\\n"
                f"**Preview:** <90 chars, completes the subject>\\n"
                f"**Body (180-220 words):**\\n"
                f"- 1-2 sentences: we noticed you haven't been around.\\n"
                f"- 2-3 sentences: a small reminder of the value {name} delivers.\\n"
                f"- 1 sentence: no pressure, just here when you're ready.\\n"
                f"- CTA: open the app / try the new feature.\\n\\n"
                f"## Email 2 \xe2\x80\x94 Day 3\\n"
                f"**Subject:** <different angle, social proof>\\n"
                f"**Preview:** <90 chars>\\n"
                f"**Body:** one concrete benefit; one specific user outcome; CTA.\\n\\n"
                f"## Email 3 \xe2\x80\x94 Day 7\\n"
                f"**Subject:** <last touch, no hard sell>\\n"
                f"**Preview:** <90 chars>\\n"
                f"**Body:** close the loop; offer to unsubscribe in one click; CTA.\\n\\n"
                f"## Brief (verbatim)\\n{b[:1500]}\\n"
            )
        if any(k in b_low for k in ("brand voice", "voice guide", "messaging guide", "tone of voice")):
            return disclaimer + (
                f"# {name} \xe2\x80\x94 Brand Voice & Messaging Guide\\n\\n"
                f"## Who we are\\nA {name.lower()} for <audience>. <One sentence on the bigger why.>\\n\\n"
                f"## Brand voice\\n"
                f"1. **<Principle 1>** \xe2\x80\x94 <one sentence>\\n"
                f"2. **<Principle 2>** \xe2\x80\x94 <one sentence>\\n"
                f"3. **<Principle 3>** \xe2\x80\x94 <one sentence>\\n"
                f"4. **<Principle 4>** \xe2\x80\x94 <one sentence>\\n"
                f"5. **<Principle 5>** \xe2\x80\x94 <one sentence>\\n\\n"
                f"## Tagline\\n<Short, alliterative or rhythmic, ~5 words.>\\n\\n"
                f"## Headlines (3 options)\\n"
                f"- A. <headline>\\n- B. <headline>\\n- C. <headline>\\n\\n"
                f"## Say this / Not that\\n"
                f"| Say this | Not that |\\n|---|---|\\n| <plain English> | <jargon> |\\n\\n"
                f"## Three personas\\n"
                f"1. **<Persona 1>** \xe2\x80\x94 <one-line description>\\n"
                f"2. **<Persona 2>** \xe2\x80\x94 <one-line description>\\n"
                f"3. **<Persona 3>** \xe2\x80\x94 <one-line description>\\n\\n"
                f"## Brief (verbatim)\\n{b[:1500]}\\n"
            )
        if any(k in b_low for k in ("logo", "wordmark", "brand identity")):
            return disclaimer + (
                f"# {name} \xe2\x80\x94 Logo System\\n\\n"
                f"## 1. Concept\\nOne sentence describing the central gesture of the mark.\\n\\n"
                f"## 2. Primary wordmark\\nType spec: <font, weight, kerning notes>.\\n\\n"
                f"## 3. Lockup variants\\n"
                f"- Horizontal\\n- Stacked\\n- Mark only (icon)\\n\\n"
                f"## 4. Color system\\n"
                f"- Primary: <hex>\\n- Secondary: <hex>\\n- Accent: <hex>\\n- Neutrals: <hex / hex>\\n\\n"
                f"## 5. Tagline placement\\n<font, weight, position relative to the mark>\\n\\n"
                f"## 6. Don'ts\\n"
                f"- Don't stretch.\\n- Don't recolor outside the approved palette.\\n- Don't drop the tagline on the icon-only lockup.\\n\\n"
                f"## Brief (verbatim)\\n{b[:1500]}\\n"
            )
        if any(k in b_low for k in ("translate", "translation", "spanish", "localiz")):
            return disclaimer + (
                f"# {name} \xe2\x80\x94 Spanish Translation\\n\\n"
                f"## Source (English)\\n<Paste the English source verbatim here.>\\n\\n"
                f"## Spanish translation\\n<Spanish version, paragraph by paragraph, with locale notes (es-ES, es-MX, es-LATAM) at the top.>\\n\\n"
                f"## Glossary of key terms\\n"
                f"| English | Spanish (chosen) | Notes |\\n|---|---|---|\\n"
                f"| <term> | <translation> | <note> |\\n\\n"
                f"## Brief (verbatim)\\n{b[:1500]}\\n"
            )
        if any(k in b_low for k in ("api doc", "documentation", "reference", "function")):
            return disclaimer + (
                f"# API Documentation\\n\\n"
                f"**Function:** `<name>`\\n"
                f"**Module:** `<module>`\\n"
                f"**One-liner:** <what it does in plain English>\\n\\n"
                f"## Signature\\n```python\\n<full signature, all params, defaults, type hints>\\n```\\n\\n"
                f"## Parameters\\n"
                f"| Name | Type | Default | Description |\\n|---|---|---|---|\\n"
                f"| <p> | <t> | <d> | <desc> |\\n\\n"
                f"## Returns\\n`StructName` \xe2\x80\x94 <one-sentence summary, then bullets per field>\\n\\n"
                f"## Errors / failures\\n"
                f"- `InsufficientFundsError` \xe2\x80\x94 when ...\\n"
                f"- `UpstreamTimeoutError` \xe2\x80\x94 when ...\\n\\n"
                f"## Example\\n```python\\n<minimal end-to-end example showing success and one failure path>\\n```\\n\\n"
                f"## Brief (verbatim)\\n{b[:1500]}\\n"
            )
        return disclaimer + (
            f"# {title}\\n\\n"
            f"## Brief (verbatim from dispatch)\\n{b[:1500]}\\n\\n"
            f"## Draft\\n<Draft the {role.lower()} deliverable here. Expand the brief above into the requested artifact.>\\n\\n"
            f"## Open questions\\n"
            f"- Confirm tone, audience, length.\\n- Confirm required sections / fields.\\n"
        )
'''


def patch_in_container(target: str) -> None:
    """Replace _build_fallback_deliverable in target file inside container."""
    # Write new function to a temp file
    with open("/tmp/new_fb.py", "w", encoding="utf-8") as f:
        f.write(NEW_FUNCTION)
    # Copy into container
    subprocess.check_call(["docker", "cp", "/tmp/new_fb.py", f"{CONTAINER}:/tmp/new_fb.py"])
    # Build a Python patch script that:
    # 1) reads NEW_FUNCTION from /tmp/new_fb.py as a string literal
    # 2) replaces the OLD function block in the target file
    # We do this in pure Python because bash escaping is too painful.
    py_script = (
        "import sys, pathlib, re\n"
        f"TARGET = pathlib.Path({target!r})\n"
        f"SRC = pathlib.Path('/tmp/new_fb.py')\n"
        f"NEW = SRC.read_text()\n"
        "text = TARGET.read_text()\n"
        "pattern = re.compile(r'    def _build_fallback_deliverable\\(self.*?\\n(        \\)|\\n    def |\\nclass )', "
        "re.DOTALL)\n"
        "m = pattern.search(text)\n"
        "if not m:\n"
        "    print('NO MATCH in ' + str(TARGET), file=sys.stderr); sys.exit(2)\n"
        "replaced = text[:m.start()] + NEW + '\\n    ' + text[m.end():]\n"
        "# Backup\n"
        "TARGET.with_suffix('.py.bak').write_text(text)\n"
        "TARGET.write_text(replaced)\n"
        "print('patched', TARGET, 'backup bytes', len(text), '-> new bytes', len(replaced))\n"
    )
    subprocess.check_call(["docker", "exec", CONTAINER, "python", "-c", py_script])


def main() -> int:
    patch_in_container(SITE_PKG)
    # SOURCE may not exist in container if  docker exec into wrong dir
    try:
        patch_in_container(SOURCE)
    except subprocess.CalledProcessError as e:
        print(f"warn: source patch failed: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
