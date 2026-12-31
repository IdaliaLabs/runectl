"""Typed error hierarchy mapped to process exit codes.

Exit codes 0 (finalized), 2 (awaiting approval) and 3 (exhausted) are run outcomes, see
loop/state.py; 4 (sandbox), 5 (provider) and 6 (usage/config) are raised as exceptions.
"""

from __future__ import annotations


class RunectlError(Exception):
    """Base for all errors that map to a non-zero, non-outcome exit code."""

    exit_code: int = 1


class SandboxError(RunectlError):
    """Sandbox/infrastructure failure (missing arena image, Docker daemon down, exec failure)."""

    exit_code = 4


class ProviderError(RunectlError):
    """Provider call failed after exhausting retries."""

    exit_code = 5


class UsageError(RunectlError):
    """Usage/config error: bad flags, missing key, malformed challenge file."""

    exit_code = 6
