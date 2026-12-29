"""LLM client abstraction: Chat Completions (API), FakeLLM, and factory.

API keys are read only from the environment (``LLM_API_KEY``) and are never
logged or included in error messages.
"""

from __future__ import annotations

import copy
import json
import os
import re
import socket
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Mapping

from .errors import ConfigError, LLMConfigError, LLMError
from .models import LLMResponse, LLMUsage, ToolCall

_SECRET_RE = re.compile(r"sk-[A-Za-z0-9_-]{8,}")


class LLMClient(ABC):
    """Abstract LLM client."""

    model: str = ""
    kind: str = "base"

    @abstractmethod
    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        """Send ``messages`` (and optional tool schemas) and return a response."""
        raise NotImplementedError


def _sanitize_text(text: Any, secret: str | None = None) -> str:
    s = str(text if text is not None else "")
    if secret and len(secret) >= 4:
        s = s.replace(secret, "[REDACTED]")
    return _SECRET_RE.sub("[REDACTED]", s)


class ChatCompletionsClient(LLMClient):
    """OpenAI-compatible ``/chat/completions`` client using urllib only."""

    kind = "api"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.0,
        max_tokens: int = 2048,
        timeout_seconds: float = 120,
        max_retries: int = 3,
    ) -> None:
        self.base_url = str(base_url or "").strip()
        self._api_key = str(api_key or "")
        self.model = str(model or "")
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_seconds = timeout_seconds
        self.max_retries = int(max_retries)

    def _endpoint(self) -> str:
        base = self.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"

    def _excerpt(self, text: Any, limit: int = 300) -> str:
        collapsed = " ".join(_sanitize_text(text, self._api_key).split())
        if len(collapsed) > limit:
            return collapsed[:limit] + "..."
        return collapsed

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(8.0, 0.5 * (2 ** attempt))

    @staticmethod
    def _parse_arguments(raw: Any) -> dict[str, Any]:
        if isinstance(raw, dict):
            return dict(raw)
        if raw is None or raw == "":
            return {}
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                return {"_raw_arguments": raw}
            if isinstance(parsed, dict):
                return parsed
            return {"value": parsed}
        return {"value": raw}

    def _parse_response(self, payload: Any) -> LLMResponse:
        if not isinstance(payload, dict):
            raise LLMError("LLM response JSON is not an object")
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMError("LLM response has no choices")
        choice = choices[0] if isinstance(choices[0], dict) else {}
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        content = message.get("content")
        if content is None:
            content = ""
        elif not isinstance(content, str):
            content = str(content)
        tool_calls: list[ToolCall] = []
        raw_calls = message.get("tool_calls") or []
        if isinstance(raw_calls, list):
            for index, raw_call in enumerate(raw_calls):
                if not isinstance(raw_call, dict):
                    continue
                fn = raw_call.get("function") if isinstance(raw_call.get("function"), dict) else {}
                name = fn.get("name") or raw_call.get("name") or ""
                arguments = self._parse_arguments(fn.get("arguments", raw_call.get("arguments", {})))
                call_id = raw_call.get("id") or f"call-{index + 1}"
                tool_calls.append(
                    ToolCall(id=str(call_id), name=str(name), arguments=arguments)
                )
        usage_raw = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        prompt_tokens = int(usage_raw.get("prompt_tokens", 0) or 0)
        completion_tokens = int(usage_raw.get("completion_tokens", 0) or 0)
        total_tokens = int(usage_raw.get("total_tokens", 0) or 0)
        if not total_tokens:
            total_tokens = prompt_tokens + completion_tokens
        usage = LLMUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )
        finish_reason = choice.get("finish_reason") or ""
        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            usage=usage,
            finish_reason=str(finish_reason),
            raw=payload,
        )

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        url = self._endpoint()
        attempts = max(1, self.max_retries + 1)
        last_error: LLMError | None = None
        for attempt in range(attempts):
            request = urllib.request.Request(
                url,
                data=data,
                method="POST",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                    raw_bytes = response.read()
                try:
                    payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
                except json.JSONDecodeError as exc:
                    raise LLMError(f"LLM response is not valid JSON: {exc}") from None
                return self._parse_response(payload)
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
                try:
                    error_body = exc.read().decode("utf-8", errors="replace")
                except Exception:  # noqa: BLE001 - best effort body read
                    error_body = ""
                excerpt = self._excerpt(error_body)
                message = f"LLM request failed with HTTP {status}: {excerpt}"
                if status == 429 or 500 <= status <= 599:
                    last_error = LLMError(message)
                    if attempt + 1 < attempts:
                        time.sleep(self._backoff(attempt))
                        continue
                    raise last_error from None
                # 400/401/403/404 and other client errors are not retryable.
                raise LLMError(message) from None
            except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                last_error = LLMError(
                    f"LLM request failed (network/timeout error): "
                    f"{self._excerpt(reason)}"
                )
                if attempt + 1 < attempts:
                    time.sleep(self._backoff(attempt))
                    continue
                raise last_error from None
        raise last_error or LLMError("LLM request failed")


class FakeLLM(LLMClient):
    """Deterministic scripted LLM for tests and offline runs.

    When a script item has no ``usage`` entry, the token usage is a fixed
    per-call value that does not depend on the message content:
    ``prompt_tokens = 1000``, ``completion_tokens = 10 + 20 * len(tool_calls)``
    and ``total_tokens = prompt_tokens + completion_tokens``. An explicit
    ``usage`` dict (or :class:`LLMUsage`) in the script item overrides these
    values.
    """

    kind = "fake"
    DEFAULT_PROMPT_TOKENS = 1000
    DEFAULT_COMPLETION_BASE_TOKENS = 10
    DEFAULT_COMPLETION_TOKENS_PER_TOOL_CALL = 20

    def __init__(self, script: "list[dict[str, Any]] | Callable[[list[dict], list[dict] | None], dict]") -> None:
        if not isinstance(script, list) and not callable(script):
            raise LLMError("fake LLM script must be a list of dicts or a callable")
        self.script = script
        self.model = "fake"
        self.requests: list[dict[str, Any]] = []
        self._index = 0
        self._call_counter = 0

    def _next_call_id(self) -> str:
        self._call_counter += 1
        return f"call-{self._call_counter}"

    @classmethod
    def default_usage(cls, tool_call_count: int) -> LLMUsage:
        """Return the deterministic usage used when a script item has no ``usage``."""
        prompt_tokens = cls.DEFAULT_PROMPT_TOKENS
        completion_tokens = cls.DEFAULT_COMPLETION_BASE_TOKENS + (
            cls.DEFAULT_COMPLETION_TOKENS_PER_TOOL_CALL * int(tool_call_count)
        )
        return LLMUsage(prompt_tokens, completion_tokens, prompt_tokens + completion_tokens)

    def _build_response(self, item: Any, messages: Any, tools: Any) -> LLMResponse:
        if not isinstance(item, dict):
            raise LLMError(f"fake LLM script item must be a dict, got {type(item).__name__}")
        content = item.get("content")
        if content is None:
            content = ""
        elif not isinstance(content, str):
            content = str(content)
        tool_calls: list[ToolCall] = []
        raw_calls = item.get("tool_calls") or []
        if not isinstance(raw_calls, list):
            raise LLMError("fake LLM script 'tool_calls' must be a list")
        for raw_call in raw_calls:
            if not isinstance(raw_call, dict):
                raise LLMError("fake LLM tool call entries must be dicts")
            fn = raw_call.get("function") if isinstance(raw_call.get("function"), dict) else {}
            name = raw_call.get("name") or fn.get("name") or ""
            arguments = raw_call.get("arguments", fn.get("arguments", {}))
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    arguments = {"_raw_arguments": arguments}
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                arguments = {"value": arguments}
            call_id = raw_call.get("id") or self._next_call_id()
            tool_calls.append(ToolCall(id=str(call_id), name=str(name), arguments=dict(arguments)))
        usage_raw = item.get("usage")
        if isinstance(usage_raw, LLMUsage):
            usage = LLMUsage(
                usage_raw.prompt_tokens, usage_raw.completion_tokens, usage_raw.total_tokens
            )
        elif isinstance(usage_raw, dict):
            prompt_tokens = int(usage_raw.get("prompt_tokens", 0) or 0)
            completion_tokens = int(usage_raw.get("completion_tokens", 0) or 0)
            total_tokens = int(usage_raw.get("total_tokens", 0) or 0)
            if not total_tokens:
                total_tokens = prompt_tokens + completion_tokens
            usage = LLMUsage(prompt_tokens, completion_tokens, total_tokens)
        else:
            usage = self.default_usage(len(tool_calls))
        finish_reason = item.get("finish_reason") or ("tool_calls" if tool_calls else "stop")
        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            usage=usage,
            finish_reason=str(finish_reason),
            raw=item.get("raw"),
        )

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> LLMResponse:
        self.requests.append(
            {"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools)}
        )
        if callable(self.script):
            try:
                item = self.script(copy.deepcopy(messages), copy.deepcopy(tools))
            except LLMError:
                raise
            except Exception as exc:  # noqa: BLE001 - surface as LLMError
                raise LLMError(f"fake LLM callable failed: {exc}") from exc
            if item is None:
                raise LLMError("fake LLM callable returned None")
        else:
            if self._index >= len(self.script):
                raise LLMError("fake LLM script exhausted")
            item = self.script[self._index]
            self._index += 1
        return self._build_response(item, messages, tools)


def load_fake_script(path: "str | Path") -> list[dict[str, Any]]:
    """Load a fake LLM script from a JSON file (must be a list of objects)."""
    script_path = Path(path)
    if not script_path.is_file():
        raise ConfigError(f"fake LLM script not found: {script_path}")
    try:
        text = script_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read fake LLM script {script_path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"invalid JSON in fake LLM script {script_path}: {exc}") from exc
    if not isinstance(data, list):
        raise ConfigError(f"fake LLM script {script_path} must be a JSON list of response objects")
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            raise ConfigError(
                f"fake LLM script {script_path}: item {index} must be a JSON object"
            )
    return data


def make_llm(
    config: Mapping[str, Any] | None,
    env: Mapping[str, str] | None = None,
    fake_script_path: "str | Path | None" = None,
    model_override: str | None = None,
) -> LLMClient | None:
    """Build an LLM client from config + environment.

    ``mode='none'`` -> None; ``mode='fake'`` -> FakeLLM(script);
    ``mode='api'`` -> ChatCompletionsClient (requires LLM_BASE_URL, LLM_API_KEY
    and LLM_MODEL in the environment, unless ``model_override`` supplies the
    model).
    """
    if config is None:
        llm_cfg: dict[str, Any] = {}
    elif isinstance(config, Mapping) and isinstance(config.get("llm"), Mapping):
        llm_cfg = dict(config["llm"])
    elif isinstance(config, Mapping):
        llm_cfg = dict(config)
    else:
        raise ConfigError("config must be a mapping")

    mode = llm_cfg.get("mode", "api")
    if mode == "none":
        return None
    if mode == "fake":
        if not fake_script_path:
            raise ConfigError("llm.mode='fake' requires fake_script_path")
        return FakeLLM(load_fake_script(fake_script_path))
    if mode != "api":
        raise ConfigError(f"unknown llm.mode: {mode!r} (expected 'api', 'fake' or 'none')")

    source: Mapping[str, Any] = os.environ if env is None else env
    base_url = str(source.get("LLM_BASE_URL", "") or "").strip()
    api_key = str(source.get("LLM_API_KEY", "") or "").strip()
    env_model = str(source.get("LLM_MODEL", "") or "").strip()
    model = str(model_override).strip() if model_override else env_model
    missing = []
    if not base_url:
        missing.append("LLM_BASE_URL")
    if not api_key:
        missing.append("LLM_API_KEY")
    if not model:
        missing.append("LLM_MODEL")
    if missing:
        raise LLMConfigError(
            "LLM API mode is missing required environment variable(s): "
            + ", ".join(missing)
            + ". Export them in your shell (.env files are not auto-loaded), "
            "or use llm.mode='fake' with a fake script for offline runs."
        )
    return ChatCompletionsClient(
        base_url=base_url,
        api_key=api_key,
        model=model,
        temperature=float(llm_cfg.get("temperature", 0.0)),
        max_tokens=int(llm_cfg.get("max_tokens", 2048)),
        timeout_seconds=float(llm_cfg.get("timeout_seconds", 120)),
        max_retries=int(llm_cfg.get("max_retries", 3)),
    )


__all__ = [
    "LLMClient",
    "ChatCompletionsClient",
    "FakeLLM",
    "load_fake_script",
    "make_llm",
]
