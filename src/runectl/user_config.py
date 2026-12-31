"""User preferences stored in ``~/.config/runectl/config.toml``: plain text, never keys.

Holds ``model`` and ``thinking`` per provider section, and ``approval`` and ``max_cost`` under
``[run]``. Precedence is explicit flag > config > built-in default.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any, get_args

from runectl.config import runectl_config_dir
from runectl.errors import UsageError
from runectl.flags.judge import APPROVAL_POLICIES, ApprovalPolicy
from runectl.providers.registry import THINKING_LEVELS, ProviderName, ThinkingLevel

# Secret-shaped values are rejected at load time: this file is plaintext.
_KEY_SHAPED = re.compile(
    r"^(sk-ant-[A-Za-z0-9_-]{10,}|sk-proj-[A-Za-z0-9_-]{10,}|sk-[A-Za-z0-9_-]{20,}|AIza[A-Za-z0-9_-]{20,})$"
)


def config_path() -> Path:
    return runectl_config_dir() / "config.toml"


def _reject_key_shaped(section: str, key: str, value: str) -> None:
    if _KEY_SHAPED.match(value):
        raise UsageError(
            f"refusing to read/write {section}.{key} in {config_path()}: it looks like an "
            f"API key. config.toml is plain text, not the keyring — use "
            f"`runectl keys set {section}` instead."
        )


def load() -> dict[str, Any]:
    path = config_path()
    if not path.exists():
        return {}
    try:
        data = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as exc:
        # Report a usage error rather than a traceback from every command that reads config.
        raise UsageError(f"{path} is not valid TOML: {exc}") from exc
    for section, values in data.items():
        if not isinstance(values, dict):
            continue
        for key, value in values.items():
            if isinstance(value, str):
                _reject_key_shaped(section, key, value)
    return data


def get(section: str, key: str) -> str | None:
    data = load()
    values = data.get(section)
    if not isinstance(values, dict):
        return None
    raw = values.get(key)
    return str(raw) if raw is not None else None


def _validate_config_key(section: str, key: str, value: str) -> None:
    """Reject an unknown section, key or value, so `config set` cannot break later runs."""
    providers = set(get_args(ProviderName))
    if section == "run":
        if key == "approval" and value not in APPROVAL_POLICIES:
            raise UsageError(f"run.approval must be one of {', '.join(APPROVAL_POLICIES)}")
        if key == "max_cost":
            try:
                if float(value) < 0:
                    raise ValueError
            except ValueError as exc:
                raise UsageError("run.max_cost must be a non-negative number") from exc
        if key not in ("approval", "max_cost", "model"):
            raise UsageError(f"unknown config key run.{key} (known: approval, max_cost, model)")
    elif section in providers:
        if key == "thinking" and value not in THINKING_LEVELS:
            raise UsageError(f"{section}.thinking must be one of {', '.join(THINKING_LEVELS)}")
        if key not in ("model", "thinking"):
            raise UsageError(f"unknown config key {section}.{key} (known: model, thinking)")
    else:
        raise UsageError(
            f"unknown config section [{section}] (known: run, {', '.join(sorted(providers))})"
        )


def set_value(section: str, key: str, value: str) -> None:
    _reject_key_shaped(section, key, value)
    _validate_config_key(section, key, value)
    data = load()
    section_data = data.get(section)
    if section_data is None:
        section_data = {}
        data[section] = section_data
    if not isinstance(section_data, dict):
        raise UsageError(f"{config_path()}: [{section}] is not a table")
    section_data[key] = value
    _write_raw(data)


def _write_raw(data: dict[str, Any]) -> None:
    # No TOML writer dependency: the file is flat string values, and `json.dumps` escapes them correctly.
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for section in sorted(data):
        values = data[section]
        if not isinstance(values, dict) or not values:
            continue
        lines.append(f"[{section}]")
        for key in sorted(values):
            lines.append(f"{key} = {json.dumps(str(values[key]))}")
        lines.append("")
    path.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")


def default_model(provider: ProviderName) -> str | None:
    return get(provider, "model")


def default_thinking(provider: ProviderName) -> ThinkingLevel:
    """The configured thinking level for a provider, or "off".

    Raises `UsageError` on a stored value outside the shared vocabulary.
    """
    raw = get(provider, "thinking")
    if raw is None:
        return "off"
    if raw not in THINKING_LEVELS:
        raise UsageError(
            f"{config_path()}: [{provider}] thinking = {raw!r} is not one of "
            f"{', '.join(THINKING_LEVELS)}"
        )
    return raw


# Spend ceiling and approval policy apply to a run whatever provider serves it.
_RUN_SECTION = "run"


def default_run_model() -> str | None:
    """The model to use when --model is not given, whatever its provider."""
    return get(_RUN_SECTION, "model")


def default_approval() -> ApprovalPolicy | None:
    """The configured default approval policy, or None if unset.

    Raises on a bad value, so a typo cannot give a run a more permissive policy than intended.
    """
    raw = get(_RUN_SECTION, "approval")
    if raw is None:
        return None
    if raw not in APPROVAL_POLICIES:
        raise UsageError(
            f"{config_path()}: [run] approval = {raw!r} is not one of "
            f"{', '.join(APPROVAL_POLICIES)}"
        )
    return raw


def default_max_cost() -> float | None:
    """The configured default spend ceiling in USD, or None if unset. 0.0 means no ceiling."""
    raw = get(_RUN_SECTION, "max_cost")
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError as exc:
        raise UsageError(
            f"{config_path()}: [run] max_cost = {raw!r} is not a number"
        ) from exc
    if value < 0:
        raise UsageError(f"{config_path()}: [run] max_cost = {raw!r} is negative")
    return value
