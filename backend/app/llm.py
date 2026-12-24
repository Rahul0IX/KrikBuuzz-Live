"""Client for an OpenAI-compatible chat completions API, built so a slow or broken model can never
hurt the live feed.

  - a hard timeout on every call
  - a cap on calls in flight, so a burst of balls cannot open hundreds of connections
  - a circuit breaker: after a run of failures it stops calling for a while and callers use their
    fallback straight away instead of each waiting out a timeout
Callers always have a non-model fallback (template commentary, blocklist-only moderation, an
"unavailable" answer), so an LLMError is expected and handled, not fatal."""
import asyncio
import logging
import time

import httpx

from .config import settings

log = logging.getLogger("krikbuzz.llm")


class LLMError(Exception):
    """The model could not be used (not configured, timed out, refused, or the breaker is open)."""


class LLM:
    def __init__(self, base_url, api_key, model, timeout_s, concurrency,
                 breaker_failures=5, breaker_pause_s=30.0, clock=time.monotonic,
                 reasoning_effort=None) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.reasoning_effort = reasoning_effort
        self.timeout_s = timeout_s
        self.breaker_failures = breaker_failures
        self.breaker_pause_s = breaker_pause_s
        self.clock = clock
        self._sem = asyncio.Semaphore(concurrency)
        self._client: httpx.AsyncClient | None = None
        self._failures = 0
        self._open_until = 0.0

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    @property
    def available(self) -> bool:
        """Configured and not currently tripped."""
        return self.enabled and self.clock() >= self._open_until

    def reset(self) -> None:
        self._failures = 0
        self._open_until = 0.0

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.timeout_s)
        return self._client

    async def complete(self, messages: list[dict], *, tools: list[dict] | None = None,
                       max_tokens: int = 200, temperature: float = 0.2) -> dict:
        """One chat completion. Returns the assistant message ({"content": ..., "tool_calls": ...})."""
        if not self.enabled:
            raise LLMError("LLM_API_KEY is not set")
        if not self.available:
            raise LLMError("circuit open after repeated failures")
        body = {"model": self.model, "messages": messages, "max_tokens": max_tokens,
                "temperature": temperature}
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort   # for models that think before answering
        if tools:
            body["tools"] = tools
        try:
            async with self._sem:
                async with asyncio.timeout(self.timeout_s):
                    res = await self._http().post(
                        f"{self.base_url}/chat/completions", json=body,
                        headers={"authorization": f"Bearer {self.api_key}"})
            if res.is_error:
                # The provider's own explanation (wrong model name, bad key, quota) is what is needed
                # to fix a deployment; it never contains our key.
                detail = " ".join(res.text.split())[:500]
                if res.status_code == 429:
                    # Rate limited: stop asking at once (further requests only count against the
                    # limit) and wait at least as long as the provider asks.
                    self._trip(self._retry_after(res))
                    raise LLMError(f"HTTP 429 from {self.base_url} for model '{self.model}', pausing: {detail}")
                raise LLMError(f"HTTP {res.status_code} from {self.base_url} for model '{self.model}': {detail}")
            message = res.json()["choices"][0]["message"]
        except LLMError as exc:
            if "HTTP 429" not in str(exc):
                self._record_failure()
            raise
        except (httpx.HTTPError, asyncio.TimeoutError, KeyError, IndexError, ValueError, TypeError) as exc:
            self._record_failure()
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc
        self._failures = 0
        return message

    def _retry_after(self, res: httpx.Response) -> float:
        try:
            asked = float(res.headers.get("retry-after", 0))
        except ValueError:
            asked = 0.0
        return min(300.0, max(2 * self.breaker_pause_s, asked))

    def _trip(self, pause_s: float) -> None:
        self._open_until = self.clock() + pause_s
        self._failures = 0
        log.warning("LLM circuit opened for %.0fs (rate limited)", pause_s)

    def _record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self.breaker_failures:
            self._open_until = self.clock() + self.breaker_pause_s
            self._failures = 0
            log.warning("LLM circuit opened for %.0fs", self.breaker_pause_s)


llm = LLM(settings.llm_base_url, settings.llm_api_key, settings.llm_model,
          settings.llm_timeout_s, settings.llm_concurrency,
          reasoning_effort=settings.llm_reasoning_effort)
