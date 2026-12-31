"""How the registry is offered in a dropdown, in one place.

The launcher, the bench screen and the config screen each need the same list and
were each building it differently. With 37 models that stopped being a cosmetic
difference:

- **Price belongs in the label.** Choosing a model during a competition is
  mostly a budget decision, and an id alone does not carry one. Sending someone
  to `m` to look up a price and back again is not a UI.
- **Cheapest first, within provider.** Alphabetical order put `claude-fable-5`
  ($10/$50) at the top of the list and `gpt-5-nano` ($0.05/$0.40) somewhere in
  the middle. The first option in a dropdown is the one people take.
- **Say when a key is missing.** Picking a model whose provider has no key
  configured fails a few seconds into the run instead of at the point of choice.

Textual's `Select` already searches as you type (`type_to_search` defaults to
True), so 37 entries need no custom picker widget.
"""

from __future__ import annotations

from typing import cast

from runectl.providers.keys import list_keys
from runectl.providers.registry import MODEL_REGISTRY, ModelInfo, ProviderName


def _total_price(model: ModelInfo) -> float:
    """Sort key: input plus output per 1M. Crude, and right often enough — the
    point is that the cheap tiers surface first, not a spend prediction."""
    return model.price_in + model.price_out


def model_options(*, mark_missing_keys: bool = True) -> list[tuple[str, str]]:
    """`(label, value)` pairs for a `Select`, grouped by provider, cheapest first."""
    present = list_keys() if mark_missing_keys else {}
    options: list[tuple[str, str]] = []
    for model in sorted(MODEL_REGISTRY.values(), key=lambda m: (m.provider, _total_price(m))):
        suffix = ""
        if model.retired:
            suffix = "  · retired"
        elif mark_missing_keys and not present.get(model.provider):
            suffix = "  · no key"
        options.append(
            (
                f"{model.id} · {model.provider} · "
                f"${model.price_in:g}/${model.price_out:g}{suffix}",
                model.id,
            )
        )
    return options


def preferred_model(options: list[tuple[str, str]]) -> str | None:
    """Which option to preselect: the configured Anthropic default if there is
    one, else simply the first — which, given the ordering above, is the
    cheapest model of the first provider rather than an arbitrary one."""
    from runectl.user_config import default_model

    configured = default_model("anthropic")
    if configured and any(value == configured for _, value in options):
        return configured
    # Never preselect a retired row. On both Google and OpenAI the *cheapest*
    # model turned out to be one of the dead ones (2026-09-13), so "first in
    # cheapest-first order" is exactly where a retired default hides.
    for label, value in options:
        if "· retired" not in label:
            return value
    return options[0][1] if options else None


def _keyed_providers() -> set[str]:
    try:
        return {provider for provider, present in list_keys().items() if present}
    except Exception:  # keyring backends fail in odd ways; treat as no keys
        return set()


def launcher_model_options() -> list[tuple[str, str]]:
    """Non-retired models for the launcher: providers with a key first, then
    provider name, cheapest first within a provider."""
    keyed = _keyed_providers()
    live = [m for m in MODEL_REGISTRY.values() if not m.retired]
    live.sort(key=lambda m: (m.provider not in keyed, m.provider, _total_price(m)))
    return [
        (
            f"{m.id} · {m.provider} · ${m.price_in:g}/${m.price_out:g}"
            + ("" if m.provider in keyed else "  · no key"),
            m.id,
        )
        for m in live
    ]


def _last_run_model() -> str | None:
    from runectl.cli.tui.data import list_runs_fresh
    from runectl.trace.store import Store

    try:
        runs = list_runs_fresh(Store(), limit=1)
    except OSError:
        return None
    return runs[0].model if runs else None


def launcher_default_model(options: list[tuple[str, str]]) -> str | None:
    """Preselection: the latest run's model, else a configured default, else the
    first option; each step requires a live model whose provider has a key."""
    from runectl.errors import UsageError
    from runectl.user_config import default_model

    keyed = _keyed_providers()
    offered = {value for _, value in options}

    def usable(model_id: str | None) -> bool:
        if not model_id or model_id not in offered:
            return False
        info = MODEL_REGISTRY.get(model_id)
        return info is not None and not info.retired and info.provider in keyed

    last = _last_run_model()
    if last and usable(last):
        return last
    for provider in sorted(keyed):
        try:
            configured = default_model(cast(ProviderName, provider))
        except UsageError:
            configured = None
        if configured and usable(configured):
            return configured
    for _, value in options:
        if usable(value):
            return value
    return options[0][1] if options else None
