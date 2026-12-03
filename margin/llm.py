"""One place to build models, so every stage gets the same reliability behaviour.

A role ("reader" or "reasoning") is an ordered list of "provider:model" specs, Gemini first.
PydanticAI's FallbackModel tries them in order and moves on when one raises an API error
(503 overloaded, 429 quota, ...). Specs whose provider key is missing are skipped silently.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Literal

from google.genai.types import HttpRetryOptions
from pydantic_ai import Agent
from pydantic_ai.exceptions import FallbackExceptionGroup, ModelAPIError, UnexpectedModelBehavior
from pydantic_ai.models import Model
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings

from .config import get_settings

PROVIDERS = ("google", "openrouter", "groq")
Role = Literal["reader", "reasoning", "fast"]
log = logging.getLogger("margin.llm")

# Errors that mean "the AI could not answer" (every model in the chain failed, timed out, or kept
# returning unusable output). Anything else is a bug and should surface as one.
AI_ERRORS = (ModelAPIError, FallbackExceptionGroup, UnexpectedModelBehavior, TimeoutError)
BUSY_MESSAGE = "The AI is busy right now, please try again in a minute."


class NoUsableModel(RuntimeError):
    pass


@dataclass(frozen=True)
class Spec:
    provider: str
    model: str


def parse_specs(text: str) -> list[Spec]:
    """'google:gemini-x, openrouter:org/model:free' -> [Spec, Spec]. Order is kept.

    Split on the FIRST colon only: OpenRouter ids can contain colons (':free').
    """
    specs = []
    for item in text.split(","):
        item = item.strip()
        if not item:
            continue
        provider, sep, model = item.partition(":")
        if not sep or not model or provider not in PROVIDERS:
            raise ValueError(f"bad model spec {item!r}: expected one of {PROVIDERS} as 'provider:model'")
        specs.append(Spec(provider, model))
    return specs


def usable_specs(text: str, api_keys: dict[str, str]) -> list[Spec]:
    """Drop (silently) specs whose provider has no API key."""
    return [s for s in parse_specs(text) if s.provider in api_keys]


def _build(spec: Spec, api_keys: dict[str, str], retry: HttpRetryOptions | None) -> Model:
    key = api_keys[spec.provider]
    # Provider SDKs are imported here so an unused provider's package is never needed.
    if spec.provider == "google":
        from pydantic_ai.models.google import GoogleModel
        from pydantic_ai.providers.google import GoogleProvider

        return GoogleModel(spec.model, provider=GoogleProvider(api_key=key, retry_options=retry))
    if spec.provider == "openrouter":
        from pydantic_ai.models.openrouter import OpenRouterModel
        from pydantic_ai.providers.openrouter import OpenRouterProvider

        return OpenRouterModel(spec.model, provider=OpenRouterProvider(api_key=key))
    from pydantic_ai.models.groq import GroqModel
    from pydantic_ai.providers.groq import GroqProvider

    return GroqModel(spec.model, provider=GroqProvider(api_key=key))


def describe_error(e: BaseException) -> str:
    """One line for the log: error class and HTTP status if there is one. No body, so no secrets, and
    the class tells quota (ModelQuotaExceededError, 429) from a bad model id (ModelHTTPError, 404)."""
    status = getattr(e, "status_code", None)
    return f"{type(e).__name__}" + (f" status={status}" if status else "")


class LoggedModel(WrapperModel):
    """Wraps one model of a chain and logs WHY it failed. FallbackModel hides that when a later model
    answers, which makes quota and a wrong model id look the same from outside."""

    def __init__(self, wrapped: Model, label: str):
        super().__init__(wrapped)
        self.spec_label = label

    async def request(self, messages, model_settings, model_request_parameters):
        try:
            return await self.wrapped.request(messages, model_settings, model_request_parameters)
        except Exception as e:
            log.warning("model %s failed: %s", self.spec_label, describe_error(e))
            raise


def _spec_text(role: Role) -> str:
    s = get_settings()
    return {"reader": s.reader_models, "reasoning": s.reasoning_models, "fast": s.fast_models}[role]


def chain_for(role: Role) -> list[Spec]:
    specs = usable_specs(_spec_text(role), get_settings().api_keys)
    if not specs:
        raise NoUsableModel(
            f"No usable model for the {role} role. Set an API key (GEMINI_API_KEY, OPENROUTER_API_KEY or "
            f"GROQ_API_KEY) that matches at least one spec in {role.upper()}_MODELS "
            f"(currently: {_spec_text(role)})."
        )
    return specs


def make_model(role: Role) -> Model:
    specs = chain_for(role)
    keys = get_settings().api_keys
    # With a chain, don't let the Google SDK retry an overloaded model for minutes (its default):
    # one attempt, then FallbackModel moves on. A lone model keeps the SDK's own retries.
    retry = HttpRetryOptions(attempts=1) if len(specs) > 1 else None
    models = [LoggedModel(_build(s, keys, retry), f"{s.provider}:{s.model}") for s in specs]
    return models[0] if len(models) == 1 else FallbackModel(*models)


def validate_models() -> None:
    """Called at startup: fail loudly if a role has nothing usable."""
    for role in ("reader", "reasoning", "fast"):
        chain_for(role)


def answered_by(result) -> str:
    """'provider:model' that actually produced an agent run's (last) response."""
    r = result.response
    name = r.model_name or "unknown"
    return f"{r.provider_name}:{name}" if r.provider_name else name


def is_google(model_label: str | None) -> bool:
    return bool(model_label) and model_label.startswith("google")


def make_agent(role: Role, output_type, instructions: str, temperature: float = 0, retries: int = 2) -> Agent:
    """Every stage builds its agent here: same chain per role, same per-request timeout.

    `request_timeout` is a deadline PER MODEL in a FallbackModel; when it passes, the request
    raises ModelRequestTimeout (a ModelAPIError), which is exactly what FallbackModel's default
    `fallback_on` catches, so a slow model is skipped just like a failing one.
    """
    s = get_settings()
    timeout = s.reader_timeout if role == "reader" else s.llm_timeout
    return Agent(make_model(role), output_type=output_type, instructions=instructions, retries=retries,
                 model_settings=ModelSettings(temperature=temperature, request_timeout=timeout))


async def run_agent(agent: Agent, prompt, stage: str):
    """Run an agent and log one timing line: stage, the model that answered, seconds."""
    t0 = time.perf_counter()
    try:
        result = await agent.run(prompt)
    except Exception as e:
        log.warning("llm stage=%s FAILED after %.1fs: %s", stage, time.perf_counter() - t0, type(e).__name__)
        raise
    log.info("llm stage=%s model=%s seconds=%.1f", stage, answered_by(result), time.perf_counter() - t0)
    return result


async def retry_once(make_call, restore=None, delay: float = 2.0):
    """Await make_call(); if the whole chain failed, wait `delay` s and try once more.

    `restore` (optional) undoes partial changes before the retry and before giving up, so a failed
    attempt leaves no half-applied state. Raises the last AI error; callers show BUSY_MESSAGE.
    """
    for attempt in (1, 2):
        try:
            return await make_call()
        except AI_ERRORS as e:
            log.warning("AI call failed (attempt %d/2): %r", attempt, e)
            if restore:
                restore()
            if attempt == 2:
                raise
            await asyncio.sleep(delay)
