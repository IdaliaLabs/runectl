"""`runectl keys set|list|rm|check` (D5 §3.3)."""

from __future__ import annotations

import sys
from typing import cast, get_args

import typer

from runectl.errors import ProviderError, UsageError
from runectl.providers.key_check import check_key
from runectl.providers.keys import KEY_PROVIDERS, list_keys, remove_key, resolve_key, set_key
from runectl.providers.registry import ProviderName

app = typer.Typer(add_completion=False, help="Manage provider API keys.")

_PROVIDERS = get_args(ProviderName)


def _validate_provider(provider: str, allowed: tuple[str, ...] = KEY_PROVIDERS) -> ProviderName:
    if provider not in allowed:
        raise typer.BadParameter(f"provider must be one of {allowed}")
    return cast(ProviderName, provider)


@app.command("set")
def set_cmd(provider: str, api_key: str | None = typer.Argument(None)) -> None:
    """Store a provider key. Omit the key argument to be prompted with hidden input,
    or pipe it on stdin, so it never appears on the command line (`ps`, shell history)."""
    name = _validate_provider(provider)
    if api_key is None:
        if sys.stdin.isatty():
            api_key = str(typer.prompt(f"{name} API key", hide_input=True)).strip()
        else:
            api_key = sys.stdin.read().strip()
    if not api_key:
        raise typer.BadParameter("empty API key")
    set_key(name, api_key)
    typer.echo(f"stored key for {provider}")


@app.command("list")
def list_cmd() -> None:
    for provider, present in list_keys().items():
        typer.echo(f"{provider}: {'set' if present else 'not set'}")


@app.command("rm")
def rm_cmd(provider: str) -> None:
    remove_key(_validate_provider(provider))
    typer.echo(f"removed key for {provider}")


@app.command("check")
def check_cmd(provider: str | None = typer.Argument(None)) -> None:
    """Confirm the stored key is accepted by the provider, using a free model-listing
    request. Exit 0 all valid, 6 any rejected (or a named provider has no key),
    5 none rejected but any unreachable."""
    if provider is not None:
        # "local" has no key, but checking it confirms the server answers.
        targets: tuple[ProviderName, ...] = (_validate_provider(provider, _PROVIDERS),)
    else:
        targets = tuple(cast(ProviderName, p) for p in KEY_PROVIDERS)
    rejected = unreachable = False
    for name in targets:
        try:
            key = resolve_key(name)
        except UsageError:
            if provider is not None:
                typer.echo(f"{name}: not set")
                raise typer.Exit(code=UsageError.exit_code) from None
            typer.echo(f"{name}: not set")
            continue
        result = check_key(name, key)
        if result.kind == "valid":
            typer.echo(f"{name}: valid")
            continue
        typer.echo(f"{name}: {result.kind} ({result.detail})")
        rejected = rejected or result.kind == "rejected"
        unreachable = unreachable or result.kind == "unreachable"
    if rejected:
        raise typer.Exit(code=UsageError.exit_code)
    if unreachable:
        raise typer.Exit(code=ProviderError.exit_code)
