"""Cost ledger: every LLM call, utility calls included, is recorded here."""

from __future__ import annotations

from dataclasses import dataclass, field

from runectl.providers.registry import ModelInfo

# Cost of a cache write relative to `price_in`. Cache read rates vary by model, see
# `ModelInfo.cache_read_multiplier`.
CACHE_WRITE_MULTIPLIER = 1.25


@dataclass
class CostEntry:
    model_id: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass
class CostLedger:
    """Records and prices every LLM call, including cache reads and writes."""

    entries: list[CostEntry] = field(default_factory=list)
    _total_usd: float = 0.0

    def record(
        self,
        model: ModelInfo,
        *,
        input_tokens: int,
        output_tokens: int,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
        charged_usd: float | None = None,
    ) -> float:
        per_million = 1_000_000
        price_in, price_out = model.price_in, model.price_out
        prompt_tokens = input_tokens + cache_read_tokens + cache_write_tokens
        if model.long_prompt_over and prompt_tokens > model.long_prompt_over:
            price_in *= model.long_in_multiplier
            price_out *= model.long_out_multiplier
        cost = (
            (input_tokens / per_million) * price_in
            + (cache_write_tokens / per_million) * price_in * CACHE_WRITE_MULTIPLIER
            + (cache_read_tokens / per_million) * price_in * model.cache_read_multiplier
            + (output_tokens / per_million) * price_out
        )
        if charged_usd is not None:
            cost = charged_usd
        self.entries.append(
            CostEntry(
                model_id=model.id,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost,
                cache_read_tokens=cache_read_tokens,
                cache_write_tokens=cache_write_tokens,
            )
        )
        self._total_usd += cost
        return cost

    @property
    def total_usd(self) -> float:
        return self._total_usd
