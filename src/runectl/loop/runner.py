"""The loop: decide, run one tool call, observe.

Every branch emits a trace event and nothing here prints. `progress.tracker` scores steps and
`flags.judge` decides submitted flags; the loop applies what they return.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

from runectl.categories.schema import Category
from runectl.config import DEFAULT_MAX_COST_USD
from runectl.errors import ProviderError, RunectlError, SandboxError, UsageError
from runectl.flags.judge import ApprovalPolicy, FlagJudge, ToolObservation, parse_seq
from runectl.loop import nudges
from runectl.loop.context import ContextBuilder, build_system_prompt
from runectl.loop.state import Challenge, RunState
from runectl.loop.triage import triage as run_triage
from runectl.progress.tracker import ProgressTracker
from runectl.providers.base import Message, Provider, ToolCallRequest, complete_with_retry
from runectl.providers.cost import CostLedger
from runectl.providers.registry import ModelInfo, ThinkingLevel, resolve_thinking_level
from runectl.sandbox.base import SERVICE_HOST, Sandbox
from runectl.tools.dispatch import ToolDispatcher
from runectl.tools.results import ImagePart
from runectl.tools.schema import TOOLS
from runectl.trace.events import (
    BudgetBlocked,
    BudgetExhausted,
    ChallengeLoaded,
    CostUpdated,
    ErrorEvent,
    FlagCandidate,
    FlagDecision,
    FlagRederived,
    ImageReread,
    LlmRequest,
    LlmResponse,
    LlmThinking,
    ProgressScored,
    RunFinished,
    RunStarted,
    StrategyShift,
    ToolCall,
    ToolCallSummary,
    ToolResultEvent,
    TriageResult,
)
from runectl.trace.writer import TraceWriter

# Output budget per reply, thinking included. Kept under ~21K: above that one provider SDK refuses a
# non-streaming request.
DEFAULT_MAX_TOKENS = 16_000

# Stop reasons meaning "hit the output limit" and "declined to answer"; adapters normalize to these.
_CUT_OFF_REASONS = frozenset({"max_tokens", "MAX_TOKENS"})
_REFUSAL_REASONS = frozenset({"refusal", "SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"})

# Replies in a row with no tool call before the run ends.
_MAX_SILENT_REPLIES = 3

# Display cap for thinking text. Spilling it to an artifact would put a dict in a `str` field and
# fail validation on read.
_MAX_THINKING_CHARS = 8_000


def _command_text(arguments: dict[str, object]) -> str:
    """The part of a tool call that carries the idea, for classification; the whole argument blob for
    unknown tools.
    """
    for key in ("command", "flag_pattern", "binary_path", "filename"):
        value = arguments.get(key)
        if isinstance(value, str) and value:
            extra = arguments.get("gdb_commands")
            if key == "binary_path" and isinstance(extra, list):
                return f"gdb {value} " + " ".join(str(c) for c in extra)
            return value
    return " ".join(str(v) for v in arguments.values())

def _combined_output(result: object) -> str:
    """What the model sees from a tool result: stdout, stderr, and a note on a nonzero exit."""
    stdout = str(getattr(result, "stdout", "") or "")
    stderr = str(getattr(result, "stderr", "") or "")
    exit_code = getattr(result, "exit_code", None)
    parts = [p for p in (stdout, stderr) if p]
    if exit_code not in (None, 0):
        parts.append(f"[exit code {exit_code}]")
    return "\n".join(parts)


Outcome = Literal["solved", "candidate", "exhausted", "error", "stopped"]
Decision = Literal["finalized", "pending", "rejected"]


# Asked about every flag the judge finalizes or holds. Returns (correct, who says so),
# or None to leave the judge's decision as it is.
Verify = Callable[[str, str, str], tuple[bool, str] | None]


class StopSignal:
    """Ends runs from another thread: a flag to poll, and callbacks to cut work short."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._callbacks: list[Callable[[], None]] = []
        self._lock = threading.Lock()

    def is_set(self) -> bool:
        return self._event.is_set()

    def on_stop(self, callback: Callable[[], None]) -> None:
        with self._lock:
            self._callbacks.append(callback)

    def trigger(self) -> None:
        with self._lock:
            self._event.set()
            callbacks, self._callbacks = self._callbacks, []
        for callback in callbacks:
            callback()


def _error_kind(exc: RunectlError) -> str:
    """The `error` event's `kind`, from the exception that ended the run."""
    if isinstance(exc, SandboxError):
        return "sandbox"
    if isinstance(exc, ProviderError):
        return "provider"
    if isinstance(exc, UsageError):
        return "usage"
    return "error"


@dataclass(frozen=True)
class RunOutcome:
    outcome: Outcome
    flag: str | None
    exit_code: int
    steps_used: int
    cost_usd: float
    # Copied into run.json as well as the run.finished event.
    progress_steps: int = 0
    blocked_steps: int = 0
    # The resolved (post-clamp) level, copied into run.json.
    thinking_level: str = "off"
    # Held only because nothing better turned up: any other held flag comes first.
    suspect: bool = False


class Runner:
    def __init__(
        self,
        *,
        challenge: Challenge,
        category: Category,
        model: ModelInfo,
        provider: Provider,
        sandbox: Sandbox,
        writer: TraceWriter,
        approval_policy: ApprovalPolicy = "gated",
        max_cost_usd: float = DEFAULT_MAX_COST_USD,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        triage_override: TriageResult | None = None,
        ledger: CostLedger | None = None,
        context: ContextBuilder | None = None,
        thinking: ThinkingLevel = "off",
        verify: Verify | None = None,
        stop: StopSignal | None = None,
    ) -> None:
        self._verify = verify
        self._stop = stop
        self._known_wrong: dict[str, str] = {}
        self._provider = provider
        self._sandbox = sandbox
        self._writer = writer
        self._max_tokens = max_tokens
        # Resolved here so `run` and `bench run` clamp alike. `_thinking_requested` only reports a clamp.
        self._thinking_requested = thinking
        self._thinking_level, self._thinking_clamped = resolve_thinking_level(model, thinking)
        # 0 disables the ceiling.
        self._max_cost_usd = max_cost_usd
        self._triage_override = triage_override
        self._dispatcher = ToolDispatcher(sandbox, supports_images=model.supports_images)
        self._pictures: dict[int, ImagePart] = {}  # by observation seq
        # The judge gets the sandbox (to re-derive), the description (to spot a lure)
        # and the flag format.
        self._judge = FlagJudge(
            approval_policy=approval_policy,
            flag_format=challenge.flag_format,
            description=challenge.description,
            sandbox=sandbox,
        )
        self._progress = ProgressTracker(category=category)
        # A caller passes a ledger and context to cost utility calls with the main loop's.
        self._ledger = ledger if ledger is not None else CostLedger()
        self._context = context if context is not None else ContextBuilder()
        self.state = RunState(
            challenge=challenge,
            category=category,
            model=model,
            provider_name=model.provider,
            approval_policy=approval_policy,
            max_steps=category.step_limit,
        )

    def run(self) -> RunOutcome:
        state = self.state
        started = time.monotonic()

        self._writer.emit(
            RunStarted(
                challenge_name=state.challenge.name,
                category=state.category.name,
                model=state.model.id,
                provider=state.provider_name,
                approval_policy=state.approval_policy,
                max_steps=state.max_steps,
                network=state.category.network,
                thinking_level=self._thinking_level,
                thinking_clamped_from=(
                    self._thinking_requested if self._thinking_clamped else None
                ),
            )
        )
        self._writer.emit(
            ChallengeLoaded(
                name=state.challenge.name,
                category=state.challenge.category,
                description_chars=len(state.challenge.description),
                file_count=len(state.challenge.files),
                flag_format=state.challenge.flag_format,
            )
        )

        # A run must always end with a terminal event and run.json; this catches everything the inner
        # handlers do not.
        try:
            return self._execute(state, started)
        except RunectlError as exc:
            if self._stopped():
                return self._finish(started, outcome="stopped", exit_code=130)
            self._writer.emit(
                ErrorEvent(
                    step=state.step or None, kind=_error_kind(exc),
                    message=str(exc), recoverable=False,
                )
            )
            return self._finish(started, outcome="error", exit_code=exc.exit_code)
        except Exception as exc:  # last resort: an unexpected error is still a finished run
            if self._stopped():
                return self._finish(started, outcome="stopped", exit_code=130)
            self._writer.emit(
                ErrorEvent(step=state.step or None, kind="internal", message=repr(exc), recoverable=False)
            )
            return self._finish(started, outcome="error", exit_code=1)

    def _stopped(self) -> bool:
        return self._stop is not None and self._stop.is_set()

    def _execute(self, state: RunState, started: float) -> RunOutcome:
        if state.challenge.files:
            try:
                self._sandbox.put_inputs(state.challenge.inputs())
            except SandboxError as exc:
                self._writer.emit(ErrorEvent(step=None, kind="sandbox", message=str(exc), recoverable=False))
                return self._finish(started, outcome="error", exit_code=4)

        # Replay supplies the recorded triage result: triage's individual exec calls are not traced.
        triage_result = self._triage_override or run_triage(self._sandbox, state.category)
        self._writer.emit(triage_result)

        system_prompt = build_system_prompt(state.category)
        initial_lines = "\n".join(f"$ {cmd}\n{output}" for cmd, output in triage_result.findings.items())
        flag_format = (
            f"FLAG FORMAT (regex the whole flag must match): {state.challenge.flag_format}\n"
            if state.challenge.flag_format
            else ""
        )
        service = state.challenge.service
        target = (
            f"TARGET: the challenge service is running at host {SERVICE_HOST}, port {service.port}\n"
            if service
            else ""
        )
        notes = f"NOTES FROM THE OPERATOR:\n{state.challenge.notes}\n\n" if state.challenge.notes else ""
        initial_content = (
            f"CHALLENGE: {state.challenge.name}\n"
            f"CATEGORY: {state.challenge.category}\n"
            f"{flag_format}"
            f"{target}"
            f"DESCRIPTION:\n{state.challenge.description}\n\n"
            f"{notes}"
            f"TRIAGE FINDINGS:\n{initial_lines}"
        )
        state.history.append(Message(role="user", content=initial_content))

        outcome: Outcome = "exhausted"
        exit_code = 3
        silent_replies = 0

        for step in range(1, state.max_steps + 1):
            if self._stopped():
                outcome, exit_code = "stopped", 130
                break
            # Stop before the next paid call once total spend, utility calls included, crosses the ceiling.
            if self._max_cost_usd > 0 and self._ledger.total_usd >= self._max_cost_usd:
                state.cost_usd = self._ledger.total_usd
                self._writer.emit(
                    BudgetExhausted(
                        step=state.step, limit_usd=self._max_cost_usd, spent_usd=state.cost_usd
                    )
                )
                outcome, exit_code = "exhausted", 3
                break
            state.step = step
            # No-op until the history is large enough.
            state.history = self._context.maybe_compact(state.history)
            self._writer.emit(
                LlmRequest(
                    step=step,
                    model=state.model.id,
                    provider=state.provider_name,
                    message_count=len(state.history),
                    cached_prefix=state.model.supports_prompt_cache,
                )
            )
            try:
                completion = complete_with_retry(
                    self._provider,
                    state.model,
                    self._ledger,
                    system=system_prompt,
                    messages=state.history,
                    tools=TOOLS,
                    max_tokens=self._max_tokens,
                    thinking=self._thinking_level,
                )
            except ProviderError as exc:
                self._writer.emit(ErrorEvent(step=step, kind="provider", message=str(exc), recoverable=False))
                outcome, exit_code = "error", 5
                break

            state.cost_usd = self._ledger.total_usd
            last_cost = self._ledger.entries[-1].cost_usd if self._ledger.entries else 0.0
            self._writer.emit(
                CostUpdated(
                    step=step,
                    provider=state.provider_name,
                    model=state.model.id,
                    input_tokens=completion.usage.input_tokens,
                    output_tokens=completion.usage.output_tokens,
                    cache_read_tokens=completion.usage.cache_read_tokens,
                    cache_write_tokens=completion.usage.cache_write_tokens,
                    cost_usd=last_cost,
                    cumulative_cost_usd=state.cost_usd,
                )
            )

            # Emitted before llm.response so a timeline shows reasoning first; skipped when there is no text.
            if completion.thinking_text:
                thinking_text = completion.thinking_text
                truncated = len(thinking_text) > _MAX_THINKING_CHARS
                if truncated:
                    thinking_text = thinking_text[:_MAX_THINKING_CHARS]
                self._writer.emit(
                    LlmThinking(
                        step=step, text=thinking_text, level=self._thinking_level, truncated=truncated
                    )
                )

            tool_call_summary = None
            if completion.tool_calls:
                first = completion.tool_calls[0]
                tool_call_summary = ToolCallSummary(name=first.name, arguments=first.arguments)
            self._writer.emit(
                LlmResponse(
                    step=step,
                    model=state.model.id,
                    provider=state.provider_name,
                    stop_reason=completion.stop_reason,
                    text_chars=len(completion.text),
                    tool_call=tool_call_summary,
                    input_tokens=completion.usage.input_tokens,
                    output_tokens=completion.usage.output_tokens,
                    cache_read_tokens=completion.usage.cache_read_tokens,
                    cache_write_tokens=completion.usage.cache_write_tokens,
                    cost_usd=last_cost,
                )
            )
            if completion.stop_reason in _REFUSAL_REASONS:
                # Sending the same conversation again gets the same answer, so the run does not nudge forever.
                self._writer.emit(
                    ErrorEvent(
                        step=step,
                        kind="refusal",
                        message=(
                            f"{state.model.id} declined to continue ({completion.stop_reason}). "
                            "Another model may accept the challenge."
                        ),
                        recoverable=False,
                    )
                )
                outcome, exit_code = "error", 5
                break

            cut_off = completion.stop_reason in _CUT_OFF_REASONS
            if cut_off:
                # A tool call in a cut-off reply can be missing its last argument or
                # half of a script, so it is dropped rather than run.
                completion = completion.model_copy(update={"tool_calls": ()})
            state.history.append(
                Message(
                    role="assistant",
                    content=completion.text,
                    tool_calls=completion.tool_calls,
                    thinking_blocks=() if cut_off else completion.thinking_blocks,
                )
            )

            if not completion.tool_calls:
                silent_replies += 1
                if silent_replies >= _MAX_SILENT_REPLIES:
                    break
                if cut_off:
                    nudge = nudges.reply_cut_off()
                elif nudges.looks_like_approval_seeking(completion.text):
                    nudge = nudges.act_dont_ask()
                else:
                    nudge = nudges.no_tool_call()
                state.history.append(Message(role="user", content=nudge))
                continue
            silent_replies = 0

            # One tool call per step. Extras are rejected but still get a result message, which some providers
            # require for every call.
            primary, *extras = completion.tool_calls
            for extra in extras:
                self._writer.emit(
                    ToolResultEvent(
                        step=step, tool=extra.name, ok=False, kind="blocked",
                        stdout="", stderr="rejected: only one tool call is executed per step",
                        duration_s=0.0, truncated=False,
                    )
                )
                state.blocked_steps += 1
                state.history.append(
                    Message(
                        role="tool", tool_call_id=extra.id, tool_name=extra.name,
                        content="blocked: only one tool call is executed per step",
                    )
                )

            if primary.name == "submit_flag":
                decision = self._handle_submit_flag(step, primary, state)
                if decision == "finalized":
                    outcome, exit_code = "solved", 0
                    break
                if decision == "pending":
                    # The candidate passed the unconditional checks but not the auto-finalize bar:
                    # exit 2 and leave it for `runectl flag approve`.
                    outcome, exit_code = "candidate", 2
                    break
                continue

            # Budgets block before execution. write_file is setup, not an attempt, so it is exempt
            # from budgets and scoring.
            command_text = _command_text(primary.arguments)
            is_hypothesis = primary.name != "write_file"
            verdict = self._progress.check_budget(command_text) if is_hypothesis else None
            if verdict is not None and verdict.blocked:
                self._writer.emit(
                    BudgetBlocked(step=step, family=verdict.family, reason=verdict.reason)
                )
                state.blocked_steps += 1
                # A blocked step counts toward the no-progress run, or a forced shift could never fire.
                self._progress.note_blocked(verdict.family, verdict.reason, step=step)
                state.history.append(
                    Message(
                        role="tool", tool_call_id=primary.id, tool_name=primary.name,
                        content=f"blocked: {verdict.reason}",
                    )
                )
                shift = self._progress.due_shift()
                if shift:
                    self._writer.emit(
                        StrategyShift(step=step, reason="budget", evidence_summary=shift)
                    )
                    state.history.append(Message(role="user", content=shift))
                continue

            self._writer.emit(ToolCall(step=step, tool=primary.name, arguments=primary.arguments))
            result = self._dispatcher.dispatch(primary.name, primary.arguments)
            self._writer.emit(
                ToolResultEvent(
                    step=step, tool=primary.name, ok=result.ok, kind=result.kind,
                    stdout=result.stdout, stderr=result.stderr, exit_code=result.exit_code,
                    duration_s=result.duration_s, truncated=result.truncated, image=result.image,
                )
            )
            combined_output = _combined_output(result)
            observation_seq = self._writer.seq
            if result.image is not None:
                self._pictures[observation_seq] = result.image
            state.tool_observations.append(
                ToolObservation(
                    seq=observation_seq,
                    stdout=result.stdout,
                    stderr=result.stderr,
                    # Kept so the judge can tell a discovery from an echo. ensure_ascii=False keeps non-ASCII
                    # literals matchable.
                    command=json.dumps(
                        {k: v for k, v in primary.arguments.items() if k != "reasoning"},
                        sort_keys=True, default=str, ensure_ascii=False,
                    ),
                    tool=primary.name,
                    shell_command=result.shell_command,
                    duration_s=result.duration_s,
                )
            )
            rendered = (
                self._context.render_tool_output(combined_output, step=step)
                or "(no output, exit code 0)"
            )
            # Every result carries its seq number, which the model cites as provenance.
            state.history.append(
                Message(
                    role="tool",
                    tool_call_id=primary.id,
                    tool_name=primary.name,
                    content=f"[observation seq={observation_seq}]\n{rendered}",
                    images=(result.image,) if result.image else (),
                )
            )

            # Progress means new information, not a zero exit code. write_file emits a neutral event: one
            # progress.scored per tool call.
            if is_hypothesis:
                assessment = self._progress.record(
                    command_text, combined_output, ok=result.ok, step=step
                )
                self._writer.emit(
                    ProgressScored(
                        step=step, family=assessment.family, fingerprint=assessment.fingerprint,
                        delta=assessment.delta, signal=assessment.signal,
                    )
                )
                if assessment.progressed:
                    state.progress_steps += 1
            else:
                self._progress.note_file_written(str(primary.arguments.get("filename", "")))
                self._writer.emit(
                    ProgressScored(step=step, family="write", fingerprint="", delta=0.0, signal="none")
                )
            if result.kind == "blocked":
                state.blocked_steps += 1

            shift_text = self._progress.due_shift()
            if shift_text:
                self._writer.emit(
                    StrategyShift(
                        step=step,
                        reason=self._progress.shift_reason_kind,
                        evidence_summary=shift_text,
                    )
                )
                state.history.append(Message(role="user", content=shift_text))

        return self._finish(started, outcome=outcome, exit_code=exit_code)

    def _handle_submit_flag(self, step: int, call: ToolCallRequest, state: RunState) -> Decision:
        """Judge one candidate flag and apply the verdict."""
        # Strip so a stray shell newline is not stored or compared.
        flag = str(call.arguments.get("flag", "")).strip()
        how_found = str(call.arguments.get("how_found", ""))
        provenance = str(call.arguments.get("provenance", ""))
        if flag in self._known_wrong:
            state.history.append(
                Message(
                    role="tool", tool_call_id=call.id, tool_name=call.name,
                    content=f"rejected: {self._known_wrong[flag]}",
                )
            )
            return "rejected"
        fallback_seq = self._writer.seq + 1
        self._read_again(step, parse_seq(provenance), state)
        verdict = self._judge.judge(
            flag=flag,
            history=state.tool_observations,
            fallback_seq=fallback_seq,
            provenance=provenance,
        )
        self._writer.emit(
            FlagCandidate(step=step, flag=flag, how_found=how_found, provenance_seq=verdict.provenance_seq)
        )
        # Recorded because ReplaySandbox serves exec results in order.
        if verdict.rederivation is not None:
            rederived = verdict.rederivation
            self._writer.emit(
                FlagRederived(
                    step=step,
                    source_seq=rederived.source_seq,
                    command=rederived.command,
                    matched=rederived.matched,
                    stdout=rederived.stdout,
                    stderr=rederived.stderr,
                    exit_code=rederived.exit_code,
                    duration_s=rederived.duration_s,
                    truncated=rederived.truncated,
                    errored=rederived.errored,
                )
            )
        self._writer.emit(
            FlagDecision(step=step, flag=flag, decision=verdict.decision, reason=verdict.reason)
        )
        if verdict.decision == "rejected":
            if verdict.suspect:
                state.suspect = flag
            # A rejection is feedback: the run continues.
            state.history.append(
                Message(
                    role="tool", tool_call_id=call.id, tool_name=call.name,
                    content=f"rejected: {verdict.reason}",
                )
            )
            return "rejected"
        final: Decision = verdict.decision
        answer = self._verify(flag, verdict.decision, verdict.reason) if self._verify else None
        if answer is not None:
            correct, by = answer
            final = "finalized" if correct else "rejected"
            reason = f"{by} says it is {'correct' if correct else 'wrong'}"
            self._writer.emit(FlagDecision(step=step, flag=flag, decision=final, reason=reason, by=by))
            if not correct:
                self._known_wrong[flag] = (
                    f"{reason}. Something in the derivation is off: re-check it against the "
                    "challenge, then keep solving."
                )
                state.history.append(
                    Message(
                        role="tool", tool_call_id=call.id, tool_name=call.name,
                        content=f"rejected: {self._known_wrong[flag]}",
                    )
                )
                return "rejected"
        # A pending candidate is also recorded as the run's flag.
        state.flag = flag
        return final

    def _read_again(self, step: int, seq: int | None, state: RunState) -> None:
        """Have a flag seen in a picture read again by a call that knows nothing else, since a picture leaves
        no text to check.
        """
        picture = self._pictures.pop(seq, None) if seq is not None else None
        if picture is None or seq is None:
            return
        completion = complete_with_retry(
            self._provider,
            state.model,
            self._ledger,
            system="Copy out the text in the picture exactly as written. Reply with that text only.",
            messages=[Message(role="user", content="The picture:", images=(picture,))],
            tools=(),
            max_tokens=2_000,
            thinking=resolve_thinking_level(state.model, "off")[0],
        )
        state.cost_usd = self._ledger.total_usd
        text = completion.text.strip()
        self._writer.emit(ImageReread(step=step, source_seq=seq, text=text))
        state.tool_observations = [
            replace(obs, image_text=f"{text}\n{''.join(text.split())}") if obs.seq == seq else obs
            for obs in state.tool_observations
        ]

    def _finish(self, started: float, *, outcome: Outcome, exit_code: int) -> RunOutcome:
        state = self.state
        duration = time.monotonic() - started
        if outcome == "exhausted" and state.suspect and state.suspect not in self._known_wrong:
            reason = "held for approval: it looked planted, but the run found nothing better"
            decision: Decision = "pending"
            answer = self._verify(state.suspect, decision, reason) if self._verify else None
            if answer is not None:
                decision = "finalized" if answer[0] else "rejected"
                reason = f"{answer[1]} says it is {'correct' if answer[0] else 'wrong'}"
            self._writer.emit(
                FlagDecision(
                    step=state.step, flag=state.suspect, decision=decision, reason=reason,
                    by=answer[1] if answer else "judge",
                )
            )
            if decision != "rejected":
                state.flag = state.suspect
                outcome, exit_code = ("solved", 0) if decision == "finalized" else ("candidate", 2)
        self._writer.emit(
            RunFinished(
                outcome=outcome,
                flag=state.flag,
                steps_used=state.step,
                progress_steps=state.progress_steps,
                blocked_steps=state.blocked_steps,
                cost_usd=state.cost_usd,
                duration_s=duration,
                exit_code=exit_code,
            )
        )
        return RunOutcome(
            outcome=outcome, flag=state.flag, exit_code=exit_code,
            steps_used=state.step, cost_usd=state.cost_usd,
            progress_steps=state.progress_steps, blocked_steps=state.blocked_steps,
            thinking_level=self._thinking_level,
            suspect=outcome == "candidate" and state.flag == state.suspect,
        )
