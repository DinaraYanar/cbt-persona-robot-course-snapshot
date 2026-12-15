"""Server-side LLM clients (OpenAI GPT 6.1 SOL & Anthropic Claude Sonnet 5.5)."""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from anthropic import Anthropic
from dotenv import dotenv_values, load_dotenv
from openai import OpenAI

from cbt_chat.protocol import ConversationConfig, DEFAULT_PROJECT_ROOT

OPENAI_PLACEHOLDER_KEY = "your_openai_api_key_here"
ANTHROPIC_PLACEHOLDER_KEY = "your_anthropic_api_key_here"

SK_KEY_PATTERN = re.compile(r"sk-(?:ant-|proj-|svcacct-)?[0-9A-Za-z_\-]{16,}")
AUTH_HEADER_PATTERN = re.compile(
    r"((?:x-api-)?key[=:]\s*|Bearer\s+)[^\s&\"']+",
    re.IGNORECASE,
)


class MissingApiKeyError(RuntimeError):
    """Raised when a required provider API key is missing or still a placeholder."""


class ModelRefusalError(RuntimeError):
    """The model declined to answer (Anthropic: stop_reason "refusal"; OpenAI: a refusal part).

    category and explanation are what the provider says about it, when it says anything.
    Raised instead of a reply, so that the caller can tell the team instead of showing an error.
    """

    def __init__(self, provider: str, category: str = "", explanation: str = "") -> None:
        self.provider = provider
        self.category = category
        self.explanation = explanation
        detail = ", ".join(part for part in (category, explanation) if part) or "no reason given"
        super().__init__(f"{provider} declined to answer ({detail}).")


class LLMCallError(RuntimeError):
    """Raised when an upstream LLM API call fails, with secrets redacted."""


@dataclass(frozen=True)
class ReplyResult:
    """Model response plus per-reply timestamps, latency, and token metrics."""

    text: str
    time_sent: str
    time_received: str
    latency_s: float
    latency_ms: float
    input_tokens: int
    output_tokens: int
    thinking_tokens: int
    total_tokens: int
    finish_reason: str
    model_id: str
    # Prompt caching (counted in full from 27 Nov 2026). input_tokens is ALL the input, cached parts included,
    # for both providers; these two say how much of it was read from or written to the cache
    # (they are priced differently, so the cost needs them).
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


def sanitize_error_message(message: str, api_key: str | None = None) -> str:
    """Redact any API keys from error text before logging or returning to UI."""
    cleaned = str(message)
    if api_key and api_key.strip():
        cleaned = cleaned.replace(api_key.strip(), "[REDACTED]")
    cleaned = SK_KEY_PATTERN.sub("[REDACTED_KEY]", cleaned)
    cleaned = AUTH_HEADER_PATTERN.sub(r"\1[REDACTED]", cleaned)
    return cleaned


def _load_provider_api_key(
    env_var: str,
    placeholder: str,
    provider_label: str,
    project_root: Path | None = None,
) -> str:
    """Load an API key strictly on the local host from environment or .env."""
    root = project_root or DEFAULT_PROJECT_ROOT
    env_path = root / ".env"

    if env_path.exists():
        load_dotenv(dotenv_path=env_path, override=False)

    api_key = os.environ.get(env_var, "").strip()
    if (not api_key or api_key == placeholder) and env_path.exists():
        env_values = dotenv_values(env_path)
        file_key = (env_values.get(env_var) or "").strip()
        if file_key:
            api_key = file_key

    if not api_key or api_key == placeholder:
        raise MissingApiKeyError(
            f"{env_var} ({provider_label}) is not configured on the host machine. "
            "Ask the study administrator to paste a valid key into the local .env file."
        )
    return api_key


def load_openai_api_key(project_root: Path | None = None) -> str:
    """Load OPENAI_API_KEY strictly on the local host."""
    return _load_provider_api_key(
        env_var="OPENAI_API_KEY",
        placeholder=OPENAI_PLACEHOLDER_KEY,
        provider_label="OpenAI",
        project_root=project_root,
    )


def load_anthropic_api_key(project_root: Path | None = None) -> str:
    """Load ANTHROPIC_API_KEY strictly on the local host."""
    return _load_provider_api_key(
        env_var="ANTHROPIC_API_KEY",
        placeholder=ANTHROPIC_PLACEHOLDER_KEY,
        provider_label="Anthropic Claude",
        project_root=project_root,
    )


def _timed_call(
    provider_label: str,
    model_id: str,
    api_key: str | None,
    call_fn: Callable[[], Any],
) -> tuple[Any, str, str, float, float]:
    """Execute an upstream LLM call while measuring wall timestamps and latency."""
    time_sent = datetime.now().astimezone().isoformat(timespec="milliseconds")
    t0 = time.perf_counter()
    try:
        response = call_fn()
    except Exception as exc:
        safe_msg = sanitize_error_message(str(exc), api_key=api_key)
        raise LLMCallError(f"{provider_label} API call failed ({model_id}): {safe_msg}") from exc
    t1 = time.perf_counter()
    time_received = datetime.now().astimezone().isoformat(timespec="milliseconds")
    latency_s = round(t1 - t0, 4)
    latency_ms = round((t1 - t0) * 1000.0, 2)
    return response, time_sent, time_received, latency_s, latency_ms


def _build_standard_messages(
    history: list[dict[str, str]],
    user_message: str,
) -> list[dict[str, str]]:
    """Convert chat history and latest user turn into standard role/content dicts."""
    messages: list[dict[str, str]] = []
    for msg in history:
        role = "assistant" if msg.get("role") == "assistant" else "user"
        content_text = str(msg.get("content", "")).strip()
        if content_text:
            messages.append({"role": role, "content": content_text})

    messages.append({"role": "user", "content": user_message.strip()})
    return messages


def _extract_openai_text(response: Any) -> str:
    """Safely extract text from an OpenAI Responses API Response object."""
    text = getattr(response, "output_text", None)
    if text and text.strip():
        return text.strip()

    outputs = getattr(response, "output", None) or []
    parts_text: list[str] = []
    for item in outputs:
        if getattr(item, "type", None) != "message":
            continue
        for block in getattr(item, "content", None) or []:
            block_text = getattr(block, "text", None)
            if block_text:
                parts_text.append(block_text)
    return "\n".join(parts_text).strip()


def _extract_openai_refusal(response: Any) -> str:
    """The text of a refusal part in an OpenAI Responses API answer ("" if there is none)."""
    for item in getattr(response, "output", None) or []:
        if getattr(item, "type", None) != "message":
            continue
        for block in getattr(item, "content", None) or []:
            if getattr(block, "type", None) == "refusal":
                return str(getattr(block, "refusal", "") or "refused")
    return ""


def _extract_openai_finish_reason(response: Any) -> str:
    """Extract completion status or incomplete reason from an OpenAI Response."""
    status = getattr(response, "status", None) or "completed"
    if status == "incomplete":
        details = getattr(response, "incomplete_details", None)
        reason = getattr(details, "reason", None)
        if reason:
            return f"incomplete:{reason}"
    return str(status)


def _extract_anthropic_text(response: Any) -> str:
    """Safely extract text blocks from an Anthropic Message response."""
    blocks = getattr(response, "content", None) or []
    texts: list[str] = []
    for block in blocks:
        block_type = getattr(block, "type", None)
        if block_type is None or block_type == "text":
            block_text = getattr(block, "text", None)
            if block_text:
                texts.append(block_text)
    return "\n".join(texts).strip()


class OpenAIChatClient:
    """Server-side wrapper around OpenAI Responses API for GPT models."""

    def __init__(
        self,
        project_root: Path | None = None,
        client: Any | None = None,
    ) -> None:
        self.project_root = project_root or DEFAULT_PROJECT_ROOT
        self._injected_client = client

    def _get_client(self) -> tuple[Any, str | None]:
        if self._injected_client is not None:
            return self._injected_client, None
        api_key = load_openai_api_key(self.project_root)
        return OpenAI(api_key=api_key), api_key

    def generate_reply(
        self,
        config: ConversationConfig,
        history: list[dict[str, str]],
        user_message: str,
    ) -> ReplyResult:
        """Send conversation to OpenAI Responses API with fixed protocol settings."""
        client, api_key = self._get_client()
        input_messages = _build_standard_messages(history, user_message)

        create_kwargs: dict[str, Any] = {
            "model": config.model.model_id,
            "instructions": config.system_prompt,
            "input": input_messages,
            "max_output_tokens": config.model.max_output_tokens,
        }
        if config.model.reasoning_effort:
            create_kwargs["reasoning"] = {"effort": config.model.reasoning_effort}
        if config.model.temperature is not None:
            create_kwargs["temperature"] = config.model.temperature
        if config.model.top_p is not None:
            create_kwargs["top_p"] = config.model.top_p

        response, time_sent, time_received, latency_s, latency_ms = _timed_call(
            provider_label="OpenAI",
            model_id=config.model.model_id,
            api_key=api_key,
            call_fn=lambda: client.responses.create(**create_kwargs),
        )

        refusal = _extract_openai_refusal(response)
        if refusal:
            raise ModelRefusalError("OpenAI", explanation=refusal)
        reply_text = _extract_openai_text(response)
        finish_reason = _extract_openai_finish_reason(response)
        if not reply_text:
            raise LLMCallError(
                f"OpenAI returned an empty reply (status={finish_reason})."
            )

        usage = getattr(response, "usage", None)
        # OpenAI's input_tokens already include the cached part; cached_tokens says how much
        input_tokens = int(getattr(usage, "input_tokens", 0) or 0)
        in_details = getattr(usage, "input_tokens_details", None)
        cache_read_tokens = int(getattr(in_details, "cached_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        out_details = getattr(usage, "output_tokens_details", None)
        thinking_tokens = int(getattr(out_details, "reasoning_tokens", 0) or 0)
        total_tokens = int(getattr(usage, "total_tokens", 0) or (input_tokens + output_tokens))

        return ReplyResult(
            text=reply_text,
            time_sent=time_sent,
            time_received=time_received,
            latency_s=latency_s,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            thinking_tokens=thinking_tokens,
            total_tokens=total_tokens,
            finish_reason=finish_reason,
            model_id=config.model.model_id,
            cache_read_tokens=cache_read_tokens,
        )


class AnthropicChatClient:
    """Server-side wrapper around Anthropic Messages API for Claude models."""

    def __init__(
        self,
        project_root: Path | None = None,
        client: Any | None = None,
    ) -> None:
        self.project_root = project_root or DEFAULT_PROJECT_ROOT
        self._injected_client = client

    def _get_client(self) -> tuple[Any, str | None]:
        if self._injected_client is not None:
            return self._injected_client, None
        api_key = load_anthropic_api_key(self.project_root)
        return Anthropic(api_key=api_key), api_key

    def generate_reply(
        self,
        config: ConversationConfig,
        history: list[dict[str, str]],
        user_message: str,
    ) -> ReplyResult:
        """Send conversation to Anthropic Claude with fixed protocol settings and metrics."""
        client, api_key = self._get_client()
        messages = _build_standard_messages(history, user_message)

        create_kwargs: dict[str, Any] = {
            "model": config.model.model_id,
            "system": [
                {
                    "type": "text",
                    "text": config.system_prompt,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "max_tokens": config.model.max_output_tokens,
            "messages": messages,
        }
        if config.model.thinking_mode:
            create_kwargs["thinking"] = {"type": config.model.thinking_mode}

        response, time_sent, time_received, latency_s, latency_ms = _timed_call(
            provider_label="Anthropic",
            model_id=config.model.model_id,
            api_key=api_key,
            call_fn=lambda: client.messages.create(**create_kwargs),
        )

        finish_reason = str(getattr(response, "stop_reason", None) or "end_turn")
        if finish_reason == "refusal":
            # A refusal can come with part of a reply: that part is never shown.
            details = getattr(response, "stop_details", None)
            raise ModelRefusalError(
                "Anthropic",
                category=str(getattr(details, "category", None) or ""),
                explanation=str(getattr(details, "explanation", None) or ""),
            )
        reply_text = _extract_anthropic_text(response)
        if not reply_text:
            raise LLMCallError(
                f"Anthropic returned an empty reply (stop_reason={finish_reason})."
            )

        usage = getattr(response, "usage", None)
        # Anthropic counts the cached parts of the prompt apart from input_tokens. All three
        # together are the real input (the system prompt alone is about 12 000 tokens, mostly cached).
        uncached = int(getattr(usage, "input_tokens", 0) or 0)
        cache_read_tokens = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        cache_write_tokens = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        input_tokens = uncached + cache_read_tokens + cache_write_tokens
        output_tokens = int(getattr(usage, "output_tokens", 0) or 0)

        return ReplyResult(
            text=reply_text,
            time_sent=time_sent,
            time_received=time_received,
            latency_s=latency_s,
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            thinking_tokens=0,
            total_tokens=input_tokens + output_tokens,
            finish_reason=finish_reason,
            model_id=config.model.model_id,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
        )


class MultiProviderLLMClient:
    """Routes protocol-pinned chat requests to OpenAI or Anthropic by provider."""

    def __init__(
        self,
        project_root: Path | None = None,
        openai_client: OpenAIChatClient | None = None,
        anthropic_client: AnthropicChatClient | None = None,
    ) -> None:
        self.project_root = project_root or DEFAULT_PROJECT_ROOT
        self.openai_client = openai_client or OpenAIChatClient(project_root=self.project_root)
        self.anthropic_client = anthropic_client or AnthropicChatClient(
            project_root=self.project_root
        )

    def generate_reply(
        self,
        config: ConversationConfig,
        history: list[dict[str, str]],
        user_message: str,
    ) -> ReplyResult:
        if config.model.provider == "openai":
            return self.openai_client.generate_reply(config, history, user_message)
        if config.model.provider == "anthropic":
            return self.anthropic_client.generate_reply(config, history, user_message)
        raise LLMCallError(f"Unsupported model provider: {config.model.provider}")
