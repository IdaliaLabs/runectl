"""Black-box tests of exit codes and `config set` validation, without Docker, network or keys."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture
def cli_env(tmp_path: Path) -> dict[str, str]:
    """Isolated RUNECTL_HOME and RUNECTL_CONFIG_HOME."""
    return {
        **os.environ,
        "RUNECTL_HOME": str(tmp_path / "home"),
        "RUNECTL_CONFIG_HOME": str(tmp_path / "config"),
    }


def _run(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "runectl", *args], capture_output=True, text=True, env=env
    )


# -- exit codes -------------------------------------------------


def test_solve_with_nothing_to_solve_is_a_usage_error(cli_env: dict[str, str]) -> None:
    """A bad command line exits 6; click's own 2 would read as "flag held"."""
    result = _run(["solve", "--attempts", "zero"], cli_env)
    assert result.returncode == 6, (result.returncode, result.stdout, result.stderr)


def test_solve_with_unknown_model_exits_usage_error(cli_env: dict[str, str]) -> None:
    result = _run(
        ["solve", "x y", "--model", "no-such-model"], cli_env
    )
    assert result.returncode == 6, (result.returncode, result.stdout, result.stderr)


def test_models_list_exits_zero(cli_env: dict[str, str]) -> None:
    result = _run(["models", "list"], cli_env)
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)


def test_runs_list_exits_zero(cli_env: dict[str, str]) -> None:
    result = _run(["runs"], cli_env)
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)


def test_version_flag_exits_zero(cli_env: dict[str, str]) -> None:
    result = _run(["--version"], cli_env)
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)


# -- `config set` validation ------------------------------------


def test_config_set_invalid_approval_value_exits_usage_error(cli_env: dict[str, str]) -> None:
    result = _run(["config", "set", "run.approval", "yolo"], cli_env)
    assert result.returncode == 6, (result.returncode, result.stdout, result.stderr)


def test_config_set_valid_approval_value_exits_zero(cli_env: dict[str, str]) -> None:
    result = _run(["config", "set", "run.approval", "strict"], cli_env)
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr)


def test_config_set_unknown_section_exits_usage_error(cli_env: dict[str, str]) -> None:
    result = _run(["config", "set", "bogus.section", "x"], cli_env)
    assert result.returncode == 6, (result.returncode, result.stdout, result.stderr)
