"""The trace event schema.

Each line of ``trace.jsonl`` is a versioned :class:`Event` carrying a typed
:class:`EventPayload` with its own ``event_type``.
"""

from __future__ import annotations

import base64
import contextlib
import re
from pathlib import Path
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, field_serializer, field_validator

from runectl.tools.results import ImagePart


class EventPayload(BaseModel):
    """Base for every typed event payload; see ``_ALL_PAYLOADS`` for the set."""

    # `extra="ignore"` so traces written with since-removed fields stay readable; a validation failure
    # would silently end the read.
    model_config = ConfigDict(frozen=True, extra="ignore")

    event_type: ClassVar[str] = ""


class RunStarted(EventPayload):
    event_type: ClassVar[str] = "run.started"

    challenge_name: str
    category: str
    model: str
    provider: str
    approval_policy: str
    max_steps: int
    network: str
    # The resolved thinking level. `thinking_clamped_from` is set only if the requested level differed.
    thinking_level: str = "off"
    thinking_clamped_from: str | None = None


class ChallengeLoaded(EventPayload):
    event_type: ClassVar[str] = "challenge.loaded"

    name: str
    category: str
    description_chars: int
    file_count: int
    flag_format: str | None = None


class TriageResult(EventPayload):
    event_type: ClassVar[str] = "triage.result"

    category: str
    commands: list[str]
    findings: dict[str, str]


class LlmRequest(EventPayload):
    event_type: ClassVar[str] = "llm.request"

    step: int
    model: str
    provider: str
    message_count: int
    cached_prefix: bool


class ToolCallSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    arguments: dict[str, Any]


class LlmResponse(EventPayload):
    event_type: ClassVar[str] = "llm.response"

    step: int
    model: str
    provider: str
    stop_reason: str
    text_chars: int
    tool_call: ToolCallSummary | None = None
    input_tokens: int
    output_tokens: int
    # See CostUpdated.
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float


class LlmThinking(EventPayload):
    """The model's reasoning for one step.

    A separate event so long text can spill to artifacts without bloating ``llm.response``.
    """

    event_type: ClassVar[str] = "llm.thinking"

    step: int
    text: str
    level: str
    truncated: bool = False


class ToolCall(EventPayload):
    event_type: ClassVar[str] = "tool.call"

    step: int
    tool: str
    arguments: dict[str, Any]


class ToolResultEvent(EventPayload):
    event_type: ClassVar[str] = "tool.result"

    step: int
    tool: str
    ok: bool
    kind: Literal["output", "error", "blocked"]
    stdout: str
    stderr: str
    exit_code: int | None = None
    duration_s: float
    truncated: bool
    image: ImagePart | None = None

    # Hex on disk: the writer's key redaction can match inside base64 and corrupt it.
    @field_serializer("image")
    def _image_to_hex(self, image: ImagePart | None) -> dict[str, str] | None:
        if image is None:
            return None
        return {"media_type": image.media_type, "data": base64.b64decode(image.data).hex()}

    @field_validator("image", mode="before")
    @classmethod
    def _image_from_hex(cls, value: Any) -> Any:
        if isinstance(value, dict):
            # An unresolved artifact note is not hex; it is kept as it is.
            with contextlib.suppress(ValueError):
                return {**value, "data": base64.b64encode(bytes.fromhex(value["data"])).decode()}
        return value


class ProgressScored(EventPayload):
    """Progress assessment of one tool call."""

    event_type: ClassVar[str] = "progress.scored"

    step: int
    family: str
    fingerprint: str
    delta: float
    signal: Literal["none", "low", "high"]


class BudgetBlocked(EventPayload):
    event_type: ClassVar[str] = "budget.blocked"

    step: int
    family: str
    reason: str


class StrategyShift(EventPayload):
    event_type: ClassVar[str] = "strategy.shift"

    step: int
    reason: str
    evidence_summary: str


class FlagCandidate(EventPayload):
    """A submitted flag and its ``provenance``."""

    event_type: ClassVar[str] = "flag.candidate"

    step: int
    flag: str
    how_found: str
    provenance_seq: int


class FlagReviewed(EventPayload):
    """A model's review verdict on one flag candidate."""

    event_type: ClassVar[str] = "flag.reviewed"

    step: int
    flag: str
    sound: bool
    reason: str


class FlagRederived(EventPayload):
    """A re-run of the cited command in the sandbox, with its result.

    Replay reads these with ``tool.result`` to keep its exec queue aligned. ``errored`` means exec
    raised instead of returning.
    """

    event_type: ClassVar[str] = "flag.rederived"

    step: int
    source_seq: int
    command: str
    matched: bool
    stdout: str
    stderr: str
    exit_code: int
    duration_s: float
    truncated: bool = False
    errored: bool = False


class ImageReread(EventPayload):
    """A second model call read a picture on its own, to check a flag seen in it."""

    event_type: ClassVar[str] = "image.reread"

    step: int
    source_seq: int
    text: str


class FlagDecision(EventPayload):
    event_type: ClassVar[str] = "flag.decision"

    step: int
    flag: str
    decision: Literal["finalized", "pending", "rejected"]
    reason: str
    # Who decided: the judge, or a later checker (operator or scoreboard).
    by: str = "judge"


class CostUpdated(EventPayload):
    event_type: ClassVar[str] = "cost.updated"

    step: int | None
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    # Cached tokens are billed at a lower rate; recording them lets `cost_usd` be re-derived.
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float
    cumulative_cost_usd: float


class BudgetExhausted(EventPayload):
    """The run hit its spend ceiling and stopped."""

    event_type: ClassVar[str] = "budget.exhausted"

    step: int
    limit_usd: float
    spent_usd: float


class ErrorEvent(EventPayload):
    event_type: ClassVar[str] = "error"

    step: int | None
    kind: str
    message: str
    recoverable: bool


class RunFinished(EventPayload):
    event_type: ClassVar[str] = "run.finished"

    outcome: Literal["solved", "candidate", "exhausted", "error", "stopped"]
    flag: str | None = None
    steps_used: int
    progress_steps: int
    blocked_steps: int
    cost_usd: float
    duration_s: float
    exit_code: int


_ALL_PAYLOADS: tuple[type[EventPayload], ...] = (
    ImageReread,
    RunStarted,
    ChallengeLoaded,
    TriageResult,
    LlmRequest,
    LlmResponse,
    LlmThinking,
    ToolCall,
    ToolResultEvent,
    ProgressScored,
    BudgetBlocked,
    StrategyShift,
    FlagCandidate,
    FlagReviewed,
    FlagRederived,
    FlagDecision,
    BudgetExhausted,
    CostUpdated,
    ErrorEvent,
    RunFinished,
)

EVENT_TYPES: dict[str, type[EventPayload]] = {cls.event_type: cls for cls in _ALL_PAYLOADS}


class Event(BaseModel):
    """The versioned envelope written to ``trace.jsonl``, one JSON object per line."""

    model_config = ConfigDict(frozen=True)

    v: Literal[1] = 1
    run_id: str
    seq: int
    ts: float
    type: str
    data: dict[str, Any]

    def payload(self) -> EventPayload:
        """Validate ``data`` into its payload model, replacing spilled fields with placeholders first."""
        model = EVENT_TYPES.get(self.type)
        if model is None:
            raise ValueError(f"unknown event type: {self.type!r}")
        return model.model_validate(describe_artifact_refs(self.data))


def _is_artifact_ref(value: Any) -> bool:
    # Tool arguments come from the model, so a name that is not a digest could point anywhere.
    return (
        isinstance(value, dict)
        and "bytes" in value
        and re.fullmatch(r"[0-9a-f]{64}", str(value.get("$artifact"))) is not None
    )


def describe_artifact_refs(data: Any) -> Any:
    """Replace unresolved spill references with a readable note.

    For callers without the artifacts directory; a reference dict would fail `str` field validation.
    """
    if _is_artifact_ref(data):
        return f"<{data['bytes']} bytes in artifacts/{data['$artifact']}.txt>"
    if isinstance(data, dict):
        return {k: describe_artifact_refs(v) for k, v in data.items()}
    if isinstance(data, list):
        return [describe_artifact_refs(v) for v in data]
    return data


def resolve_artifact_refs(data: Any, artifacts_dir: Path) -> Any:
    """Restore spilled strings from ``artifacts/``, using the placeholder for a missing file."""
    if _is_artifact_ref(data):
        path = artifacts_dir / f"{data['$artifact']}.txt"
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return describe_artifact_refs(data)
    if isinstance(data, dict):
        return {k: resolve_artifact_refs(v, artifacts_dir) for k, v in data.items()}
    if isinstance(data, list):
        return [resolve_artifact_refs(v, artifacts_dir) for v in data]
    return data
