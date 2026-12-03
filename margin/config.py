"""Settings read from environment variables (and a git-ignored .env file)."""

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

# Ordered "provider:model" lists; later entries are fallbacks, tried in order when the one before
# errors (503, 429, ...). Gemini is used only for the image task (reading the photo: it returns
# the bounding boxes used to circle a line). Text roles run on Groq first (fast), OpenRouter second.
DEFAULT_READER_MODELS = (
    "google:gemini-3.8-flash,google:gemini-3.1-flash-lite,"
    "openrouter:google/gemma-4-31b-it:free"
)
DEFAULT_REASONING_MODELS = "groq:openai/gpt-oss-120b,openrouter:nvidia/nemotron-3-ultra-550b-a55b:free"
# Quick, cheap judgements (interpret, leak guard, diagnose, transfer judge).
DEFAULT_FAST_MODELS = "groq:openai/gpt-oss-20b,openrouter:nvidia/nemotron-3.5-lightning:free"


def _flag(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    api_keys: dict[str, str] = field(default_factory=dict)  # provider -> key, only those that are set
    reader_models: str = DEFAULT_READER_MODELS
    reasoning_models: str = DEFAULT_REASONING_MODELS
    fast_models: str = DEFAULT_FAST_MODELS
    reader_timeout: float = 40.0  # seconds per request to one model, then FallbackModel moves on
    llm_timeout: float = 25.0
    reader_crop_pass: bool = True


def get_settings() -> Settings:
    keys = {
        "google": os.getenv("GEMINI_API_KEY"),
        "openrouter": os.getenv("OPENROUTER_API_KEY"),
        "groq": os.getenv("GROQ_API_KEY"),
    }
    return Settings(
        api_keys={p: k for p, k in keys.items() if k},
        reader_models=os.getenv("READER_MODELS") or DEFAULT_READER_MODELS,
        reasoning_models=os.getenv("REASONING_MODELS") or DEFAULT_REASONING_MODELS,
        fast_models=os.getenv("FAST_MODELS") or DEFAULT_FAST_MODELS,
        reader_timeout=float(os.getenv("READER_TIMEOUT", "40")),
        llm_timeout=float(os.getenv("LLM_TIMEOUT", "25")),
        reader_crop_pass=_flag("READER_CROP_PASS", True),
    )
