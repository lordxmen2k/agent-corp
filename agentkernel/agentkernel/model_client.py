"""Model client abstraction.

The whole system goes through one interface so:
- The kernel can run with a mock client (offline tests)
- The kernel can run with a real client (production)
- Every call is metered through Meter
- Provider rotation is a one-line change

RealProvider is the production path. MockProvider is for tests +
local dev when no API key is configured.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from .meter import Usage


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass
class ModelResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    raw: Any = None
    model: str = ""
    finish_reason: str = ""

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)


class ModelClient(Protocol):
    async def call(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 1.0,
        max_tokens: int = 8192,
    ) -> ModelResponse: ...


# ---------- Mock ----------

class MockModelClient:
    """Deterministic mock for offline tests.

    A small built-in scenario library keyed on prompt content. Tests
    can register more scenarios; the default is a generic helpful
    "I'll do the next thing" responder.
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.scenarios: list[dict[str, Any]] = []

    def register(self, match: str, response: ModelResponse) -> None:
        self.scenarios.append({"match": match, "response": response})

    def register_for_role(self, role: str, match: str, response: ModelResponse) -> None:
        """Register a scenario that only fires for the given agent role."""
        self.scenarios.append({"match": match, "response": response, "role": role})

    async def call(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 1.0,
        max_tokens: int = 8192,
    ) -> ModelResponse:
        self.calls.append({"model": model, "messages": messages, "tools": tools})
        # The agent's system prompt contains "# Company context" + role-specific
        # prompt. Detect which role this is by matching the role-specific
        # opener phrases in ROLE_PROMPTS.
        system_msg = next(
            (m["content"] for m in messages if m.get("role") == "system"),
            "",
        )
        role = "unknown"
        # Match the specific opener phrases used in agentkernel.prompts
        OPENERS = {
            "CEO": "You are the CEO of this company.",
            "CFO": "You are the CFO of this company.",
            "COO": "You are the COO of this company.",
            "Designer": "You are the Designer of this company.",
            "Copywriter": "You are the Copywriter of this company.",
            "QC": "You are the QC reviewer of this company.",
            "Sales": "You are the Sales agent of this company.",
        }
        for r, opener in OPENERS.items():
            if opener in (system_msg or ""):
                role = r
                break
        # Combine ALL user messages + system so scenario matches can fire
        # on any context content (history is included in the prompt).
        all_user = "\n".join(
            m.get("content", "") for m in messages if m.get("role") == "user"
        )
        # The most recent user message is the one the agent is reacting to.
        # We match scenarios in REVERSE registration order (most recent first)
        # so the scenario that explicitly handles the newest inbound message
        # wins, instead of FIFO matching the wrong inbound.
        last_user = next(
            (m.get("content", "") for m in reversed(messages) if m.get("role") == "user"),
            "",
        )
        # Candidates: scenarios for this role whose match appears in the
        # all_user blob. Prefer ones that match in last_user; fall back
        # to the all_user blob.
        candidates = []
        for sc in self.scenarios:
            if sc.get("role") and sc["role"] != role:
                continue
            if sc["match"] in all_user:
                in_last = sc["match"] in last_user
                candidates.append((in_last, sc))
        if candidates:
            # prefer the one matching last_user; among those, FIFO
            candidates.sort(key=lambda x: (not x[0], self.scenarios.index(x[1])))
            chosen = candidates[0][1]
            self.scenarios.remove(chosen)
            return chosen["response"]
        # default: emit a no-tool text response that the kernel can parse
        return ModelResponse(
            text=json.dumps({
                "action": "respond",
                "message": "Acknowledged. Proceeding with the next step.",
                "next_role": "",
            }),
            usage=Usage(input_tokens=120, output_tokens=24),
            model=model,
            finish_reason="stop",
        )


# ---------- Real ----------

class RealModelClient:
    """Routes to OpenAI, Anthropic, Google, or MiniMax based on model name.

    API keys come from the env-var-per-provider convention:
        OPENAI_API_KEY, ANTHROPIC_API_KEY, GOOGLE_API_KEY, MINIMAX_API_KEY
    """

    OPENAI_PREFIXES = ("gpt-", "o1", "o3", "o4", "gpt-image", "sora", "dall-e")
    ANTHROPIC_PREFIXES = ("claude-",)
    GOOGLE_PREFIXES = ("gemini-", "imagen-", "veo-", "nano-")
    MINIMAX_PREFIXES = ("minimax-", "hailuo", "speech-", "abab-")
    OPENAI_COMPAT_PREFIXES = ("custom:",)  # explicit OpenAI-compat endpoint

    def __init__(self) -> None:
        self._cache_keys: dict[str, str] = {}

    def _key(self, provider: str) -> str | None:
        if provider in self._cache_keys:
            return self._cache_keys[provider]
        env = {
            "openai": "OPENAI_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY",
            "google": "GOOGLE_API_KEY",
            "minimax": "MINIMAX_API_KEY",
            "custom": "CUSTOM_API_KEY",
        }.get(provider)
        if not env:
            return None
        v = os.environ.get(env)
        self._cache_keys[provider] = v or ""
        return v or None

    def _classify(self, model: str) -> str:
        m = model.lower()
        if m.startswith(self.OPENAI_PREFIXES):
            return "openai"
        if m.startswith(self.ANTHROPIC_PREFIXES):
            return "anthropic"
        if m.startswith(self.GOOGLE_PREFIXES):
            return "google"
        if m.startswith(self.MINIMAX_PREFIXES):
            return "minimax"
        if m.startswith(self.OPENAI_COMPAT_PREFIXES):
            return "custom"
        return "openai"  # default

    async def call(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 1.0,
        max_tokens: int = 8192,
    ) -> ModelResponse:
        provider = self._classify(model)
        if provider == "openai":
            return await self._call_openai(model, messages, tools, temperature, max_tokens)
        if provider == "anthropic":
            return await self._call_anthropic(model, messages, tools, temperature, max_tokens)
        if provider == "google":
            return await self._call_google(model, messages, tools, temperature, max_tokens)
        if provider == "minimax":
            return await self._call_minimax(model, messages, tools, temperature, max_tokens)
        if provider == "custom":
            return await self._call_custom(model, messages, tools, temperature, max_tokens)
        raise RuntimeError(f"Unknown provider for model {model!r}")

    # ---- per-provider adapters ----

    async def _call_openai(self, model, messages, tools, temperature, max_tokens) -> ModelResponse:
        key = self._key("openai")
        if not key:
            return self._unauthorized("openai", model)
        try:
            from openai import AsyncOpenAI
        except ImportError:
            return self._unauthorized("openai (SDK not installed)", model)
        client = AsyncOpenAI(api_key=key)
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools
        r = await client.chat.completions.create(**kwargs)
        choice = r.choices[0]
        tool_calls: list[ToolCall] = []
        if getattr(choice.message, "tool_calls", None):
            for tc in choice.message.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except Exception:
                    args = {}
                tool_calls.append(ToolCall(name=tc.function.name, arguments=args))
        return ModelResponse(
            text=choice.message.content or "",
            tool_calls=tool_calls,
            usage=Usage(
                input_tokens=getattr(r.usage, "prompt_tokens", 0) or 0,
                output_tokens=getattr(r.usage, "completion_tokens", 0) or 0,
            ),
            model=model,
            finish_reason=choice.finish_reason or "",
        )

    async def _call_anthropic(self, model, messages, tools, temperature, max_tokens) -> ModelResponse:
        key = self._key("anthropic")
        if not key:
            return self._unauthorized("anthropic", model)
        try:
            from anthropic import AsyncAnthropic
        except ImportError:
            return self._unauthorized("anthropic (SDK not installed)", model)
        client = AsyncAnthropic(api_key=key)
        sys = next((m["content"] for m in messages if m.get("role") == "system"), "")
        rest = [m for m in messages if m.get("role") != "system"]
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": rest,
            "system": sys,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools
        r = await client.messages.create(**kwargs)
        tool_calls: list[ToolCall] = []
        text_parts: list[str] = []
        for block in r.content:
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                tool_calls.append(ToolCall(name=block.name, arguments=block.input or {}))
        return ModelResponse(
            text="\n".join(text_parts),
            tool_calls=tool_calls,
            usage=Usage(
                input_tokens=getattr(r.usage, "input_tokens", 0) or 0,
                output_tokens=getattr(r.usage, "output_tokens", 0) or 0,
            ),
            model=model,
            finish_reason=getattr(r, "stop_reason", "") or "",
        )

    async def _call_google(self, model, messages, tools, temperature, max_tokens) -> ModelResponse:
        # Use google-genai SDK if available; else HTTP fallback
        try:
            from google import genai  # type: ignore
        except Exception:
            genai = None  # type: ignore
        key = self._key("google")
        if not key:
            return self._unauthorized("google", model)
        if genai is not None:
            client = genai.Client(api_key=key)
            sys = next((m["content"] for m in messages if m.get("role") == "system"), "")
            rest = [m for m in messages if m.get("role") != "system"]
            config = {
                "temperature": temperature,
                "max_output_tokens": max_tokens,
                "system_instruction": sys or None,
            }
            r = client.models.generate_content(model=model, contents=rest, config=config)
            text = getattr(r, "text", "") or ""
            usage = Usage(
                input_tokens=getattr(getattr(r, "usage_metadata", None), "prompt_token_count", 0) or 0,
                output_tokens=getattr(getattr(r, "usage_metadata", None), "candidates_token_count", 0) or 0,
            )
            return ModelResponse(text=text, usage=usage, model=model, finish_reason="stop")
        # HTTP fallback not implemented in v0; surface clean error
        return self._unauthorized("google (no SDK)", model)

    async def _call_minimax(self, model, messages, tools, temperature, max_tokens) -> ModelResponse:
        """MiniMax uses an OpenAI-compatible API at https://api.minimax.io/v1.

        We use the OpenAI SDK with the MiniMax base URL so we get retries,
        streaming, and tool-call parsing for free.

        MiniMax-M3 / M3.1 reasoning defaults to "max" effort, which burns
        most of max_tokens on <think>...</think> blocks. We set
        reasoning_effort="low" to keep the model focused on the actual
        answer / tool call instead of a long internal monologue. Setting
        "none" or disabling thinking returns 400, so "low" is the floor.
        """
        key = self._key("minimax")
        if not key:
            return self._unauthorized("minimax", model)
        try:
            from openai import AsyncOpenAI
        except ImportError:
            return self._unauthorized("minimax (SDK not installed)", model)
        base_url = os.environ.get("MINIMAX_BASE_URL", "https://api.minimax.io/v1")
        client = AsyncOpenAI(api_key=key, base_url=base_url)
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            # Lower reasoning budget so max_tokens is not eaten by <think> blocks
            "reasoning_effort": os.environ.get("MINIMAX_REASONING_EFFORT", "low"),
        }
        if tools:
            kwargs["tools"] = tools
        r = await client.chat.completions.create(**kwargs)
        choice = r.choices[0]
        text = choice.message.content or ""
        # MiniMax models prepend <think>...</think> blocks; strip them.
        if "</think>" in text:
            text = text.split("</think>", 1)[1].lstrip()
        tool_calls: list[ToolCall] = []
        if getattr(choice.message, "tool_calls", None):
            for tc in choice.message.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except Exception:
                    args = {}
                tool_calls.append(ToolCall(name=tc.function.name, arguments=args))
        return ModelResponse(
            text=text,
            tool_calls=tool_calls,
            usage=Usage(
                input_tokens=getattr(r.usage, "prompt_tokens", 0) or 0,
                output_tokens=getattr(r.usage, "completion_tokens", 0) or 0,
            ),
            model=model,
            finish_reason=choice.finish_reason or "",
        )

    async def _call_custom(self, model, messages, tools, temperature, max_tokens) -> ModelResponse:
        key = self._key("custom")
        base_url = os.environ.get("CUSTOM_BASE_URL")
        if not key or not base_url:
            return self._unauthorized("custom (no key or base URL)", model)
        try:
            from openai import AsyncOpenAI
        except ImportError:
            return self._unauthorized("custom (SDK not installed)", model)
        # model arrives as "custom:<user_model_id>"; strip prefix
        actual_model = model.split(":", 1)[1] if ":" in model else model
        client = AsyncOpenAI(api_key=key, base_url=base_url)
        kwargs: dict[str, Any] = {
            "model": actual_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools
        r = await client.chat.completions.create(**kwargs)
        choice = r.choices[0]
        tool_calls: list[ToolCall] = []
        if getattr(choice.message, "tool_calls", None):
            for tc in choice.message.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except Exception:
                    args = {}
                tool_calls.append(ToolCall(name=tc.function.name, arguments=args))
        return ModelResponse(
            text=choice.message.content or "",
            tool_calls=tool_calls,
            usage=Usage(
                input_tokens=getattr(r.usage, "prompt_tokens", 0) or 0,
                output_tokens=getattr(r.usage, "completion_tokens", 0) or 0,
            ),
            model=model,
            finish_reason=choice.finish_reason or "",
        )

    # ---- error helpers ----

    def _unauthorized(self, provider: str, model: str) -> ModelResponse:
        # We don't raise here because the kernel handles "no key" as a
        # recoverable condition: it pings the user to add a key rather
        # than crashing the company.
        # `provider` may be a short tag like "openai", "minimax", or a longer
        # tag like "minimax (SDK not installed)". Distinguish the two cases
        # so the user can tell whether the SDK is missing or the key is bad.
        if "SDK not installed" in provider:
            reason = f"{provider} for {model} — install the provider SDK to enable this integration"
            suggested = (
                f"pip install openai    # for openai / minimax / custom providers\n"
                f"pip install anthropic  # for anthropic"
            )
        else:
            clean = provider.split(" ", 1)[0]
            env_var = f"{clean.upper()}_API_KEY"
            reason = f"{provider} API key missing or invalid for {model}"
            suggested = f"Set the {env_var} env var or add the key in the company settings."
        return ModelResponse(
            text=json.dumps({
                "action": "ping_user",
                "reason": reason,
                "suggested_action": suggested,
            }),
            usage=Usage(),
            model=model,
            finish_reason="missing_key",
        )
