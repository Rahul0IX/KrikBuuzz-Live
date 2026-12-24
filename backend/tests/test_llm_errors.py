"""When the model API refuses a request, the error says why, so a bad deployment can be fixed from the log."""
import asyncio

import pytest

from app.llm import LLM, LLMError


def test_a_refusal_carries_the_status_model_and_provider_message(fake_llm):
    fake_llm.status = 404
    from app.llm import llm as app_llm

    async def run():
        probe = LLM(app_llm.base_url, "test-key", "no-such-model", 1, 1)
        try:
            await probe.complete([{"role": "user", "content": "hi"}])
        finally:
            await probe.aclose()

    with pytest.raises(LLMError) as err:
        asyncio.run(run())
    text = str(err.value)
    assert "HTTP 404" in text and "no-such-model" in text and "simulated failure" in text
    assert "test-key" not in text


def test_reasoning_effort_is_sent_only_when_configured(fake_llm):
    from app.llm import llm as app_llm
    fake_llm.responder = lambda payload: {"role": "assistant", "content": "ok"}

    async def call(effort):
        probe = LLM(app_llm.base_url, "test-key", "m", 1, 1, reasoning_effort=effort)
        try:
            await probe.complete([{"role": "user", "content": "hi"}])
        finally:
            await probe.aclose()

    asyncio.run(call(None))
    assert "reasoning_effort" not in fake_llm.calls[-1]
    asyncio.run(call("low"))
    assert fake_llm.calls[-1]["reasoning_effort"] == "low"


def test_a_rate_limit_pauses_calls_at_once(fake_llm):
    from app.llm import llm as app_llm
    fake_llm.status = 429

    async def run():
        now = [0.0]
        probe = LLM(app_llm.base_url, "test-key", "m", 1, 1, breaker_pause_s=30.0, clock=lambda: now[0])
        try:
            with pytest.raises(LLMError, match="HTTP 429"):
                await probe.complete([{"role": "user", "content": "hi"}])
            assert not probe.available                      # open after ONE refusal, not five
            with pytest.raises(LLMError, match="circuit open"):
                await probe.complete([{"role": "user", "content": "hi"}])
            assert len(fake_llm.calls) == 1                 # the second call never left the app
            now[0] = 61.0
            assert probe.available                          # long enough pause: twice the usual
        finally:
            await probe.aclose()

    asyncio.run(run())
