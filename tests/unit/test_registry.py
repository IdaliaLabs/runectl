"""Every model registry row must be internally consistent. No specific prices are asserted."""

from __future__ import annotations

from typing import get_args

import pytest

from runectl.providers.registry import (
    COMPAT_PROVIDERS,
    MODEL_REGISTRY,
    ProviderName,
    UnknownModelError,
    cheapest_model_for,
    resolve,
)

_PROVIDERS = get_args(ProviderName)


@pytest.mark.parametrize("model_id", sorted(MODEL_REGISTRY))
def test_every_row_is_coherent(model_id: str) -> None:
    model = MODEL_REGISTRY[model_id]

    # A key/id mismatch would send the wrong model id while the trace records the right one.
    assert model.id == model_id
    assert model.provider in _PROVIDERS

    assert model.price_in > 0, "a free model is a typo, not a deal"
    assert model.price_out > 0
    assert model.context_window > 0
    assert 0 < model.cache_read_multiplier <= 1, "a cache read never costs more than a fresh one"

    # Thinking fields are only meaningful when the model can think.
    if model.supports_thinking:
        assert model.thinking_style != "none"
        assert model.max_thinking_level != "off"
    else:
        assert model.thinking_style == "none"
        assert model.max_thinking_level == "off"
        # A model that never thinks keeps the default.
        assert model.thinking_off_supported


@pytest.mark.parametrize("provider", [p for p in _PROVIDERS if p not in COMPAT_PROVIDERS])
def test_every_provider_has_a_utility_model(provider: str) -> None:
    """`cheapest_model_for` is the default utility model, so every provider needs rows."""
    model = cheapest_model_for(provider)  # type: ignore[arg-type]
    assert model.provider == provider
    # A retired model is never handed out as a default.
    assert not model.retired
    assert model is min(
        (m for m in MODEL_REGISTRY.values() if m.provider == provider and not m.retired),
        key=lambda m: m.price_in + m.price_out,
    )


def test_unknown_model_is_an_error_not_a_guess() -> None:
    with pytest.raises(UnknownModelError):
        resolve("claude-sonnet-5-turbo-ultra")


# Probed with live calls, one per model per level, with a function tool attached.
_OPENAI_LIVE = {
    # model: (max usable level with tools, can be told not to think, usable at all)
    "gpt-5-nano": ("high", False, True),
    "gpt-5-mini": ("high", False, True),
    "gpt-5": ("high", False, True),
    "gpt-5.1": ("high", True, True),
    "gpt-5.2": ("xhigh", True, True),
    "gpt-5.4": ("off", True, True),
    "gpt-5.4-mini": ("off", True, True),
    "gpt-5.4-nano": ("off", True, True),
    "gpt-5.5": ("off", True, True),
    "gpt-5.6-luna": ("off", True, True),
    "gpt-5.6-terra": ("off", True, True),
    "gpt-5.6-sol": ("off", True, True),
    "gpt-6-astra": ("off", True, True),
}


def test_openai_rows_match_what_the_live_api_accepts() -> None:
    """Every OpenAI row's thinking claim matches the probed values."""
    for model_id, (max_level, off_ok, usable) in _OPENAI_LIVE.items():
        model = MODEL_REGISTRY[model_id]
        assert model.max_thinking_level == max_level, model_id
        assert model.thinking_off_supported == off_ok, model_id
        assert model.retired is not usable, model_id
        assert model.supports_thinking == (max_level != "off"), model_id


def test_no_openai_row_claims_a_level_the_api_rejects() -> None:
    for model in MODEL_REGISTRY.values():
        if model.provider == "openai":
            assert model.max_thinking_level != "max", model.id


def test_every_retired_row_says_why() -> None:
    retired = [m for m in MODEL_REGISTRY.values() if m.retired]
    assert len(retired) >= 3
    for model in retired:
        assert model.retired_reason.strip(), model.id
    # and the flag is exactly the presence of a reason
    for model in MODEL_REGISTRY.values():
        assert model.retired == bool(model.retired_reason), model.id
