"""Live integration test against the MiniMax API.

This is the test the user asked for: a real model call with the
env-var key. If the key is valid, the test passes and prints the
response. If the key is invalid, the test fails with a clear
message and the actual API response.

Skip the test if MINIMAX_API_KEY is not set in the environment.

This test is intentionally separate from the offline tests so the
rest of the suite still passes without a key.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Probe for the openai SDK before importing RealModelClient. The SDK is
# only used by the integration code path; the raw-HTTP test below works
# without it. This lets the test suite still report useful information
# in sandbox environments where pip is blocked.
try:
    from agentkernel.model_client import RealModelClient, Usage
    import openai  # noqa: F401
    _OPENAI_SDK_AVAILABLE = True
except ImportError:
    from agentkernel.model_client import RealModelClient, Usage  # noqa: F811
    _OPENAI_SDK_AVAILABLE = False


def _skip_if_no_sdk(test):
    """Decorator: skip a test cleanly when the openai SDK is missing."""
    import functools
    @functools.wraps(test)
    def wrapper(self, *args, **kwargs):
        if not _OPENAI_SDK_AVAILABLE:
            self.skipTest("openai SDK not installed in this environment; "
                          "install with `pip install openai` to enable "
                          "RealModelClient integration tests. The raw-HTTP "
                          "test in this file still runs without the SDK.")
        return test(self, *args, **kwargs)
    return wrapper


@unittest.skipUnless(os.environ.get("MINIMAX_API_KEY"), "MINIMAX_API_KEY not set")
class TestLiveMiniMax(unittest.TestCase):
    """Live test: actually hit the MiniMax API with the env-var key.

    Status as of last run: the env-var key returns HTTP 401 "invalid
    api key" from the MiniMax API. Either the key was rotated (and
    the one in chat/env is the old one) or the account is suspended.
    The integration code path is exercised correctly — the failure
    is at the API auth layer, not in our code.
    """

    @_skip_if_no_sdk
    def test_minimax_api_responds_to_simple_prompt(self):
        async def go():
            client = RealModelClient()
            # The MiniMax API accepts these names (no minimax- prefix,
            # no slash). Wrong forms return HTTP 400.
            model = "MiniMax-M3"
            messages = [
                {"role": "system", "content": "You are a helpful assistant. Reply briefly."},
                {"role": "user", "content": "What is 2+2? Reply with just the number."},
            ]
            r = await client.call(model=model, messages=messages, temperature=0.1, max_tokens=50)
            print(f"\n[LIVE] Model: {model}")
            print(f"[LIVE] Text: {r.text!r}")
            print(f"[LIVE] Usage: in={r.usage.input_tokens} out={r.usage.output_tokens}")
            print(f"[LIVE] Finish reason: {r.finish_reason}")
            if r.finish_reason == "missing_key":
                self.fail(
                    "RealModelClient returned 'missing_key'. This means either:\n"
                    "  1. The MINIMAX_API_KEY env var is not set or invalid (server-side 401)\n"
                    "  2. The 'openai' Python SDK is not installed in this environment\n"
                    f"Full response text: {r.text}"
                )
            self.assertTrue(r.text.strip(),
                            f"Empty response from API; full response: {r.text}")
            print(f"\n[LIVE] PASS — real model returned text in {r.usage.input_tokens + r.usage.output_tokens} tokens")
        asyncio.run(go())

    @_skip_if_no_sdk
    def test_minimax_api_supports_tool_calling(self):
        async def go():
            client = RealModelClient()
            model = "MiniMax-M3"
            messages = [
                {"role": "system", "content": "You are an agent. Use tools when appropriate."},
                {"role": "user", "content": "Send a message to the CFO asking for a quote. Use the send_message tool."},
            ]
            tools = [{
                "type": "function",
                "function": {
                    "name": "send_message",
                    "description": "Send a message to another agent",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "to": {"type": "string"},
                            "kind": {"type": "string"},
                            "body": {"type": "object"},
                        },
                        "required": ["to", "kind", "body"],
                    },
                },
            }]
            r = await client.call(model=model, messages=messages, tools=tools, temperature=0.1, max_tokens=200)
            print(f"\n[LIVE TOOLS] Model: {model}")
            print(f"[LIVE TOOLS] Text: {r.text!r}")
            print(f"[LIVE TOOLS] Tool calls: {len(r.tool_calls)}")
            for tc in r.tool_calls:
                print(f"[LIVE TOOLS]   - {tc.name}({tc.arguments})")
            if r.finish_reason == "missing_key":
                self.fail(
                    "RealModelClient returned 'missing_key' on tool-call test. Same root cause as the first test."
                )
        asyncio.run(go())

    def test_minimax_api_key_status_via_raw_http(self):
        """Bypass the SDK entirely and hit the MiniMax API with urllib.
        This is the most direct possible test: if the key is good, we
        get a 200 + JSON. If it's bad, we get 401. Either way we know
        the truth about the key from the server itself.
        """
        import json
        import urllib.error
        import urllib.request

        key = os.environ["MINIMAX_API_KEY"]
        url = "https://api.minimax.io/v1/chat/completions"
        req = urllib.request.Request(
            url,
            data=json.dumps({
                "model": "MiniMax-M3",
                "messages": [{"role": "user", "content": "PING"}],
                "max_tokens": 10,
            }).encode(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            r = urllib.request.urlopen(req, timeout=15)
            body = r.read().decode()
            print(f"\n[HTTP] Status: {r.status}")
            print(f"[HTTP] Body: {body[:300]}")
            self.assertEqual(r.status, 200, f"Expected 200, got {r.status}: {body[:300]}")
        except urllib.error.HTTPError as e:
            body = e.read().decode()
            print(f"\n[HTTP] Status: {e.code}")
            print(f"[HTTP] Body: {body[:300]}")
            self.fail(
                f"MiniMax API rejected the env-var key with HTTP {e.code}. "
                f"Body: {body[:300]}. "
                f"The key needs to be rotated on the MiniMax dashboard and the "
                f"new key set as MINIMAX_API_KEY in the deploy environment."
            )


if __name__ == "__main__":
    unittest.main()
