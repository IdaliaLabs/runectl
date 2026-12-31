"""The sandbox boundary: the loop knows only this Protocol and :class:`ExecResult`, never Docker."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field


class ExecResult(BaseModel):
    """Structured result of a command execution."""

    model_config = ConfigDict(frozen=True)

    ok: bool
    stdout: str
    stderr: str
    exit_code: int | None
    duration_s: float
    truncated: bool = False


# The name the agent reaches a locally hosted challenge service by.
SERVICE_HOST = "target"


class ServiceSpec(BaseModel):
    """A challenge's own server, run beside the agent's container.

    ``directory`` usually includes the flag, so it is copied to the service container only.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    command: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    directory: Path


@runtime_checkable
class Sandbox(Protocol):
    def start(self) -> None: ...

    def exec(self, argv_or_script: str, *, timeout_s: int) -> ExecResult: ...

    def write_file(self, rel_path: str, content: bytes) -> None: ...

    def put_inputs(self, files: Mapping[str, Path]) -> None:
        """Copy host files in, each to the given path below the working directory."""
        ...

    def stop(self) -> None: ...


@contextmanager
def sandbox_session(sandbox: Sandbox) -> Iterator[Sandbox]:
    """Guarantee ``stop()`` runs, including when ``start()`` fails after creating a container."""
    try:
        sandbox.start()
        yield sandbox
    finally:
        sandbox.stop()
