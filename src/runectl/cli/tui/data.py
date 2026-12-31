"""Read-only data access for the TUI: runs, traces, pending flags.

Everything here reads through the same `Store`/`TraceReader` any
other `cli/` command uses (`runs_cmd.py`, `flag_cmd.py`) — no engine coupling,
no new storage format. The TUI never mutates a run directly; approving a flag
or launching a run goes through a subprocess (`runner_proc.py`,
`actions.py`), exactly like a human typing the equivalent command would.
"""

from __future__ import annotations

import time
from collections.abc import Collection
from dataclasses import dataclass

from pydantic import ValidationError

from runectl.cli.flag_cmd import PendingCandidate, pending_candidates
from runectl.errors import SandboxError
from runectl.providers.keys import list_keys
from runectl.sandbox import arena_build
from runectl.sandbox.docker import ARENA_IMAGE
from runectl.trace.events import Event
from runectl.trace.reader import TraceReader
from runectl.trace.store import RunManifest, Store


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    challenge_name: str
    category: str
    model: str
    outcome: str | None
    cost_usd: float
    steps_used: int
    thinking_level: str
    # `outcome` or, for a manifest with none, "running" / "interrupted".
    display_outcome: str = ""
    started_at: float = 0.0
    flag: str | None = None


@dataclass(frozen=True)
class Readiness:
    docker_ok: bool
    docker_error: str | None
    arena_present: bool
    arena_stale: bool
    arena_tag: str
    keys: dict[str, bool]


def readiness() -> Readiness:
    """Docker, arena image and key presence. Blocks on the Docker socket, so
    callers run it off the UI thread."""
    keys = list_keys()
    try:
        status = arena_build.inspect()
    except SandboxError as exc:
        return Readiness(False, str(exc), False, False, ARENA_IMAGE, keys)
    return Readiness(True, None, status.present, status.stale, status.tag, keys)


# A manifest with no outcome and a trace untouched for this long belongs to a
# process that died.
INTERRUPTED_AFTER_S = 600.0


def display_outcome(store: Store, manifest: RunManifest, *, live: bool, now: float | None = None) -> str:
    if manifest.outcome is not None:
        return str(manifest.outcome)
    if live:
        return "running"
    try:
        mtime = store.trace_path(manifest.run_id).stat().st_mtime
    except OSError:
        return "interrupted"
    current = time.time() if now is None else now
    return "interrupted" if current - mtime > INTERRUPTED_AFTER_S else "running"


def format_age(seconds: float) -> str:
    """Compact relative age: `now`, `3m`, `2h`, `5d`, `8w`."""
    if seconds < 60:
        return "now"
    for unit, size in (("w", 604800), ("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{int(seconds // size)}{unit}"
    return "now"


def list_runs_fresh(
    store: Store, *, limit: int = 100, live: Collection[str] = ()
) -> list[RunSummary]:
    """Straight from `runs/` on disk (D3: the index is derived, never
    authoritative) — used by the TUI so a run it just launched shows up
    immediately, without needing `index rebuild` first. Bounded to the most
    recent `limit` runs since it reads one manifest per run. `live` holds the
    run ids this session is still driving.
    """
    run_ids = sorted(store.list_run_ids(), reverse=True)[:limit]
    summaries: list[RunSummary] = []
    for run_id in run_ids:
        manifest = read_manifest(store, run_id)
        if manifest is None:
            continue
        summaries.append(
            RunSummary(
                run_id=manifest.run_id,
                challenge_name=manifest.challenge_name,
                category=manifest.category,
                model=manifest.model,
                outcome=manifest.outcome,
                cost_usd=manifest.cost_usd,
                steps_used=manifest.steps_used,
                thinking_level=manifest.thinking_level,
                display_outcome=display_outcome(store, manifest, live=run_id in live),
                started_at=manifest.started_at,
                flag=manifest.flag,
            )
        )
    return summaries


def read_manifest(store: Store, run_id: str) -> RunManifest | None:
    try:
        return store.read_manifest(run_id)
    except (FileNotFoundError, ValidationError, ValueError):
        return None


def read_events(store: Store, run_id: str) -> list[Event]:
    return list(TraceReader(store.trace_path(run_id), store.artifacts_dir(run_id)))


def read_pending(store: Store, run_id: str) -> list[PendingCandidate]:
    return pending_candidates(read_events(store, run_id))
