"""The one mutable run state, owned by the loop.

Collaborators take what they need and return values the loop applies; none mutate ``RunState``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from runectl.categories.schema import Category
from runectl.flags.judge import ToolObservation
from runectl.providers.base import Message
from runectl.providers.registry import ModelInfo, ProviderName
from runectl.sandbox.base import ServiceSpec


class Challenge(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    category: str
    description: str
    files: tuple[Path, ...] = ()
    flag_format: str | None = None
    service: ServiceSpec | None = None
    # A hint, or what an earlier run established. Shown to the model as the operator's words.
    notes: str = ""


@dataclass
class RunState:
    challenge: Challenge
    category: Category
    model: ModelInfo
    provider_name: ProviderName
    approval_policy: str
    max_steps: int

    history: list[Message] = field(default_factory=list)
    tool_observations: list[ToolObservation] = field(default_factory=list)

    step: int = 0
    cost_usd: float = 0.0
    # Steps that found something new; reported in `run.json` and used by `runectl bench`.
    progress_steps: int = 0
    blocked_steps: int = 0

    flag: str | None = None
