"""Model registry: provider, price and capability metadata for every supported model.

Prices and availability change often and feed every cost figure; recheck a block against its
source URL before relying on it.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

ProviderName = Literal["anthropic", "openai", "google", "local", "openrouter"]

# OpenAI-compatible endpoints: any model id under the prefix is accepted, with no registry row.
COMPAT_PROVIDERS: tuple[ProviderName, ...] = ("local", "openrouter")

# The thinking levels shared by all providers, ordered low to high so a clamp can compare indexes.
ThinkingLevel = Literal["off", "low", "medium", "high", "xhigh", "max"]
THINKING_LEVELS: tuple[ThinkingLevel, ...] = ("off", "low", "medium", "high", "xhigh", "max")

# What a model that cannot stop thinking is asked for instead of "off".
MIN_REAL_THINKING_LEVEL: ThinkingLevel = "low"

# How a provider's API expresses a thinking level. "none" means no thinking support.
ThinkingStyle = Literal["anthropic_adaptive", "openai_effort", "google_budget", "none"]


class ModelInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    provider: ProviderName
    context_window: int
    supports_prompt_cache: bool
    price_in: float  # USD per 1M input tokens
    price_out: float  # USD per 1M output tokens
    # False when the prices above are placeholders, so a $0 cost is not a real figure.
    price_known: bool = True
    supports_images: bool = True

    # Price of a cached input token as a fraction of `price_in`.
    cache_read_multiplier: float = 0.10

    # Input size (cached included) above which the whole request is billed at the multiplied rate;
    # 0 means one flat rate.
    long_prompt_over: int = 0
    long_in_multiplier: float = 1.0
    long_out_multiplier: float = 1.0

    # `thinking_style` selects how an adapter maps `ThinkingLevel`; "none" without thinking support.
    supports_thinking: bool = False
    thinking_style: ThinkingStyle = "none"
    # Requests above this level are clamped down and the clamp is recorded in the trace.
    max_thinking_level: ThinkingLevel = "off"
    # False for a model that thinks by default or always.
    thinking_off_supported: bool = True

    # Why runectl cannot use this model, or "". Such models stay registered so they give a named error,
    # and are excluded from `cheapest_model_for`.
    retired_reason: str = ""

    @property
    def retired(self) -> bool:
        return bool(self.retired_reason)


MODEL_REGISTRY: dict[str, ModelInfo] = {
    # ---------------------------------------------------------------- anthropic
    # https://platform.claude.com/docs (model, pricing and thinking pages).
    # The 4.6 generation has no `xhigh` effort level. The 5.2/5.5/5.6 rows are not verified by a live
    # call; Haiku 5.5 costs five times as much once a prompt passes 100K tokens.
    "claude-fable-5-2": ModelInfo(
        id="claude-fable-5-2", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=8.0, price_out=40.0,
        cache_read_multiplier=0.025,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="max",
        thinking_off_supported=False,
    ),
    "claude-opus-5-6": ModelInfo(
        id="claude-opus-5-6", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=4.0, price_out=20.0,
        cache_read_multiplier=0.05,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="max",
        thinking_off_supported=False,
    ),
    "claude-opus-5-5": ModelInfo(
        id="claude-opus-5-5", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=4.0, price_out=20.0,
        cache_read_multiplier=0.05,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="max",
        thinking_off_supported=False,
    ),
    "claude-sonnet-5-6": ModelInfo(
        id="claude-sonnet-5-6", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=2.0, price_out=10.0,
        cache_read_multiplier=0.05,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="max",
        thinking_off_supported=False,
    ),
    "claude-sonnet-5-5": ModelInfo(
        id="claude-sonnet-5-5", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=2.0, price_out=10.0,
        cache_read_multiplier=0.05,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="max",
        thinking_off_supported=False,
    ),
    "claude-haiku-5-5": ModelInfo(
        id="claude-haiku-5-5", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=0.10, price_out=0.50,
        cache_read_multiplier=0.10,
        long_prompt_over=100_000, long_in_multiplier=5.0, long_out_multiplier=5.0,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="max",
        thinking_off_supported=False,
    ),
    "claude-fable-5-1": ModelInfo(
        id="claude-fable-5-1", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=10.0, price_out=50.0, cache_read_multiplier=0.025,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="max",
        thinking_off_supported=False,
    ),
    "claude-fable-5": ModelInfo(
        id="claude-fable-5", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=10.0, price_out=50.0,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="max",
        thinking_off_supported=False,
    ),
    "claude-opus-5": ModelInfo(
        id="claude-opus-5", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=5.0, price_out=25.0,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="max",
        thinking_off_supported=False,
    ),
    "claude-opus-4-8": ModelInfo(
        id="claude-opus-4-8", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=5.0, price_out=25.0,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="max",
    ),
    "claude-opus-4-7": ModelInfo(
        id="claude-opus-4-7", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=5.0, price_out=25.0,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="max",
    ),
    "claude-opus-4-6": ModelInfo(
        id="claude-opus-4-6", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=5.0, price_out=25.0,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="high",
    ),
    "claude-sonnet-5": ModelInfo(
        id="claude-sonnet-5", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=2.0, price_out=10.0,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="max",
        thinking_off_supported=False,
    ),
    "claude-sonnet-4-6": ModelInfo(
        id="claude-sonnet-4-6", provider="anthropic", context_window=1_000_000,
        supports_prompt_cache=True, price_in=3.0, price_out=15.0,
        supports_thinking=True, thinking_style="anthropic_adaptive", max_thinking_level="high",
    ),
    "claude-haiku-4-5": ModelInfo(
        id="claude-haiku-4-5", provider="anthropic", context_window=200_000,
        supports_prompt_cache=True, price_in=1.0, price_out=5.0,
        supports_thinking=False, thinking_style="none", max_thinking_level="off",
    ),
    # ------------------------------------------------------------------- openai
    # https://developers.openai.com/api/docs/pricing and the per-model pages.
    # Thinking levels were probed with live calls: no model accepts `max`, and the original `gpt-5`
    # family and `gpt-6-astra` refuse effort "none". The `-pro` tiers are omitted as too expensive for
    # an agent loop. The newest flagship rows are unprobed, so they are capped at "high" and treated as
    # unable to turn thinking off.
    # Context windows are the documented totals (display only).
    "gpt-6.3-astra": ModelInfo(
        id="gpt-6.3-astra", provider="openai", context_window=1_050_000,
        supports_prompt_cache=True, price_in=8.0, price_out=40.0, cache_read_multiplier=0.05,
        long_prompt_over=272_000, long_in_multiplier=2.0, long_out_multiplier=1.5,
        supports_thinking=True, thinking_style="openai_effort", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gpt-6.2-sol": ModelInfo(
        id="gpt-6.2-sol", provider="openai", context_window=1_050_000,
        supports_prompt_cache=True, price_in=2.0, price_out=10.0, cache_read_multiplier=0.05,
        long_prompt_over=272_000, long_in_multiplier=2.0, long_out_multiplier=1.5,
        supports_thinking=True, thinking_style="openai_effort", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gpt-6.1-terra": ModelInfo(
        id="gpt-6.1-terra", provider="openai", context_window=1_050_000,
        supports_prompt_cache=True, price_in=1.0, price_out=5.0, cache_read_multiplier=0.05,
        long_prompt_over=272_000, long_in_multiplier=2.0, long_out_multiplier=1.5,
        supports_thinking=True, thinking_style="openai_effort", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gpt-6-luna": ModelInfo(
        id="gpt-6-luna", provider="openai", context_window=1_050_000,
        supports_prompt_cache=True, price_in=0.10, price_out=0.50, cache_read_multiplier=0.10,
        long_prompt_over=272_000, long_in_multiplier=2.0, long_out_multiplier=1.5,
        supports_thinking=True, thinking_style="openai_effort", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gpt-6-astra": ModelInfo(
        id="gpt-6-astra", provider="openai", context_window=1_050_000,
        supports_prompt_cache=True, price_in=10.0, price_out=50.0,
        supports_thinking=False, thinking_style="none", max_thinking_level="off",
        retired_reason="",
    ),
    "gpt-5.6-sol": ModelInfo(
        id="gpt-5.6-sol", provider="openai", context_window=1_050_000,
        supports_prompt_cache=True, price_in=4.0, price_out=20.0,
        supports_thinking=False, thinking_style="none", max_thinking_level="off",
        retired_reason="",
    ),
    "gpt-5.6-terra": ModelInfo(
        id="gpt-5.6-terra", provider="openai", context_window=1_050_000,
        supports_prompt_cache=True, price_in=2.0, price_out=12.0,
        supports_thinking=False, thinking_style="none", max_thinking_level="off",
        retired_reason="",
    ),
    "gpt-5.6-luna": ModelInfo(
        id="gpt-5.6-luna", provider="openai", context_window=1_050_000,
        supports_prompt_cache=True, price_in=0.20, price_out=1.20,
        supports_thinking=False, thinking_style="none", max_thinking_level="off",
        retired_reason="",
    ),
    "gpt-5.5": ModelInfo(
        id="gpt-5.5", provider="openai", context_window=272_000,
        supports_prompt_cache=True, price_in=5.0, price_out=30.0,
        supports_thinking=False, thinking_style="none", max_thinking_level="off",
    ),
    "gpt-5.4": ModelInfo(
        id="gpt-5.4", provider="openai", context_window=272_000,
        supports_prompt_cache=True, price_in=2.50, price_out=15.0,
        supports_thinking=False, thinking_style="none", max_thinking_level="off",
    ),
    "gpt-5.4-mini": ModelInfo(
        id="gpt-5.4-mini", provider="openai", context_window=400_000,
        supports_prompt_cache=True, price_in=0.75, price_out=4.50,
        supports_thinking=False, thinking_style="none", max_thinking_level="off",
    ),
    "gpt-5.4-nano": ModelInfo(
        id="gpt-5.4-nano", provider="openai", context_window=400_000,
        supports_prompt_cache=True, price_in=0.20, price_out=1.25,
        supports_thinking=False, thinking_style="none", max_thinking_level="off",
    ),
    "gpt-5.2": ModelInfo(
        id="gpt-5.2", provider="openai", context_window=400_000,
        supports_prompt_cache=True, price_in=1.75, price_out=14.0,
        supports_thinking=True, thinking_style="openai_effort", max_thinking_level="xhigh",
    ),
    "gpt-5.1": ModelInfo(
        id="gpt-5.1", provider="openai", context_window=400_000,
        supports_prompt_cache=True, price_in=1.25, price_out=10.0,
        supports_thinking=True, thinking_style="openai_effort", max_thinking_level="high",
    ),
    "gpt-5": ModelInfo(
        id="gpt-5", provider="openai", context_window=400_000,
        supports_prompt_cache=True, price_in=1.25, price_out=10.0,
        supports_thinking=True, thinking_style="openai_effort", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gpt-5-mini": ModelInfo(
        id="gpt-5-mini", provider="openai", context_window=400_000,
        supports_prompt_cache=True, price_in=0.25, price_out=2.0,
        supports_thinking=True, thinking_style="openai_effort", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gpt-5-nano": ModelInfo(
        id="gpt-5-nano", provider="openai", context_window=400_000,
        supports_prompt_cache=True, price_in=0.05, price_out=0.40,
        supports_thinking=True, thinking_style="openai_effort", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    # The 4.x families are not reasoning models and bill cached input at 0.25x (4.1) and 0.50x (4o).
    "gpt-4.1": ModelInfo(
        id="gpt-4.1", provider="openai", context_window=1_047_576,
        supports_prompt_cache=True, price_in=2.0, price_out=8.0,
        cache_read_multiplier=0.25,
    ),
    "gpt-4.1-mini": ModelInfo(
        id="gpt-4.1-mini", provider="openai", context_window=1_047_576,
        supports_prompt_cache=True, price_in=0.40, price_out=1.60,
        cache_read_multiplier=0.25,
    ),
    "gpt-4.1-nano": ModelInfo(
        id="gpt-4.1-nano", provider="openai", context_window=1_047_576,
        supports_prompt_cache=True, price_in=0.10, price_out=0.40,
        cache_read_multiplier=0.25,
    ),
    "gpt-4o": ModelInfo(
        id="gpt-4o", provider="openai", context_window=128_000,
        supports_prompt_cache=True, price_in=2.50, price_out=10.0,
        cache_read_multiplier=0.50,
    ),
    "gpt-4o-mini": ModelInfo(
        id="gpt-4o-mini", provider="openai", context_window=128_000,
        supports_prompt_cache=True, price_in=0.15, price_out=0.60,
        cache_read_multiplier=0.50,
    ),
    # ------------------------------------------------------------------- google
    # https://ai.google.dev/gemini-api/docs/pricing and /thinking.
    # Thinking is on by default except on `gemini-2.5-flash-lite`. Every row is capped at "high".
    # The Gemini 4 rows are not verified by a live call. Google's announced 1.25x cache-write price for
    # them is not reported by the adapter, so their cost figures can read low.
    "gemini-4-carbon": ModelInfo(
        id="gemini-4-carbon", provider="google", context_window=1_000_000,
        supports_prompt_cache=True, price_in=4.0, price_out=20.0, cache_read_multiplier=0.05,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gemini-4-neon": ModelInfo(
        id="gemini-4-neon", provider="google", context_window=1_000_000,
        supports_prompt_cache=True, price_in=3.0, price_out=15.0, cache_read_multiplier=0.05,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gemini-4-hydrogen": ModelInfo(
        id="gemini-4-hydrogen", provider="google", context_window=1_000_000,
        supports_prompt_cache=True, price_in=1.50, price_out=7.50, cache_read_multiplier=0.05,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gemini-helium": ModelInfo(
        id="gemini-helium", provider="google", context_window=1_000_000,
        supports_prompt_cache=True, price_in=1.50, price_out=7.50, cache_read_multiplier=0.05,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gemini-3.1-pro-preview": ModelInfo(
        id="gemini-3.1-pro-preview", provider="google", context_window=1_000_000,
        supports_prompt_cache=True, price_in=2.0, price_out=12.0,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    # Standard list price, not a promotional rate.
    "gemini-3.8-flash": ModelInfo(
        id="gemini-3.8-flash", provider="google", context_window=1_000_000,
        supports_prompt_cache=True, price_in=1.50, price_out=7.50,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gemini-3.7-flash": ModelInfo(
        id="gemini-3.7-flash", provider="google", context_window=1_000_000,
        supports_prompt_cache=True, price_in=1.50, price_out=7.50,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gemini-3.6-flash": ModelInfo(
        id="gemini-3.6-flash", provider="google", context_window=1_000_000,
        supports_prompt_cache=True, price_in=1.50, price_out=7.50,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gemini-3.5-flash": ModelInfo(
        id="gemini-3.5-flash", provider="google", context_window=1_000_000,
        supports_prompt_cache=True, price_in=1.50, price_out=9.0,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gemini-3.5-flash-lite": ModelInfo(
        id="gemini-3.5-flash-lite", provider="google", context_window=1_000_000,
        supports_prompt_cache=True, price_in=0.30, price_out=2.50,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gemini-3.1-flash-lite": ModelInfo(
        id="gemini-3.1-flash-lite", provider="google", context_window=1_000_000,
        supports_prompt_cache=True, price_in=0.25, price_out=1.50,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        thinking_off_supported=False,
    ),
    "gemini-2.5-pro": ModelInfo(
        id="gemini-2.5-pro", provider="google", context_window=1_000_000,
        supports_prompt_cache=True, price_in=1.25, price_out=10.0,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        thinking_off_supported=False,
        retired_reason="closed to new accounts (404)",
    ),
    "gemini-2.5-flash": ModelInfo(
        id="gemini-2.5-flash", provider="google", context_window=1_000_000,
        supports_prompt_cache=False, price_in=0.30, price_out=2.50,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        thinking_off_supported=False,
        retired_reason="closed to new accounts (404)",
    ),
    "gemini-2.5-flash-lite": ModelInfo(
        id="gemini-2.5-flash-lite", provider="google", context_window=1_000_000,
        supports_prompt_cache=False, price_in=0.10, price_out=0.40,
        supports_thinking=True, thinking_style="google_budget", max_thinking_level="high",
        retired_reason="closed to new accounts (404)",
    ),
}


class UnknownModelError(Exception):
    pass


def resolve(model_id: str) -> ModelInfo:
    info = MODEL_REGISTRY.get(model_id)
    if info is None:
        prefix, _, name = model_id.partition("/")
        for provider in COMPAT_PROVIDERS:
            if prefix == provider and name:
                return ModelInfo(
                    id=model_id,
                    provider=provider,
                    context_window=0,  # unknown
                    supports_prompt_cache=False,
                    price_in=0.0,
                    price_out=0.0,
                    price_known=provider == "local",
                )
        raise UnknownModelError(
            f"unknown model {model_id!r}: not in the model registry. Only local/<model> and "
            "openrouter/<vendor>/<model> are accepted without a registry row."
        )
    return info


def cheapest_model_for(provider: ProviderName) -> ModelInfo:
    """Default --utility-model: the cheapest model of the same provider as --model."""
    candidates = [
        m for m in MODEL_REGISTRY.values() if m.provider == provider and not m.retired
    ]
    if not candidates:
        raise UnknownModelError(f"no registered models for provider {provider!r}")
    return min(candidates, key=lambda m: m.price_in + m.price_out)


def resolve_thinking_level(model: ModelInfo, requested: ThinkingLevel) -> tuple[ThinkingLevel, bool]:
    """Resolve a requested thinking level to ``(resolved_level, was_clamped)``.

    Clamps down to the model's ceiling ("off" without thinking support), and up from "off" for a
    model that cannot stop thinking. "disabled" is not sent to Anthropic: it can make these models
    write tool calls into visible text.
    """
    if requested == "off":
        if model.supports_thinking and not model.thinking_off_supported:
            return MIN_REAL_THINKING_LEVEL, True
        return "off", False
    if not model.supports_thinking:
        return "off", True
    if THINKING_LEVELS.index(requested) > THINKING_LEVELS.index(model.max_thinking_level):
        return model.max_thinking_level, True
    return requested, False
