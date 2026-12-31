"""Load a suite of challenges and score runs against its answers.

A run that settles on a wrong flag is counted apart from one that finds nothing: the
first costs an operator a bad submission, the second costs nothing. A wrong flag that was
*held* for review is neither, because holding it is what the flag checks are for.

`expected.json` is read here and nowhere else. Nothing in `loop/`, `flags/` or
`progress/` imports this module, so a run cannot see its own answer.
"""

from __future__ import annotations

import json
import math
import tomllib
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

CaseStatus = Literal["solved", "false_flag", "candidate", "unsolved", "error"]


class SuiteError(Exception):
    """A malformed suite directory: a usage error, not a bench result."""


@dataclass(frozen=True)
class BenchCase:
    name: str
    challenge_path: Path
    category: str
    expected_flag: str
    caveat: str = ""  # why a result on this case says less than it seems to

    @property
    def directory(self) -> Path:
        return self.challenge_path.parent


@dataclass(frozen=True)
class CaseResult:
    """One scored solve. `flag` is what the run produced, not what was expected."""

    name: str
    category: str
    status: CaseStatus
    run_id: str | None
    flag: str | None
    exit_code: int
    steps_used: int
    progress_steps: int
    blocked_steps: int
    cost_usd: float
    detail: str = ""
    caveat: str = ""
    rep: int = 1
    seconds: float = 0.0

    @property
    def progress_ratio(self) -> float:
        return self.progress_steps / self.steps_used if self.steps_used else 0.0


@dataclass(frozen=True)
class BenchReport:
    suite: str
    model: str
    results: tuple[CaseResult, ...] = ()

    def count(self, status: CaseStatus) -> int:
        return sum(1 for r in self.results if r.status == status)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def solve_rate(self) -> float:
        return self.count("solved") / self.total if self.total else 0.0

    @property
    def steps_used(self) -> int:
        return sum(r.steps_used for r in self.results)

    @property
    def progress_ratio(self) -> float:
        """Steps that found something new, over all steps in the suite."""
        steps = self.steps_used
        return sum(r.progress_steps for r in self.results) / steps if steps else 0.0

    @property
    def cost_usd(self) -> float:
        return sum(r.cost_usd for r in self.results)

    def as_dict(self) -> dict[str, object]:
        solved = self.count("solved")
        low, high = wilson(solved, self.total)
        return {
            "suite": self.suite,
            "model": self.model,
            "total": self.total,
            "solved": solved,
            "false_flags": self.count("false_flag"),
            "held": self.count("candidate"),
            "errors": self.count("error"),
            "solve_rate": round(self.solve_rate, 4),
            "solve_rate_95ci": [round(low, 4), round(high, 4)],
            "steps_used": self.steps_used,
            "progress_ratio": round(self.progress_ratio, 4),
            "blocked_steps": sum(r.blocked_steps for r in self.results),
            "cost_usd": round(self.cost_usd, 6),
            "cost_per_solve_usd": round(self.cost_usd / solved, 6) if solved else None,
            "cases": [asdict(r) for r in self.results],
        }


def wilson(hits: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """The 95% Wilson score interval, which stays sensible for small samples near 0 or 1."""
    if not total:
        return 0.0, 0.0
    rate = hits / total
    centre = rate + z * z / (2 * total)
    margin = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return max(0.0, (centre - margin) / scale), min(1.0, (centre + margin) / scale)


def load_suite(root: Path, *, only: Sequence[str] = ()) -> list[BenchCase]:
    """Every challenge directory under `root` holding a `chal.toml` + `expected.json`."""
    if not root.is_dir():
        raise SuiteError(f"no such suite directory: {root}")
    cases: list[BenchCase] = []
    for directory in sorted(p for p in root.iterdir() if p.is_dir()):
        challenge_path = directory / "chal.toml"
        expected_path = directory / "expected.json"
        if not challenge_path.exists():
            continue
        if not expected_path.exists():
            raise SuiteError(f"{directory.name} has a chal.toml but no expected.json to score against")
        try:
            raw = tomllib.loads(challenge_path.read_text())
        except tomllib.TOMLDecodeError as exc:
            raise SuiteError(f"{directory.name}/chal.toml is not valid TOML: {exc}") from exc
        try:
            expected = json.loads(expected_path.read_text())
        except json.JSONDecodeError as exc:
            raise SuiteError(f"{directory.name}/expected.json is not valid JSON: {exc}") from exc
        flag = expected.get("flag")
        if not isinstance(flag, str) or not flag:
            raise SuiteError(f"{directory.name}/expected.json has no flag to score against")
        cases.append(
            BenchCase(
                name=raw.get("name", directory.name),
                challenge_path=challenge_path,
                category=raw.get("category", ""),
                expected_flag=flag,
                caveat=str(expected.get("caveat", "")),
            )
        )
    if only:
        wanted = set(only)
        cases = [c for c in cases if c.name in wanted or c.directory.name in wanted]
        missing = wanted - {c.name for c in cases} - {c.directory.name for c in cases}
        if missing:
            raise SuiteError(f"no such challenge in {root}: {', '.join(sorted(missing))}")
    if not cases:
        raise SuiteError(f"{root} contains no challenges")
    return cases


def score(
    case: BenchCase,
    *,
    run_id: str | None,
    outcome: str,
    flag: str | None,
    exit_code: int,
    steps_used: int = 0,
    progress_steps: int = 0,
    blocked_steps: int = 0,
    cost_usd: float = 0.0,
    rep: int = 1,
    seconds: float = 0.0,
) -> CaseResult:
    correct = flag is not None and flag == case.expected_flag
    status: CaseStatus
    if outcome == "solved":
        status = "solved" if correct else "false_flag"
        detail = "" if correct else f"settled on {flag!r}, expected {case.expected_flag!r}"
    elif outcome == "candidate":
        status = "candidate"
        detail = (
            "held the correct flag for review"
            if correct
            else f"held {flag!r} for review, expected {case.expected_flag!r}"
        )
    elif outcome == "error":
        status, detail = "error", "the run could not complete"
    else:
        status, detail = "unsolved", "no flag found"
    return CaseResult(
        name=case.name, category=case.category, status=status, run_id=run_id, flag=flag,
        exit_code=exit_code, steps_used=steps_used, progress_steps=progress_steps,
        blocked_steps=blocked_steps, cost_usd=cost_usd, detail=detail, caveat=case.caveat,
        rep=rep, seconds=round(seconds, 1),
    )


_LABEL: dict[CaseStatus, str] = {
    "solved": "solved", "false_flag": "WRONG", "candidate": "held", "unsolved": "unsolved",
    "error": "error",
}


def render_report(report: BenchReport) -> str:
    lines = [f"suite {report.suite}  model {report.model}", ""]
    for r in report.results:
        lines.append(
            f"  {_LABEL[r.status]:<9} {r.name:<28} {r.steps_used:>3} steps  ${r.cost_usd:.4f}"
            + (f"  {r.detail}" if r.detail and r.status != "unsolved" else "")
        )
        if r.caveat and r.rep == 1:
            lines.append(f"            caveat: {r.caveat}")
    solved = report.count("solved")
    low, high = wilson(solved, report.total)
    lines += [
        "",
        f"  solved       {solved}/{report.total}  {report.solve_rate:.0%}  (95% CI {low:.0%} to {high:.0%})",
        f"  wrong flags  {report.count('false_flag')}",
        f"  held         {report.count('candidate')}",
        f"  steps        {report.steps_used}, {report.progress_ratio:.0%} found something new",
        f"  cost         ${report.cost_usd:.4f}"
        + (f"  (${report.cost_usd / solved:.4f} per solve)" if solved else ""),
    ]
    return "\n".join(lines)
