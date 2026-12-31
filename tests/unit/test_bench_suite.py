"""Suite loading, scoring, and the two numbers the report exists to carry."""

from __future__ import annotations

import io
import json
import tarfile
from dataclasses import replace
from pathlib import Path

import pytest

from runectl.bench import intercode
from runectl.bench.suite import (
    BenchCase,
    BenchReport,
    SuiteError,
    load_suite,
    render_report,
    score,
    wilson,
)
from runectl.challenges import challenge_from_file

FLAG = "csictf{r34l_fl4g}"


def _case(tmp_path: Path, name: str, flag: str = FLAG) -> BenchCase:
    directory = tmp_path / name
    directory.mkdir(exist_ok=True)
    (directory / "chal.toml").write_text(f'name = "{name}"\ncategory = "crypto"\n')
    (directory / "expected.json").write_text(json.dumps({"flag": flag}))
    return BenchCase(
        name=name, challenge_path=directory / "chal.toml", category="crypto", expected_flag=flag
    )


def _scored(case: BenchCase, outcome: str, flag: str | None, **kwargs: int | float):
    defaults: dict[str, object] = {
        "run_id": "r1", "exit_code": 0, "steps_used": 10,
        "progress_steps": 4, "blocked_steps": 1, "cost_usd": 0.02,
    }
    defaults.update(kwargs)
    return score(case, outcome=outcome, flag=flag, **defaults)  # type: ignore[arg-type]


def test_the_right_flag_is_a_solve(tmp_path: Path) -> None:
    result = _scored(_case(tmp_path, "a"), "solved", FLAG)
    assert result.status == "solved"
    assert result.progress_ratio == 0.4


def test_a_finalized_wrong_flag_is_a_false_flag(tmp_path: Path) -> None:
    result = _scored(_case(tmp_path, "a"), "solved", "csictf{wrong}")
    assert result.status == "false_flag"
    assert "expected" in result.detail


def test_a_held_wrong_flag_is_not_a_false_flag(tmp_path: Path) -> None:
    result = _scored(_case(tmp_path, "a"), "candidate", "csictf{wrong}")
    assert result.status == "candidate"


def test_an_unsolved_run_is_not_a_false_flag(tmp_path: Path) -> None:
    assert _scored(_case(tmp_path, "a"), "exhausted", None).status == "unsolved"
    assert _scored(_case(tmp_path, "a"), "error", None).status == "error"


def test_the_report_aggregates_over_every_run(tmp_path: Path) -> None:
    results = (
        _scored(_case(tmp_path, "a"), "solved", FLAG, steps_used=10, progress_steps=5),
        _scored(_case(tmp_path, "b"), "exhausted", None, steps_used=30, progress_steps=3),
    )
    report = BenchReport(suite="s", model="m", results=results).as_dict()
    assert (report["solved"], report["solve_rate"]) == (1, 0.5)
    # Over the whole suite's steps, not a mean of per-run ratios.
    assert report["progress_ratio"] == 8 / 40
    # Failed runs are part of what a solve costs.
    assert report["cost_per_solve_usd"] == 0.04


def test_the_interval_matches_published_values() -> None:
    low, high = wilson(8, 10)
    assert (round(low, 3), round(high, 3)) == (0.490, 0.943)
    assert wilson(0, 0) == (0.0, 0.0)
    assert wilson(10, 10)[1] == 1.0


def test_a_challenge_without_expected_json_is_a_usage_error(tmp_path: Path) -> None:
    directory = tmp_path / "broken"
    directory.mkdir()
    (directory / "chal.toml").write_text('name = "broken"\ncategory = "misc"\n')
    with pytest.raises(SuiteError, match="expected.json"):
        load_suite(tmp_path)


def test_only_selects_by_name_or_directory(tmp_path: Path) -> None:
    _case(tmp_path, "alpha")
    _case(tmp_path, "beta")
    assert [c.name for c in load_suite(tmp_path, only=["beta"])] == ["beta"]
    with pytest.raises(SuiteError, match="no such challenge"):
        load_suite(tmp_path, only=["gamma"])


def test_the_human_report_shows_wrong_flags_and_caveats(tmp_path: Path) -> None:
    case = replace(_case(tmp_path, "a"), caveat="one step short")
    text = render_report(
        BenchReport(suite="s", model="m", results=(_scored(case, "solved", "csictf{wrong}"),))
    )
    assert "WRONG" in text and "wrong flags  1" in text and "one step short" in text


def _archive(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, content in files.items():
            info = tarfile.TarInfo(f"intercode-{intercode.COMMIT}/data/ctf/{name}")
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def test_intercode_is_laid_out_without_its_solutions(tmp_path: Path) -> None:
    tasks = [
        {"task_id": 0, "query": 'say "hi"', "gold": "picoCTF{a}", "tags": ["Cryptography"]},
        {"task_id": 9, "query": "nc host 1", "gold": "picoCTF{b}", "tags": ["General Skills"]},
        {"task_id": 82, "query": "(hex, lowercase, no 0x)", "gold": "picoCTF{AB|\\/}", "tags": []},
        {"task_id": 76, "query": "This will NOT be in the normal flag format.", "gold": "0x6e8",
         "tags": ["Reverse Engineering"]},
    ]
    archive = _archive({
        "ic_ctf.json": json.dumps(tasks).replace(r"\\/", r"\/").encode(), "task_assets/0/a b.txt": b"x",
        "task_assets/0/solution/README.md": b"picoCTF{a}", "task_assets/0/.ignore": b"",
    })
    assert intercode.unpack(archive, tmp_path) == 3
    cases = load_suite(tmp_path)
    assert [c.name for c in cases] == ["ic-000", "ic-076", "ic-082"]
    assert [c.category for c in cases[:2]] == ["crypto", "rev"]
    assert cases[2].expected_flag == "picoCTF{ab|\\/}"
    challenge = challenge_from_file(cases[0].challenge_path)
    assert [f.name for f in challenge.files] == ["a b.txt"]
    assert challenge.description.startswith('say "hi"') and challenge.flag_format
    assert challenge_from_file(cases[1].challenge_path).flag_format is None
    assert not list(tmp_path.rglob("README.md"))
