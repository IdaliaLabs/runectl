"""Serves recorded ``ExecResult``s for ``runectl replay``, with no daemon or side effects.

Results are returned strictly in recorded order; `replay --check` verifies the call sequence.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from runectl.config import SANDBOX_WORKDIR
from runectl.errors import SandboxError
from runectl.sandbox.base import ExecResult
from runectl.tools.dispatch import image_exec_output
from runectl.trace.events import FlagRederived, ToolResultEvent
from runectl.trace.reader import TraceReader

# Tools whose dispatch handler calls Sandbox.exec.
_EXEC_BACKED_TOOLS = frozenset({"run_command", "run_gdb", "view_image", "search_flag"})


def exec_results_from_trace(trace_path: Path, artifacts_dir: Path) -> list[ExecResult]:
    """Every ExecResult a replay must serve, in order: tool results and flag re-derivations.

    The queue is positional, so a missing entry would misalign all later ones.
    """
    results: list[ExecResult] = []
    for event in TraceReader(trace_path, artifacts_dir):
        payload = event.payload()
        if (
            isinstance(payload, ToolResultEvent)
            and payload.tool in _EXEC_BACKED_TOOLS
            and payload.kind != "blocked"
        ):
            results.append(
                ExecResult(
                    ok=payload.ok,
                    stdout=(
                        image_exec_output(payload.stdout, payload.image)
                        if payload.image
                        else payload.stdout
                    ),
                    stderr=payload.stderr,
                    exit_code=payload.exit_code,
                    duration_s=payload.duration_s,
                    truncated=payload.truncated,
                )
            )
        elif isinstance(payload, FlagRederived):
            # An errored re-derivation is served as a failed result, which keeps the queue aligned.
            results.append(
                ExecResult(
                    ok=not payload.errored and payload.exit_code == 0,
                    stdout=payload.stdout,
                    stderr=payload.stderr,
                    exit_code=payload.exit_code,
                    duration_s=payload.duration_s,
                    truncated=payload.truncated,
                )
            )
    return results


class ReplaySandbox:
    def __init__(self, exec_results: Sequence[ExecResult]) -> None:
        self._queue = list(exec_results)
        self._cursor = 0

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def exec(self, argv_or_script: str, *, timeout_s: int) -> ExecResult:
        if self._cursor >= len(self._queue):
            raise SandboxError("ReplaySandbox: exec called past the end of the recorded trace")
        result = self._queue[self._cursor]
        self._cursor += 1
        return result

    def write_file(self, rel_path: str, content: bytes) -> None:
        pass

    def put_inputs(self, files: Sequence[Path]) -> list[str]:
        return [f"{SANDBOX_WORKDIR}/{f.name}" for f in files]
