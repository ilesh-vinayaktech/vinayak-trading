# ruff: noqa: E501
"""A minimal OpenAI-compatible chat client (NVIDIA's hosted API speaks the same protocol). No streaming, no tools, no retries: one call is one request against the rate limit, which the caller counts
(`ratelimit.acquire`). The transport is injected, so tests never reach the network, and the API key is never put in an error message."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

DEFAULT_BASE = "https://integrate.api.nvidia.com/v1"
DEFAULT_RPM = 40
DEFAULT_TIMEOUT = 45.0
Http = Callable[[str, dict[str, str], bytes, float], tuple[int, bytes]]


class LlmError(RuntimeError):
    """The model could not be used; the message is safe to show."""


class LlmRateLimited(LlmError):
    """The provider answered 429 although the limiter allowed the request."""


class LlmUnavailable(LlmError):
    """The provider answered 5xx (Gemini sends 503 when it is overloaded): usually gone a moment later, so the caller may retry."""


@dataclass(frozen=True)
class LlmConfig:
    api_key: str
    model: str
    base_url: str = DEFAULT_BASE
    rpm: int = DEFAULT_RPM
    timeout_s: float = DEFAULT_TIMEOUT


@dataclass(frozen=True)
class Reply:
    text: str
    model: str
    tokens: int | None
    seconds: float


def from_env(env: Mapping[str, str]) -> LlmConfig | None:
    """LLM_API_KEY / LLM_MODEL / LLM_BASE_URL / LLM_RPM, with the older OPENAI_KEY / OPENAI_MODEL as a fallback. None when there is no key or no model."""
    key = (env.get("LLM_API_KEY") or env.get("OPENAI_KEY") or "").strip()
    model = (env.get("LLM_MODEL") or env.get("OPENAI_MODEL") or "").strip()
    if not key or not model:
        return None
    rpm = DEFAULT_RPM
    try:
        rpm = max(1, int(env.get("LLM_RPM", "")))
    except ValueError:
        pass
    return LlmConfig(
        key,
        model,
        (env.get("LLM_BASE_URL") or DEFAULT_BASE)
        .strip()
        .rstrip("/")
        .removesuffix("/chat/completions"),  # the full endpoint URL is a natural thing to paste
        rpm,
        DEFAULT_TIMEOUT,
    )


def urllib_post(
    url: str, headers: dict[str, str], body: bytes, timeout: float
) -> tuple[int, bytes]:
    req = urllib.request.Request(url, body, headers)  # noqa: S310 (a fixed https URL from configuration)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def chat(
    cfg: LlmConfig,
    messages: Sequence[Mapping[str, object]],
    *,
    http: Http = urllib_post,
    max_tokens: int = 1500,
    temperature: float = 0.2,
) -> Reply:
    payload: dict[str, object] = {
        "model": cfg.model,
        "messages": list(messages),
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": False,
    }
    if "nvidia.com" in cfg.base_url:
        # NVIDIA's reasoning models otherwise spend the whole budget thinking (50 s, empty answer on 2026-11-23); other providers may reject the unknown key
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    body = json.dumps(payload).encode()
    t0 = time.monotonic()
    try:
        status, raw = http(
            f"{cfg.base_url}/chat/completions",
            {
                "Authorization": f"Bearer {cfg.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "algo-trading/1.0",  # Cloudflare in front of some providers (Groq) refuses the default Python-urllib one with 403
            },
            body,
            cfg.timeout_s,
        )
    except (TimeoutError, OSError) as e:
        raise LlmError(f"the model did not answer within {cfg.timeout_s:.0f} s") from e
    if status == 429:
        raise LlmRateLimited("the model provider says too many requests; try again in a minute")
    if status in (500, 502, 503, 504):
        raise LlmUnavailable(f"the model provider is busy right now (HTTP {status})")
    if status != 200:
        raise LlmError(
            f"the model provider answered HTTP {status}"
        )  # the body can echo the key: it is not shown
    try:
        data = json.loads(raw)
        choice = data["choices"][0]
        text = choice["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise LlmError("the model's answer could not be read") from e
    if not isinstance(text, str) or not text.strip():
        raise LlmError(
            "the model sent an empty answer (it may have used its whole budget thinking)"
        )
    usage = data.get("usage") or {}
    return Reply(
        text,
        str(data.get("model") or cfg.model),
        usage.get("total_tokens") if isinstance(usage.get("total_tokens"), int) else None,
        time.monotonic() - t0,
    )
