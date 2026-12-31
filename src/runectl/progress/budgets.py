"""Budgets on no-progress steps, per hypothesis (normalised command) and per tactic family.

Exceeding one blocks the command before it runs; thresholds come from the category TOML. Tool
families are never blocked whole, and progress elsewhere or a rewritten script lifts blocks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_VOLATILE_ARG = re.compile(r"['\"][^'\"]{16,}['\"]|\b\d{4,}\b")
_WS = re.compile(r"\s+")

# Families from `families.DEFAULT_FAMILIES` that name the tool run, not the idea tried.
_TOOL_FAMILIES = frozenset({"script", "inspect", "strings", "recon", "write", "other"})


def hypothesis_key(command: str) -> str:
    """Collapse a command to the idea behind it by stripping long quoted literals and big numbers."""
    return _WS.sub(" ", _VOLATILE_ARG.sub("<V>", command)).strip().lower()


@dataclass(frozen=True)
class BudgetVerdict:
    blocked: bool
    family: str
    reason: str = ""


@dataclass
class BudgetLedger:
    """No-progress counters per family and per hypothesis."""

    per_hypothesis: int
    per_family: int

    _family_misses: dict[str, int] = field(default_factory=dict)
    _hypothesis_misses: dict[str, int] = field(default_factory=dict)

    def check(self, command: str, family: str) -> BudgetVerdict:
        """Called before execution; may block the command."""
        key = hypothesis_key(command)
        if self._hypothesis_misses.get(key, 0) >= self.per_hypothesis:
            return BudgetVerdict(
                blocked=True,
                family=family,
                reason=(
                    f"this approach has produced no new signal {self.per_hypothesis} "
                    f"time(s) already — it is blocked. Change the hypothesis, not the "
                    f"arguments."
                ),
            )
        if family in self.blocked_families:
            return BudgetVerdict(
                blocked=True,
                family=family,
                reason=(
                    f"the '{family}' tactic family has produced no new signal "
                    f"{self.per_family} time(s) — it is blocked. Pick a different "
                    f"class of idea."
                ),
            )
        return BudgetVerdict(blocked=False, family=family)

    def record(self, command: str, family: str, *, progressed: bool) -> None:
        """Called after execution with whether the step found anything new."""
        key = hypothesis_key(command)
        if progressed:
            # Success clears the family and lifts other families' blocks.
            for name in [family, *self.blocked_families]:
                self._family_misses.pop(name, None)
            self._hypothesis_misses.pop(key, None)
            return
        self._family_misses[family] = self._family_misses.get(family, 0) + 1
        self._hypothesis_misses[key] = self._hypothesis_misses.get(key, 0) + 1

    def file_written(self, filename: str, *, by: str = "") -> None:
        """Forget the misses of commands that mention a changed file, except ``by``, which wrote it."""
        name = filename.rsplit("/", 1)[-1].lower()
        writer = hypothesis_key(by)
        if name:
            for key in [k for k in self._hypothesis_misses if name in k and k != writer]:
                del self._hypothesis_misses[key]

    @property
    def blocked_families(self) -> list[str]:
        return [
            family
            for family, misses in self._family_misses.items()
            if misses >= self.per_family and family not in _TOOL_FAMILIES
        ]
