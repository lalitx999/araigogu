"""Multi-provider wrapper around Groq, DeepSeek, Gemini and OpenAI (all via their OpenAI-compatible APIs).

Each call walks an ordered list of providers and moves to the next one when a provider errors, times out
or returns nothing. The whole walk has a time budget that is shorter than the web app's own HTTP timeout,
so the web app never gives up on a request this service is still paying for.

Returns None (never raises) when every provider failed or none is configured.
"""
import asyncio
import logging
import time
from dataclasses import dataclass

from openai import AsyncOpenAI

from .config import Settings

log = logging.getLogger("ai-service.llm")

TEXT_ORDER = ("groq", "deepseek", "gemini", "openai")  # fast/cheap first
VISION_ORDER = ("gemini", "openai")  # only these accept image input
MIN_ATTEMPT_SECONDS = 2.0  # not worth starting a call with less time than this left

BASE_URLS = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "groq": "https://api.groq.com/openai/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "openai": None,
}


@dataclass(frozen=True)
class Completion:
    content: str | None  # None when every provider failed
    provider: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass(frozen=True)
class Provider:
    name: str
    client: object  # AsyncOpenAI, or a stand-in with the same .chat.completions.create in tests
    default_model: str


def build_providers(settings: Settings) -> dict[str, Provider]:
    configured = {
        "gemini": (settings.gemini_api_key, settings.gemini_model or "gemini-2.5-flash"),
        "groq": (settings.groq_api_key, settings.groq_model or "llama-3.3-70b-versatile"),
        "deepseek": (settings.deepseek_api_key, settings.deepseek_model or "deepseek-chat"),
        "openai": (settings.openai_api_key, settings.openai_model or "gpt-4o-mini"),
    }
    providers = {}
    for name, (key, model) in configured.items():
        if not key:
            continue
        # max_retries=0: the SDK would otherwise retry twice on its own, tripling the worst-case wait.
        # Falling over to the next provider is the retry.
        client = AsyncOpenAI(api_key=key, base_url=BASE_URLS[name], max_retries=0,
                             timeout=settings.attempt_timeout)
        providers[name] = Provider(name, client, model)
    return providers


class LLM:
    def __init__(self, settings: Settings, providers: dict[str, Provider] | None = None):
        self.settings = settings
        self.providers = build_providers(settings) if providers is None else providers
        self._sem = asyncio.Semaphore(settings.max_concurrency)

    @property
    def available(self) -> bool:
        return bool(self.providers)

    def plan(self, provider: str = "", custom_model: str = "", has_images: bool = False) -> list[tuple[Provider, str]]:
        """Ordered (provider, model) attempts. The caller's model name only applies to the provider it named."""
        provider = (provider or "").lower().strip()
        order = VISION_ORDER if has_images else TEXT_ORDER
        names = [provider] if provider in order else []
        names += [n for n in order if n != provider]
        attempts = []
        for name in names:
            p = self.providers.get(name)
            if p is None:
                continue
            model = custom_model if (name == provider and custom_model) else p.default_model
            if has_images and name == "gemini" and "gemini" not in model:
                model = p.default_model
            attempts.append((p, model))
        return attempts

    async def complete(self, messages: list[dict], **kwargs) -> str | None:
        return (await self.complete_chat(messages, **kwargs)).content

    async def complete_chat(
        self,
        messages: list[dict],
        *,
        provider: str = "groq",
        custom_model: str = "",
        has_images: bool = False,
        temperature: float = 0.3,
        json_mode: bool = False,
        max_tokens: int | None = None,
        budget: float | None = None,
    ) -> Completion:
        attempts = self.plan(provider, custom_model, has_images)
        if not attempts:
            return Completion(None, provider or "none", custom_model or "none")

        deadline = time.monotonic() + (budget if budget is not None else self.settings.chat_budget)
        failures = []
        last = ("none", "none")
        for p, model in attempts:
            kwargs: dict = {"model": model, "messages": messages, "temperature": temperature}
            if json_mode:
                kwargs["response_format"] = {"type": "json_object"}
            if max_tokens:
                kwargs["max_tokens"] = max_tokens
            async with self._sem:  # time spent queueing here counts against the budget
                remaining = deadline - time.monotonic()
                if remaining < MIN_ATTEMPT_SECONDS:
                    failures.append(f"{p.name}: skipped, budget used up")
                    break
                last = (p.name, model)
                try:
                    timeout = min(self.settings.attempt_timeout, remaining)
                    # the SDK timeout covers each socket phase; wait_for is the hard wall-clock cap
                    resp = await asyncio.wait_for(p.client.chat.completions.create(**kwargs, timeout=timeout),
                                                  timeout=timeout)
                    content = resp.choices[0].message.content
                    usage = getattr(resp, "usage", None)
                except Exception as e:  # any failure means: try the next provider
                    failures.append(f"{p.name}/{model}: {type(e).__name__}: {e}"[:300])
                    log.warning("LLM attempt failed provider=%s model=%s error=%s", p.name, model, type(e).__name__)
                    continue
            if isinstance(content, str) and content.strip():
                if failures:
                    log.info("LLM fell back to provider=%s after: %s", p.name, " | ".join(failures))
                return Completion(content, p.name, model,
                                  prompt_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
                                  completion_tokens=int(getattr(usage, "completion_tokens", 0) or 0))
            failures.append(f"{p.name}/{model}: empty reply")

        log.error("LLM all providers failed: %s", " | ".join(failures))
        return Completion(None, last[0], last[1])
