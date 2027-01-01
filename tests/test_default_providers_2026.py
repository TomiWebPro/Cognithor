"""The seeded providers ship 2026-era mainstream models, not 2024 leftovers."""

from endpoint.database import DEFAULT_PROVIDERS


def _provider(name: str):
    return next(p for p in DEFAULT_PROVIDERS if p.name == name)


def test_default_openai_models_are_chat_models() -> None:
    models = _provider("openai").models
    assert set(models) == {"gpt-6.1-terra", "gpt-5.4-mini"}
    assert all(key == value for key, value in models.items())
    assert not any("embedding" in m for m in models)


def test_default_openrouter_models_cover_major_vendors() -> None:
    models = set(_provider("openrouter").models)
    assert {
        "anthropic/claude-opus-5.6",
        "anthropic/claude-sonnet-5.6",
        "anthropic/claude-haiku-5.5",
        "openai/gpt-6.1-terra",
        "google/gemini-4-neon",
        "deepseek/deepseek-v4.1-flash-1214",
    } <= models


def test_default_ollama_models_are_current_local_models() -> None:
    assert set(_provider("ollama").models) == {"llama4", "qwen3"}


def test_default_anthropic_models_omit_temperature() -> None:
    anthropic = _provider("anthropic")
    assert set(anthropic.models) == {
        "claude-opus-5-6",
        "claude-sonnet-5-6",
        "claude-haiku-5-5",
    }
    for model in anthropic.models:
        assert anthropic.model_pricing[model]["temperature"] is False
