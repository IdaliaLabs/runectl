"""Output fingerprinting: volatile parts (timestamps, PIDs, addresses) are normalised away so a
repeat is recognised as a repeat.
"""

from __future__ import annotations

import hashlib
import re

# Aggressive: a collision costs one step, while leftover noise looks like progress every time.
_VOLATILE: tuple[tuple[re.Pattern[str], str], ...] = (
    # HTTP and log dates.
    (re.compile(r"(?i)^date:.*$", re.MULTILINE), "date:<D>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\b"), "<TS>"),
    (re.compile(r"\b\w{3},\s+\d{1,2}\s+\w{3}\s+\d{4}\s+\d{2}:\d{2}:\d{2}\s+\w+\b"), "<TS>"),
    (re.compile(r"\b\d{2}:\d{2}:\d{2}\b"), "<TIME>"),
    # Hex addresses and pointers
    (re.compile(r"\b0x[0-9a-fA-F]{4,}\b"), "<ADDR>"),
    # PIDs in common shapes
    (re.compile(r"(?i)\bpid[=: ]\s*\d+"), "pid=<PID>"),
    (re.compile(r"(?i)\bprocess \d+"), "process <PID>"),
    # Durations and elapsed times
    (re.compile(r"\b\d+(?:\.\d+)?\s*(?:ms|s|sec|seconds)\b"), "<DUR>"),
    # Bare epoch timestamps, so printing the time cannot make a repeat look like new output.
    (re.compile(r"\b1[0-9]{9}(?:\.\d+)?\b"), "<EPOCH>"),
    # Byte and size counters
    (re.compile(r"(?i)\b\d+\s*bytes?\b"), "<BYTES>"),
    # Ephemeral ports and temp paths
    (re.compile(r"\b(?:127\.0\.0\.1|localhost):\d{2,5}\b"), "localhost:<PORT>"),
    (re.compile(r"/tmp/[\w.\-]+"), "/tmp/<TMP>"),
)

_WHITESPACE = re.compile(r"\s+")


def normalize(output: str) -> str:
    """Strip the parts that change between two identical attempts."""
    text = output
    for pattern, replacement in _VOLATILE:
        text = pattern.sub(replacement, text)
    return _WHITESPACE.sub(" ", text).strip()


def fingerprint(output: str) -> str:
    """A short stable digest of command output."""
    return hashlib.sha256(normalize(output).encode("utf-8")).hexdigest()[:16]
