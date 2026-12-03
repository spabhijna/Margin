import pytest

from margin import llm
from margin.config import Settings
from margin.llm import NoUsableModel, Spec, is_google, parse_specs, usable_specs


def test_parse_keeps_order_and_splits_on_first_colon_only():
    specs = parse_specs("google:gemini-a, openrouter:org/model:free ,groq:llama-x")
    assert specs == [Spec("google", "gemini-a"), Spec("openrouter", "org/model:free"), Spec("groq", "llama-x")]


def test_parse_ignores_empty_items_and_rejects_bad_specs():
    assert parse_specs("google:a,,") == [Spec("google", "a")]
    for bad in ("gemini-a", "google:", "mystery:model"):
        with pytest.raises(ValueError):
            parse_specs(bad)


def test_specs_without_key_are_skipped_silently_order_kept():
    text = "google:a,openrouter:b,groq:c,google:d"
    assert usable_specs(text, {"google": "k", "groq": "k"}) == [Spec("google", "a"), Spec("groq", "c"), Spec("google", "d")]
    assert usable_specs(text, {}) == []


def _settings(monkeypatch, keys, reader="google:a,openrouter:b", reasoning="google:c", fast="google:e"):
    monkeypatch.setattr(llm, "get_settings", lambda: Settings(api_keys=keys, reader_models=reader, reasoning_models=reasoning, fast_models=fast))


def test_no_usable_model_is_a_clear_error(monkeypatch):
    _settings(monkeypatch, {"groq": "k"})
    with pytest.raises(NoUsableModel, match="READER_MODELS"):
        llm.chain_for("reader")
    with pytest.raises(NoUsableModel):
        llm.validate_models()


def test_validate_ok_when_each_role_has_a_model(monkeypatch):
    _settings(monkeypatch, {"google": "k"})
    llm.validate_models()
    assert [s.model for s in llm.chain_for("reader")] == ["a"]  # openrouter spec skipped


def test_make_model_chain_order_and_single(monkeypatch):
    _settings(monkeypatch, {"google": "k", "openrouter": "k"}, reader="google:gemini-a,openrouter:org/m:free")
    m = llm.make_model("reader")
    assert [x.model_name for x in m.models] == ["gemini-a", "org/m:free"]
    single = llm.make_model("reasoning")  # one usable spec -> plain model, no FallbackModel
    assert single.model_name == "c" and not hasattr(single, "models")


def test_is_google():
    assert is_google("google-gla:gemini-x") and is_google("google:gemini-x")
    assert not is_google("openrouter:x") and not is_google(None)


def test_fast_role_exists_and_validates(monkeypatch):
    from margin.config import Settings
    monkeypatch.setattr(llm, "get_settings", lambda: Settings(
        api_keys={"google": "k"}, reader_models="google:a", reasoning_models="google:b", fast_models="google:c,openrouter:d"))
    llm.validate_models()
    assert [s.model for s in llm.chain_for("fast")] == ["c"]
    monkeypatch.setattr(llm, "get_settings", lambda: Settings(
        api_keys={"google": "k"}, reader_models="google:a", reasoning_models="google:b", fast_models="groq:x"))
    with pytest.raises(NoUsableModel, match="FAST_MODELS"):
        llm.validate_models()


def test_agents_get_a_per_request_timeout(monkeypatch):
    from margin.config import Settings
    monkeypatch.setattr(llm, "get_settings", lambda: Settings(
        api_keys={"google": "k"}, reader_models="google:a", reasoning_models="google:b", fast_models="google:c",
        reader_timeout=11, llm_timeout=7))
    assert llm.make_agent("reader", str, "x").model_settings["request_timeout"] == 11
    assert llm.make_agent("fast", str, "x").model_settings["request_timeout"] == 7


async def test_retry_once_restores_between_attempts(monkeypatch):
    from pydantic_ai.exceptions import UnexpectedModelBehavior

    async def no_sleep(_):
        pass

    monkeypatch.setattr(llm.asyncio, "sleep", no_sleep)
    calls, restored = [], []

    async def call():
        calls.append(1)
        raise UnexpectedModelBehavior("x")

    with pytest.raises(UnexpectedModelBehavior):
        await llm.retry_once(call, restore=lambda: restored.append(1))
    assert len(calls) == 2 and len(restored) == 2

    async def bug():
        raise KeyError("bug")  # not an AI error: no retry, surfaces as is

    with pytest.raises(KeyError):
        await llm.retry_once(bug)


def test_timeout_is_covered_by_fallback_default():
    from pydantic_ai.exceptions import ModelAPIError, ModelRequestTimeout
    assert issubclass(ModelRequestTimeout, ModelAPIError)  # FallbackModel's default fallback_on


async def test_failed_model_in_a_chain_is_logged_with_class_and_status(caplog):
    from pydantic_ai import Agent
    from pydantic_ai.exceptions import ModelHTTPError
    from pydantic_ai.models.fallback import FallbackModel
    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai.models.test import TestModel

    def quota(messages, info):
        raise ModelHTTPError(429, "gemini-pro", {"error": "SECRET-BODY quota exceeded"})

    chain = FallbackModel(llm.LoggedModel(FunctionModel(quota), "google:gemini-pro"),
                          llm.LoggedModel(TestModel(custom_output_text="ok"), "openrouter:backup"))
    with caplog.at_level("WARNING", logger="margin.llm"):
        result = await Agent(chain).run("hi")
    assert result.output == "ok"  # the fallback still answers
    lines = [r.getMessage() for r in caplog.records if "failed" in r.getMessage()]
    assert lines == ["model google:gemini-pro failed: ModelHTTPError status=429"]
    assert "SECRET" not in caplog.text and "backup" not in caplog.text
