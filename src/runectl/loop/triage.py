"""Deterministic triage run before the first model call.

``triage()`` sees only the sandbox and the category, never the challenge name, filenames or
description, so no challenge-specific fast path can exist.
"""

from __future__ import annotations

from runectl.categories.schema import Category
from runectl.sandbox.base import Sandbox
from runectl.trace.events import TriageResult

_BASE_COMMANDS: tuple[str, ...] = (
    "ls -la /ctf/",
    "file /ctf/* 2>/dev/null",
)

# Keyed only by category name.
_CATEGORY_COMMANDS: dict[str, tuple[str, ...]] = {
    "pwn": ("checksec --file=/ctf/* 2>/dev/null",),
    "rev": ("checksec --file=/ctf/* 2>/dev/null",),
    "forensics": ("exiftool -a -u -g1 /ctf/* 2>/dev/null",),
    "misc": ("strings -a -n 8 /ctf/* 2>/dev/null | head -60",),
    "network": ("capinfos /ctf/* 2>/dev/null",),
}


def commands_for(category: Category) -> tuple[str, ...]:
    return _BASE_COMMANDS + _CATEGORY_COMMANDS.get(category.name, ())


def triage(sandbox: Sandbox, category: Category) -> TriageResult:
    commands = commands_for(category)
    findings: dict[str, str] = {}
    for command in commands:
        result = sandbox.exec(command, timeout_s=15)
        findings[command] = result.stdout if result.ok else result.stderr
    return TriageResult(category=category.name, commands=list(commands), findings=findings)
