"""Groq's json_validate_failed (reasoning used up the output) is retried once
with low reasoning effort instead of failing the resume / question job."""

import json

import httpx
import pytest

from src.llm import client as client_module
from src.llm.client import OllamaClient

JSON_FAILED = {
    "error": {
        "message": "Failed to validate JSON. Please adjust your prompt.",
        "type": "invalid_request_error",
        "code": "json_validate_failed",
        "failed_generation": "",
    }
}
OK = {"model": "openai/gpt-oss-120b", "choices": [{"message": {"content": '{"name": "Meera"}'}}]}


def _client(monkeypatch, handler, model="openai/gpt-oss-120b"):
    real = httpx.AsyncClient
    monkeypatch.setattr(
        client_module.httpx,
        "AsyncClient",
        lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs),
    )
    llm = OllamaClient()
    llm.url = "https://api.groq.test/openai"
    llm.default_model = model
    return llm


@pytest.mark.asyncio
async def test_json_validate_failed_retries_with_low_reasoning(monkeypatch):
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body.get("reasoning_effort"))
        return httpx.Response(400, json=JSON_FAILED) if len(seen) == 1 else httpx.Response(200, json=OK)

    result = await _client(monkeypatch, handler).openai_chat_generate("parse this")

    assert result.response == '{"name": "Meera"}'
    assert seen == [None, "low"]


@pytest.mark.asyncio
async def test_second_json_failure_still_raises(monkeypatch):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(400, json=JSON_FAILED)

    with pytest.raises(httpx.HTTPStatusError):
        await _client(monkeypatch, handler).openai_chat_generate("parse this")
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_other_400s_are_not_retried(monkeypatch):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(400, json={"error": {"code": "context_length_exceeded"}})

    with pytest.raises(httpx.HTTPStatusError):
        await _client(monkeypatch, handler).openai_chat_generate("parse this")
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_models_without_reasoning_effort_are_not_retried(monkeypatch):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(400, json=JSON_FAILED)

    llm = _client(monkeypatch, handler, model="llama-3.3-70b-versatile")
    with pytest.raises(httpx.HTTPStatusError):
        await llm.openai_chat_generate("parse this")
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_low_reasoning_retry_waits_out_a_rate_limit(monkeypatch):
    """The first attempt often uses up the minute's tokens, so the retry gets a 429."""
    replies = [
        httpx.Response(400, json=JSON_FAILED),
        httpx.Response(429, headers={"retry-after": "7"}, json={"error": {"code": "rate_limit_exceeded"}}),
        httpx.Response(200, json=OK),
    ]
    efforts, waits = [], []

    def handler(request):
        efforts.append(json.loads(request.content).get("reasoning_effort"))
        return replies[len(efforts) - 1]

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(client_module.asyncio, "sleep", fake_sleep)
    result = await _client(monkeypatch, handler).openai_chat_generate("parse this")

    assert result.response == '{"name": "Meera"}'
    assert efforts == [None, "low", "low"]
    assert waits == [7.0]
