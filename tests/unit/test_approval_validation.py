"""`--approval` is validated against its closed set, so a typo cannot silently fall back to `gated`."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from runectl import engine
from runectl.cli.app import app
from runectl.cli.solve_cmd import parse_approval
from runectl.errors import UsageError
from runectl.flags.judge import APPROVAL_POLICIES

runner = CliRunner()


@pytest.mark.parametrize("policy", APPROVAL_POLICIES)
def test_every_documented_policy_is_accepted(policy: str) -> None:
    assert parse_approval(policy) == policy


def test_the_closed_set_is_exactly_d11s_three() -> None:
    assert APPROVAL_POLICIES == ("gated", "strict", "auto")


@pytest.mark.parametrize("bad", ["strcit", "GATED", "", "yes", "none", "gated "])
def test_anything_else_is_a_usage_error(bad: str) -> None:
    with pytest.raises(UsageError) as caught:
        parse_approval(bad)
    assert caught.value.exit_code == 6
    # The message names the rejected value and the allowed ones.
    assert repr(bad) in str(caught.value)
    assert "gated, strict, auto" in str(caught.value)


def test_a_typo_no_longer_degrades_into_gated(monkeypatch: pytest.MonkeyPatch) -> None:
    """A misspelled policy must not run the challenge at all."""
    calls = {"n": 0}

    def boom(challenge, request, **_):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        raise AssertionError("a run started under an unvalidated --approval")

    monkeypatch.setattr(engine, "execute_run", boom)
    result = runner.invoke(
        app,
        ["bench", "run", "--suite", "bench/practice", "--model", "claude-sonnet-5",
         "--approval", "strcit", "--output", "json"],
    )
    assert result.exit_code == 6
    assert calls["n"] == 0
    assert "strcit" in result.output


def test_bench_rejects_it_before_loading_the_suite() -> None:
    """The flag is checked before the suite is loaded."""
    result = runner.invoke(
        app,
        ["bench", "run", "--suite", "bench/practice", "--model", "claude-sonnet-5",
         "--approval", "strcit", "--dry-run"],
    )
    assert result.exit_code == 6
    assert "--approval" in result.output
