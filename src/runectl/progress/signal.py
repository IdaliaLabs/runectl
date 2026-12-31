"""Signal scoring: a numeric delta and a coarse band for one result.

The `low` band is what budgets count against. A category's TOML adds `signal_low` and
`signal_high` patterns to the shared defaults.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal

SignalBand = Literal["none", "low", "high"]

# Patterns every category gets.
DEFAULT_LOW: tuple[str, ...] = (
    r"HTTP/\d(?:\.\d)? 40[034]",
    r"\bnot found\b",
    r"\bno such file\b",
    r"\bpermission denied\b",
    r"\bcommand not found\b",
    r"\bforbidden\b",
    r"\bconnection refused\b",
    r"\b0 results?\b",
)
DEFAULT_HIGH: tuple[str, ...] = (
    r"[A-Za-z0-9_]{2,}\{[^}]{3,}\}",          # anything flag-shaped
    r"(?i)\b(password|passwd|secret|token|api[_-]?key)\b\s*[:=]",
    r"(?i)\bBEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY\b",
    r"(?i)\badmin\s*=\s*true\b",
    r"HTTP/\d(?:\.\d)? (?:200|301|302)",
)

# Low patterns only apply to short output; "not found" in a long listing says nothing.
_LOW_PATTERN_MAX_CHARS = 1_500

# Relative weights.
DELTA_HIGH = 1.0
DELTA_NEUTRAL = 0.25
DELTA_LOW = -0.5
DELTA_REPEAT = 0.0
DELTA_ERROR = -0.25


@lru_cache(maxsize=512)
def compiled(pattern: str) -> re.Pattern[str] | None:
    """Case-insensitive, cached; None for a malformed category regex so it cannot take a run down."""
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error:
        return None


def _matches_any(text: str, patterns: tuple[str, ...]) -> bool:
    for pattern in patterns:
        pattern_re = compiled(pattern)
        if pattern_re is not None and pattern_re.search(text):
            return True
    return False


def score(
    output: str,
    *,
    ok: bool,
    repeated: bool,
    low_patterns: tuple[str, ...] = (),
    high_patterns: tuple[str, ...] = (),
) -> tuple[float, SignalBand]:
    """Return ``(delta, band)`` for one tool result. A repeated fingerprint is never progress."""
    if repeated:
        return DELTA_REPEAT, "none"
    if _matches_any(output, DEFAULT_HIGH + high_patterns):
        return DELTA_HIGH, "high"
    if not output.strip():
        return DELTA_LOW, "low"
    if len(output) <= _LOW_PATTERN_MAX_CHARS and _matches_any(output, DEFAULT_LOW + low_patterns):
        return DELTA_LOW, "low"
    if not ok:
        return DELTA_ERROR, "low"
    return DELTA_NEUTRAL, "none"
