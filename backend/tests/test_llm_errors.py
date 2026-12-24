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
