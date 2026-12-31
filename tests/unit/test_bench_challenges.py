"""The vendored suite: loadable, complete and free of its own answers."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from runectl.bench.suite import BenchCase, load_suite
from runectl.categories.loader import load as load_category
from runectl.challenges import challenge_from_file

SUITE = Path(__file__).resolve().parents[2] / "bench" / "practice"
CASES = load_suite(SUITE)
SERVICE_CASES = load_suite(SUITE.parent / "services")
ALL_CASES = [*CASES, *SERVICE_CASES]


def test_the_suite_covers_the_expected_categories() -> None:
    assert len(CASES) == 10
    categories = {case.category for case in CASES}
    assert {"crypto", "misc", "rev", "forensics", "network", "pwn", "osint"} <= categories
    assert {case.name for case in CASES if case.caveat} == {
        "quick-math", "pwn-intended-0x1", "flying-places"
    }


@pytest.mark.parametrize("case", ALL_CASES, ids=lambda c: c.name)
def test_every_challenge_loads_and_its_files_exist(case: BenchCase) -> None:
    challenge = challenge_from_file(case.challenge_path)
    assert challenge.name and challenge.description.strip()
    load_category(challenge.category)  # raises if the category isn't shipped
    for file in challenge.files:
        # Resolved relative to the TOML, so this passes from any working directory.
        assert file.exists(), file


@pytest.mark.parametrize("case", ALL_CASES, ids=lambda c: c.name)
def test_a_challenge_never_carries_its_own_answer(case: BenchCase) -> None:
    """The text a run is handed never contains the answer (a flag inside an encrypted zip is allowed)."""
    raw = tomllib.loads(case.challenge_path.read_text())
    assert case.expected_flag not in raw.get("description", "")
    assert case.expected_flag not in case.challenge_path.read_text()


@pytest.mark.parametrize("case", ALL_CASES, ids=lambda c: c.name)
def test_every_challenge_records_where_it_came_from(case: BenchCase) -> None:
    provenance = (case.directory / "PROVENANCE.md").read_text()
    assert "License" in provenance
    assert "Commit" in provenance


@pytest.mark.parametrize("case", ALL_CASES, ids=lambda c: c.name)
def test_the_flag_format_matches_the_expected_flag(case: BenchCase) -> None:
    """A format that rejects the real answer would hold every correct solve."""
    import re

    raw = tomllib.loads(case.challenge_path.read_text())
    flag_format = raw.get("flag_format")
    if flag_format:
        assert re.search(flag_format, case.expected_flag), case.name


@pytest.mark.parametrize("case", SERVICE_CASES, ids=lambda c: c.name)
def test_a_service_case_never_hands_over_its_flag(case: BenchCase) -> None:
    challenge = challenge_from_file(case.challenge_path)
    assert challenge.service is not None
    assert case.expected_flag in (challenge.service.directory / "flag.txt").read_text()
    for file in challenge.files:
        assert case.expected_flag.encode() not in file.read_bytes()


def test_pointing_challenge_at_the_directory_is_a_usage_error_not_a_traceback() -> None:
    """Pointing --challenge at a directory is a usage error, not a traceback."""
    from runectl.errors import UsageError

    directory = Path(__file__).resolve().parents[2] / "bench" / "practice" / "easy-03"
    assert directory.is_dir()

    with pytest.raises(UsageError) as caught:
        challenge_from_file(directory)
    assert caught.value.exit_code == 6
    assert "chal.toml" in str(caught.value)  # names the file it wanted

    with pytest.raises(UsageError) as missing:
        challenge_from_file(directory / "does-not-exist.toml")
    assert missing.value.exit_code == 6
