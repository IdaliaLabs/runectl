"""A spilled tool output must not break reading the trace back."""

from __future__ import annotations

from pathlib import Path

from runectl.config import ARTIFACT_SPILL_THRESHOLD_BYTES
from runectl.trace.events import RunStarted, ToolCall, ToolResultEvent, resolve_artifact_refs
from runectl.trace.reader import TraceReader
from runectl.trace.writer import TraceWriter

_BIG = "A" * (ARTIFACT_SPILL_THRESHOLD_BYTES + 5_000)

_STARTED = RunStarted(
    challenge_name="c", category="misc", model="claude-sonnet-5", provider="anthropic",
    approval_policy="gated", max_steps=5, network="none",
)


def _write(tmp_path: Path) -> tuple[Path, Path]:
    trace, artifacts = tmp_path / "trace.jsonl", tmp_path / "artifacts"
    with TraceWriter(run_id="r", path=trace, artifacts_dir=artifacts) as w:
        w.emit(_STARTED)
        w.emit(ToolResultEvent(
            step=1, tool="run_command", ok=True, kind="output",
            stdout=_BIG, stderr="", exit_code=0, duration_s=0.1, truncated=False,
        ))
        # Events after the spill must still be readable.
        w.emit(ToolCall(step=2, tool="run_command", arguments={"command": "echo done"}))
    return trace, artifacts


def test_the_reader_does_not_stop_at_a_spilled_event(tmp_path: Path) -> None:
    trace, artifacts = _write(tmp_path)
    events = list(TraceReader(trace, artifacts))
    assert [e.type for e in events] == ["run.started", "tool.result", "tool.call"], (
        "the reader stopped at the spilled event and silently dropped the rest"
    )


def test_the_reader_restores_the_spilled_content(tmp_path: Path) -> None:
    trace, artifacts = _write(tmp_path)
    result = [e for e in TraceReader(trace, artifacts) if e.type == "tool.result"][0]
    payload = result.payload()
    assert isinstance(payload, ToolResultEvent)
    assert payload.stdout == _BIG, "a resolved artifact must be byte-identical to what ran"


def test_payload_survives_an_unresolved_spill(tmp_path: Path) -> None:
    """At emit time there is no artifacts dir, so a placeholder is returned instead of raising."""
    seen = []
    trace, artifacts = tmp_path / "t.jsonl", tmp_path / "a"
    with TraceWriter(run_id="r", path=trace, artifacts_dir=artifacts, on_emit=seen.append) as w:
        w.emit(_STARTED)
        w.emit(ToolResultEvent(
            step=1, tool="run_command", ok=True, kind="output",
            stdout=_BIG, stderr="", exit_code=0, duration_s=0.1, truncated=False,
        ))

    payload = seen[-1].payload()
    assert isinstance(payload, ToolResultEvent)
    assert payload.stdout.startswith("<") and "bytes in artifacts/" in payload.stdout


def test_a_reference_the_model_wrote_is_not_followed(tmp_path: Path) -> None:
    (tmp_path / "private.txt").write_text("secret")
    crafted = {"$artifact": str(tmp_path / "private"), "bytes": 6}
    assert resolve_artifact_refs({"arguments": crafted}, tmp_path / "a") == {"arguments": crafted}
