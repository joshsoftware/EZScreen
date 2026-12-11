import httpx
import pytest

from src.llm import client as llm_client_module
from src.llm.client import OllamaClient

URL = "https://api.groq.com/openai/v1/chat/completions"
OK = {"model": "m", "choices": [{"message": {"content": '{"ok": true}'}}]}


def _patch_transport(monkeypatch, responses):
    calls = []

    def handler(request):
        calls.append(request)
        return responses[min(len(calls) - 1, len(responses) - 1)]

    real = httpx.AsyncClient

    def fake_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(llm_client_module.httpx, "AsyncClient", fake_client)
    return calls


@pytest.fixture
def sleeps(monkeypatch):
    waited = []

    async def fake_sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(llm_client_module.asyncio, "sleep", fake_sleep)
    return waited


@pytest.mark.asyncio
async def test_a_rate_limited_call_waits_as_told_and_retries(monkeypatch, sleeps):
    calls = _patch_transport(
        monkeypatch,
        [httpx.Response(429, headers={"retry-after": "3"}), httpx.Response(200, json=OK)],
    )

    result = await OllamaClient().openai_chat_generate(prompt="hi")

    assert result.response == '{"ok": true}'
    assert len(calls) == 2
    assert sleeps == [3.0]


@pytest.mark.asyncio
async def test_the_wait_is_capped(monkeypatch, sleeps):
    _patch_transport(
        monkeypatch,
        [httpx.Response(429, headers={"retry-after": "600"}), httpx.Response(200, json=OK)],
    )

    await OllamaClient().openai_chat_generate(prompt="hi")

    assert sleeps == [llm_client_module.RATE_LIMIT_MAX_WAIT_SECONDS]


@pytest.mark.asyncio
async def test_it_gives_up_after_the_last_retry(monkeypatch, sleeps):
    calls = _patch_transport(monkeypatch, [httpx.Response(429)])

    with pytest.raises(httpx.HTTPStatusError):
        await OllamaClient().openai_chat_generate(prompt="hi")

    assert len(calls) == llm_client_module.RATE_LIMIT_RETRIES + 1


@pytest.mark.asyncio
async def test_other_errors_are_not_retried(monkeypatch, sleeps):
    calls = _patch_transport(monkeypatch, [httpx.Response(500)])

    with pytest.raises(httpx.HTTPStatusError):
        await OllamaClient().openai_chat_generate(prompt="hi")

    assert len(calls) == 1 and sleeps == []
