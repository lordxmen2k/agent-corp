"""Measure how long a long MiniMax generation actually takes.

Runs INSIDE the container, with the container's key, against the model
the company uses. It issues the same kind of request the Copywriter
makes (a long structured document) and reports the wall-clock latency.

This is how the per-model-call timeout gets calibrated: the previous
value (240 s) was a guess, and a live job showed it is too tight for the
longest briefs.

Usage:  python /tmp/measure_model_latency.py [model] [repeats]
"""
import asyncio
import json
import os
import sys
import time
import urllib.request

PROMPT = """Write a pricing page for Acme Analytics, a product analytics \
company. Required sections, as exact markdown headers:

## Overview
## Starter
## Growth
## Scale
## FAQ

Use exactly these prices: Starter at 29 dollars per month, Growth at 99 \
dollars per month, Scale at 299 dollars per month billed annually. State \
what each tier includes and who it is for. The FAQ must answer at least \
four real questions, including what happens when a customer exceeds \
their event quota. At least 260 words."""

# The agent sends the adaptive thinking pass; a raw call without it is
# several times faster and is NOT what the agent experiences.
THINKING = os.environ.get("MEASURE_THINKING", "1") != "0"


def key() -> str:
    for path in ("/etc/agent-corp/secrets.env",
                 "/data/secrets.env",
                 os.environ.get("AGENT_CORP_SECRETS_FILE", "")):
        if path and os.path.exists(path):
            for line in open(path, encoding="utf-8"):
                line = line.strip()
                if line.startswith("MINIMAX_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return os.environ.get("MINIMAX_API_KEY", "")


async def one(model: str, base: str, k: str) -> float:
    body = {
        "model": model,
        "messages": [{"role": "user", "content": PROMPT}],
        "temperature": 1.0,
        "top_p": 0.95,
        "max_tokens": 16000,
    }
    if THINKING:
        # Exactly what agentkernel.model_client sends for a model that
        # supports reasoning: the adaptive thinking pass and the split
        # reasoning channel.
        body["thinking"] = {"type": "adaptive"}
        body["reasoning_split"] = True
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {k}"},
        method="POST",
    )
    started = time.monotonic()
    loop = asyncio.get_event_loop()
    raw = await loop.run_in_executor(
        None, lambda: urllib.request.urlopen(req, timeout=1200).read())
    elapsed = time.monotonic() - started
    data = json.loads(raw)
    content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    words = len(content.split())
    print(f"  {elapsed:6.1f}s  words={words:<6} model={model} "
          f"finish={data.get('choices', [{}])[0].get('finish_reason')}")
    return elapsed


async def main() -> None:
    model = sys.argv[1] if len(sys.argv) > 1 else "MiniMax-M3.1-Flash"
    repeats = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    base = os.environ.get("MINIMAX_BASE_URL", "https://api.minimax.io/v1")
    k = key()
    if not k:
        print("no key found")
        return
    print(f"model={model} base={base} repeats={repeats}")
    times = []
    for i in range(repeats):
        times.append(await one(model, base, k))
    times.sort()
    print(f"\nmin={times[0]:.1f}s  max={times[-1]:.1f}s  "
          f"mean={sum(times)/len(times):.1f}s")


asyncio.run(main())
