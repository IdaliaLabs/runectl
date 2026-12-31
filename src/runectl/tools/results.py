"""Structured tool results."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class ImagePart(BaseModel):
    """A picture sent to the model alongside a tool result."""

    model_config = ConfigDict(frozen=True)

    media_type: str
    data: str  # base64

    @property
    def data_uri(self) -> str:
        return f"data:{self.media_type};base64,{self.data}"


class ToolResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    kind: Literal["output", "error", "blocked"]
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    duration_s: float = 0.0
    truncated: bool = False
    # The shell command actually run. `run_gdb` and `search_flag` build theirs in dispatch, and
    # re-derivation must re-run exactly that.
    shell_command: str = ""
    image: ImagePart | None = None
