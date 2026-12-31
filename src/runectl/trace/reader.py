"""Lazy, ordered trace reader that resolves spilled artifact references.

Reading stops at the first unparseable line (a killed run can truncate the last one).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from pydantic import ValidationError

from runectl.trace.events import Event, resolve_artifact_refs
from runectl.trace.store import RunManifest, Store


class TraceReader:
    def __init__(self, path: Path, artifacts_dir: Path) -> None:
        self._path = path
        self._artifacts_dir = artifacts_dir

    def __iter__(self) -> Iterator[Event]:
        if not self._path.exists():
            return
        # Decode per line inside the try: a torn write can split a multi-byte character.
        with self._path.open("rb") as fh:
            for raw in fh:
                try:
                    stripped = raw.decode("utf-8").strip()
                    if not stripped:
                        continue
                    event = Event.model_validate_json(stripped)
                    # Restore spilled fields before validating; a reference dict would fail validation.
                    event = event.model_copy(
                        update={"data": resolve_artifact_refs(event.data, self._artifacts_dir)}
                    )
                    event.payload()  # validate data against its registered model too
                except (ValidationError, ValueError, UnicodeDecodeError):
                    return
                yield event

def load_run(run_id: str, *, store: Store | None = None) -> tuple[RunManifest, Iterator[Event]]:
    """Return ``(manifest, events)`` for a run, ordered by ``seq``."""
    store = store or Store()
    manifest = store.read_manifest(run_id)
    reader = TraceReader(store.trace_path(run_id), store.artifacts_dir(run_id))
    return manifest, iter(reader)
