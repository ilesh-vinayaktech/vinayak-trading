# ruff: noqa: E501
"""The model client: an OpenAI-compatible chat request through an injected transport; nothing real is called, and the key never appears in an error."""

import json

import pytest

from algo.llm.client import LlmConfig, LlmError, LlmRateLimited, chat, from_env

CFG = LlmConfig(
    api_key="nvapi-SECRET-KEY-123",
    model="vendor/small",
    base_url="https://api.example/v1",
    rpm=40,
    timeout_s=30.0,
)
MSGS = [{"role": "user", "content": "hi"}]


def ok(text="ok", tokens=12):
    return 200, json.dumps(
        {
            "model": "vendor/small",
            "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            "usage": {"total_tokens": tokens},
        }
    ).encode()


def test_it_posts_the_chat_request_with_the_key_and_returns_the_text_and_usage():
    seen = {}

    def http(url, headers, body, timeout):
        seen.update(url=url, headers=headers, body=json.loads(body), timeout=timeout)
        return ok("hello", 42)

    r = chat(CFG, MSGS, http=http, max_tokens=300)
    assert (r.text, r.model, r.tokens) == ("hello", "vendor/small", 42) and r.seconds >= 0
    assert seen["url"] == "https://api.example/v1/chat/completions" and seen["timeout"] == 30.0
    assert seen["headers"]["Authorization"] == "Bearer nvapi-SECRET-KEY-123"
    assert seen["body"] == {
        "model": "vendor/small",
        "messages": MSGS,
        "max_tokens": 300,
        "temperature": 0.2,
        "stream": False,
    }


@pytest.mark.parametrize(
    "answer",
    [
        (500, b"upstream broke nvapi-SECRET-KEY-123"),
        (401, b'{"error":"bad key nvapi-SECRET-KEY-123"}'),
        (200, b"not json"),
        (200, json.dumps({"choices": []}).encode()),
        (200, json.dumps({"choices": [{"message": {"content": None}}]}).encode()),
    ],
)
def test_a_failure_is_an_error_that_never_contains_the_key(answer):
    with pytest.raises(LlmError) as e:
        chat(CFG, MSGS, http=lambda *a: answer)
    assert "SECRET" not in str(e.value) and "nvapi" not in str(e.value)


def test_a_429_is_its_own_error_so_the_caller_can_back_off_and_is_not_retried_here():
    calls = []

    def http(*a):
        calls.append(1)
        return 429, b'{"detail":"rate"}'

    with pytest.raises(LlmRateLimited):
        chat(CFG, MSGS, http=http)
    assert len(calls) == 1  # one request, one count against the limit


def test_a_timeout_or_network_failure_is_an_error_too():
    def http(*a):
        raise TimeoutError("read timed out")

    with pytest.raises(LlmError, match="did not answer"):
        chat(CFG, MSGS, http=http)


def test_config_comes_from_the_environment_with_the_new_names_first_and_the_old_ones_as_a_fallback():
    new = from_env(
        {
            "LLM_API_KEY": "k1",
            "LLM_MODEL": "m1",
            "LLM_BASE_URL": "https://x/v1/",
            "LLM_RPM": "10",
            "OPENAI_KEY": "old",
            "OPENAI_MODEL": "oldm",
        }
    )
    assert new == LlmConfig(
        "k1", "m1", "https://x/v1", 10, 45.0
    )  # a trailing slash does not double up
    old = from_env({"OPENAI_KEY": "k2", "OPENAI_MODEL": "m2"})
    assert (old.api_key, old.model, old.base_url, old.rpm) == (
        "k2",
        "m2",
        "https://integrate.api.nvidia.com/v1",
        40,
    )
    assert (
        from_env({}) is None and from_env({"LLM_API_KEY": "k"}) is None
    )  # no key or no model: not configured, never a guess
    assert (
        from_env({"LLM_API_KEY": "k", "LLM_MODEL": "m", "LLM_RPM": "lots"}).rpm == 40
    )  # junk keeps the safe default


def test_a_pasted_full_endpoint_url_still_works():
    c = from_env(
        {"LLM_API_KEY": "k", "LLM_MODEL": "m", "LLM_BASE_URL": "https://x/v1/chat/completions/"}
    )
    assert c is not None and c.base_url == "https://x/v1"


def test_the_no_thinking_switch_is_sent_to_nvidia_only():
    seen = {}

    def http(url, headers, body, timeout):
        seen["body"] = json.loads(body)
        return 200, json.dumps({"choices": [{"message": {"content": "x"}}]}).encode()

    chat(CFG, MSGS, http=http)
    assert "chat_template_kwargs" not in seen["body"]  # CFG points at api.example
    nv = LlmConfig(api_key="k", model="m", base_url="https://integrate.api.nvidia.com/v1")
    chat(nv, MSGS, http=http)
    assert seen["body"]["chat_template_kwargs"] == {"enable_thinking": False}
