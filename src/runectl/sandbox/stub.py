"""In-process fake sandbox for tests: commands are answered from a scripted lookup table."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from runectl.sandbox.base import ExecResult


def ok(stdout: str = "", *, stderr: str = "", exit_code: int = 0, duration_s: float = 0.01) -> ExecResult:
    """A successful scripted :class:`ExecResult`."""
    return ExecResult(
        ok=True, stdout=stdout, stderr=stderr, exit_code=exit_code,
        duration_s=duration_s,
    )


def failed(stderr: str = "", *, exit_code: int = 1, duration_s: float = 0.01) -> ExecResult:
    return ExecResult(
        ok=False, stdout="", stderr=stderr, exit_code=exit_code,
        duration_s=duration_s,
    )


class StubSandbox:
    """Implements the :class:`~runectl.sandbox.base.Sandbox` protocol structurally."""

    def __init__(
        self,
        *,
        script: Mapping[str, ExecResult] | None = None,
        default: ExecResult | None = None,
    ) -> None:
        self._fs: dict[str, bytes] = {}
        self._script: dict[str, ExecResult] = dict(script or {})
        self._default = default or ok()
        self._started = False

    def start(self) -> None:
        self._started = True

    def stop(self) -> None:
        self._started = False

    def _require_started(self) -> None:
        if not self._started:
            raise RuntimeError("StubSandbox: exec/write/read before start()")

    def exec(self, argv_or_script: str, *, timeout_s: int) -> ExecResult:
        self._require_started()
        return self._script.get(argv_or_script, self._default)

    def write_file(self, rel_path: str, content: bytes) -> None:
        self._require_started()
        self._fs[rel_path] = content

    def put_inputs(self, files: Mapping[str, Path]) -> None:
        self._require_started()
        for name, file in files.items():
            self._fs[name] = file.read_bytes()
