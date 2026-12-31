"""`runectl bench run` with faked runs: scoring, the suite spend ceiling and the false-flag failure."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from typer.testing import CliRunner

from runectl import engine
from runectl.cli.app import app
from runectl.engine import RunResult
from runectl.loop.runner import RunOutcome

runner = CliRunner()
SUITE = "bench/practice"

# The real flags, so a faked run can "solve" a case.
EXPECTED = {
    path.parent.name: json.loads(path.read_text())["flag"]
    for path in Path(SUITE).glob("*/expected.json")
}


def _fake_runs(behavior: dict[str, tuple[str, str | None, float]]):
    """Replace the executor with one returning scripted outcomes."""

    def fake(challenge, request, **_):  # type: ignore[no-untyped-def]
        assert request.network == "none"  # online, a run finds the published write-up
        outcome, flag, cost = behavior.get(challenge.name, ("exhausted", None, 0.01))
        return RunResult(
            run_id=f"fake-{challenge.name}",
            outcome=RunOutcome(
                outcome=outcome,  # type: ignore[arg-type]
                flag=flag,
                exit_code={"solved": 0, "candidate": 2}.get(outcome, 3),
                steps_used=10,
                cost_usd=cost,
                progress_steps=4,
                blocked_steps=1,
            ),
        )

    return fake


@pytest.fixture
def patched(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    def apply(behavior: dict[str, tuple[str, str | None, float]]) -> None:
        monkeypatch.setattr(engine, "execute_run", _fake_runs(behavior))

    return apply


def test_it_scores_the_suite_and_reports_the_waste_ratio(patched) -> None:  # type: ignore[no-untyped-def]
    patched(
        {
            "modern-clueless-child": ("solved", EXPECTED["easy-02"], 0.02),
            "machine-fix": ("solved", EXPECTED["easy-04"], 0.03),
            "little-rsa": ("candidate", EXPECTED["easy-05"], 0.01),
        }
    )
    result = runner.invoke(app, ["bench", "run", "--suite", SUITE, "--model", "claude-sonnet-5",
                                 "--output", "json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["total"] == 10
    assert report["solved"] == 2
    assert report["false_flags"] == 0
    assert report["progress_ratio"] == 0.4
    assert [c["status"] for c in report["cases"]].count("candidate") == 1


def test_a_false_flag_fails_the_command(patched) -> None:  # type: ignore[no-untyped-def]
    patched({"quick-math": ("solved", "csictf{not_the_answer}", 0.02)})
    result = runner.invoke(app, ["bench", "run", "--suite", SUITE, "--model", "claude-sonnet-5",
                                 "--output", "json"])
    assert result.exit_code == 1
    report = json.loads(result.stdout)
    assert report["false_flags"] == 1


def test_the_suite_ceiling_stops_it_partway(patched, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    patched({name: ("exhausted", None, 0.20) for name in
             ["quick-math", "modern-clueless-child", "rivest-shamir-adleman", "machine-fix", "little-rsa"]})
    report_path = tmp_path / "report.json"
    result = runner.invoke(app, ["bench", "run", "--suite", SUITE, "--model", "claude-sonnet-5",
                                 "--max-total-cost", "0.50", "--output", "json",
                                 "--report", str(report_path)])
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["total"] == 3  # stopped once $0.60 > $0.50
    assert "stopped_early" in report
    assert json.loads(report_path.read_text())["stopped_early"] == report["stopped_early"]


def test_an_invalid_key_aborts_the_whole_suite_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    """A UsageError aborts the whole suite with exit 6 on the first challenge."""
    from runectl.errors import UsageError

    calls = {"n": 0}

    def boom(challenge, request, **_):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        raise UsageError("Anthropic rejected the API credentials. Try `runectl keys set anthropic`.")

    monkeypatch.setattr(engine, "execute_run", boom)
    result = runner.invoke(app, ["bench", "run", "--suite", SUITE, "--model", "claude-sonnet-5",
                                 "--output", "json"])
    assert result.exit_code == 6
    assert calls["n"] == 1  # aborted on the first failure, did not attempt all ten
    assert "keys set anthropic" in result.output


def test_only_runs_one_challenge(patched) -> None:  # type: ignore[no-untyped-def]
    patched({"machine-fix": ("solved", EXPECTED["easy-04"], 0.02)})
    result = runner.invoke(app, ["bench", "run", "--suite", SUITE, "--model", "claude-sonnet-5",
                                 "--only", "easy-04", "--output", "json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["total"] == 1
    assert report["cases"][0]["name"] == "machine-fix"
    assert report["solve_rate"] == 1.0


def test_repeats_and_parallel_runs_stay_under_the_ceiling(monkeypatch: pytest.MonkeyPatch) -> None:
    ceilings: list[float] = []
    lock = threading.Lock()

    def spend(challenge, request, **_):  # type: ignore[no-untyped-def]
        with lock:
            ceilings.append(request.max_cost)
        cost = min(0.10, request.max_cost)
        return _fake_runs({"machine-fix": ("solved", EXPECTED["easy-04"], cost)})(challenge, request)

    monkeypatch.setattr(engine, "execute_run", spend)
    result = runner.invoke(app, ["bench", "run", "--suite", SUITE, "--model", "claude-sonnet-5",
                                 "--only", "easy-04", "--repeat", "8", "--parallel", "4",
                                 "--max-cost", "0.25", "--max-total-cost", "0.50", "--output", "json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    # Every run the money allows, not only those that fit while others were in flight.
    assert report["cost_usd"] == pytest.approx(0.50) and "stopped_early" in report
    assert {c["name"] for c in report["cases"]} == {"machine-fix"}
    assert max(ceilings) <= 0.25


def test_the_ceiling_does_not_hang_when_the_sums_leave_a_rounding_error(patched) -> None:  # type: ignore[no-untyped-def]
    patched({"machine-fix": ("exhausted", None, 0.10)})
    done = threading.Event()

    def bench() -> None:
        runner.invoke(app, ["bench", "run", "--suite", SUITE, "--model", "claude-sonnet-5",
                            "--only", "easy-04", "--repeat", "10", "--parallel", "3",
                            "--max-cost", "0.1", "--max-total-cost", "0.6"])
        done.set()

    threading.Thread(target=bench, daemon=True).start()
    assert done.wait(20)
