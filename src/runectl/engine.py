"""Run a challenge: one attempt (`execute_run`) or several against each other (`solve`).

Nothing here prints. Callers pass `on_event` to watch and `notify` for warnings.
"""

from __future__ import annotations

import queue
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from uuid import uuid4

from runectl.categories.loader import CategoryLoadError, CategoryNotFoundError
from runectl.categories.loader import load as load_category
from runectl.challenges import needs_network
from runectl.config import DEFAULT_MAX_COST_USD
from runectl.errors import RunectlError, SandboxError, UsageError
from runectl.flags.judge import ApprovalPolicy
from runectl.loop.context import ContextBuilder
from runectl.loop.runner import Runner, RunOutcome, StopSignal, Verify
from runectl.loop.state import Challenge
from runectl.providers.anthropic import AnthropicProvider
from runectl.providers.base import Provider, make_utility_summarizer
from runectl.providers.compat import CompatProvider
from runectl.providers.cost import CostLedger
from runectl.providers.google import GoogleProvider
from runectl.providers.keys import list_keys, resolve_key
from runectl.providers.openai import OpenAIProvider
from runectl.providers.registry import (
    ModelInfo,
    ProviderName,
    ThinkingLevel,
    UnknownModelError,
    cheapest_model_for,
)
from runectl.providers.registry import resolve as resolve_model
from runectl.providers.replay import RecordingProvider
from runectl.resume import notes_from
from runectl.sandbox import arena_build
from runectl.sandbox.base import sandbox_session
from runectl.sandbox.docker import DockerSandbox
from runectl.trace.events import Event, RunFinished
from runectl.trace.reader import load_run
from runectl.trace.store import Store
from runectl.trace.writer import TraceWriter
from runectl.user_config import default_model, default_run_model
from runectl.user_config import default_thinking as configured_default_thinking

EventSink = Callable[[Event], None]
Notify = Callable[[str], None]

NETWORKS = ("none", "bridge")

# Used when neither --model nor a configured default names one, for the first
# provider in this order that has a key.
_FALLBACK_MODELS: tuple[tuple[ProviderName, str], ...] = (
    ("anthropic", "claude-sonnet-5"),
    ("openai", "gpt-5-mini"),
    ("google", "gemini-3.5-flash"),
)

# How long a losing attempt gets to write its manifest after its sandbox is gone.
_WIND_DOWN_S = 20.0


@dataclass(frozen=True)
class RunRequest:
    """Everything one attempt needs beyond the challenge itself."""

    model: str
    utility_model: str | None = None
    api_key: str | None = None
    approval: ApprovalPolicy = "gated"
    network: str | None = None
    max_steps: int | None = None
    max_cost: float = DEFAULT_MAX_COST_USD
    record: bool = False
    # None means "the configured default for the provider, or off".
    thinking: ThinkingLevel | None = None
    # Shared by the attempts of one `solve`.
    group: str | None = None


@dataclass(frozen=True)
class RunResult:
    run_id: str
    outcome: RunOutcome


@dataclass(frozen=True)
class SolveResult:
    """What a set of attempts came to. `outcome` and `exit_code` match a single run's."""

    outcome: str
    flag: str | None
    exit_code: int
    winner: str | None
    runs: tuple[RunResult, ...]

    @property
    def cost_usd(self) -> float:
        return sum(run.outcome.cost_usd for run in self.runs)


def pick_model() -> str:
    """The configured model, else a sensible one for whichever provider has a key."""
    if configured := default_run_model():
        return configured
    present = list_keys()
    for provider, model in _FALLBACK_MODELS:
        if present.get(provider):
            return default_model(provider) or model
    raise UsageError(
        "no model to use: store a provider key with `runectl keys set anthropic` "
        "(or openai, google), or pass --model local/NAME for a local server"
    )


def usable_model(model_id: str) -> ModelInfo:
    try:
        model = resolve_model(model_id)
    except UnknownModelError as exc:
        raise UsageError(str(exc)) from exc
    if model.retired_reason:
        raise UsageError(f"{model.id} is retired and cannot be used: {model.retired_reason}")
    return model


def check_arena(notify: Notify) -> None:
    """Fail before anything is spent if the sandbox image is not usable."""
    status = arena_build.inspect()
    if not status.present:
        raise SandboxError(f"The sandbox image {status.tag} is not here. {arena_build.REMEDY_MESSAGE}")
    if status.architecture_mismatch:
        notify(
            arena_build.ARCH_WARNING.format(
                tag=status.tag, actual=status.architecture, expected=status.expected_architecture
            )
        )
    if status.stale:
        notify(
            f"warning: {status.tag} belongs to another version of runectl, so tools may be missing. "
            "Refresh it with `runectl arena setup`."
        )


def _build_provider(model: ModelInfo, api_key: str) -> Provider:
    if model.provider == "anthropic":
        return AnthropicProvider(
            model_id=model.id, api_key=api_key, prompt_cache=model.supports_prompt_cache
        )
    if model.provider == "openai":
        return OpenAIProvider(
            model_id=model.id,
            api_key=api_key,
            supports_thinking=model.supports_thinking,
            thinking_off_supported=model.thinking_off_supported,
        )
    if model.provider in ("local", "openrouter"):
        return CompatProvider(model_id=model.id, api_key=api_key)
    return GoogleProvider(model_id=model.id, api_key=api_key)


def _utility_for(model: ModelInfo) -> ModelInfo:
    """The model that writes summaries: the provider's cheapest, or the same one
    where runectl does not know what else the endpoint serves."""
    return model if model.provider in ("local", "openrouter") else cheapest_model_for(model.provider)


def execute_run(
    challenge: Challenge,
    request: RunRequest,
    *,
    store: Store | None = None,
    on_event: EventSink | None = None,
    notify: Notify | None = None,
    verify: Verify | None = None,
    stop: StopSignal | None = None,
) -> RunResult:
    """Resolve, run, persist one attempt. Raises `UsageError`/`SandboxError`/`ProviderError`;
    a finished run (solved, held, exhausted, stopped) is a return value."""
    notify = notify or (lambda _message: None)
    try:
        category = load_category(challenge.category)
    except (CategoryNotFoundError, CategoryLoadError) as exc:
        raise UsageError(str(exc)) from exc
    model = usable_model(request.model)
    thinking = (
        request.thinking if request.thinking is not None else configured_default_thinking(model.provider)
    )
    check_arena(notify)

    key = resolve_key(model.provider, cli_flag=request.api_key)
    provider: Provider = _build_provider(model, key)
    # Summaries go to the provider's cheapest model and into the same cost ledger.
    utility = usable_model(request.utility_model) if request.utility_model else _utility_for(model)
    utility_key = key if utility.provider == model.provider else resolve_key(utility.provider)
    utility_provider: Provider = _build_provider(utility, utility_key)

    store = store or Store()
    run_id, writer = store.new_run(
        challenge_name=challenge.name,
        category=challenge.category,
        model=model.id,
        provider=model.provider,
        config_snapshot={
            "challenge": challenge.model_dump(mode="json"),
            "approval_policy": request.approval,
            "thinking_requested": thinking,
            # A replay has to stop where the original did, not run on into an unrecorded call.
            "max_cost": request.max_cost,
            "max_steps": request.max_steps,
            "network": request.network,
            "group": request.group,
        },
    )
    if on_event is not None:
        writer.set_on_emit(on_event)
    if request.record:
        provider = RecordingProvider(provider, store.cassette_path(run_id))
        utility_provider = RecordingProvider(utility_provider, store.cassette_path(run_id))

    updates: dict[str, object] = {}
    if request.max_steps:
        updates["step_limit"] = request.max_steps
    if request.network:
        updates["network"] = parse_network(request.network)
    elif challenge.service is None and needs_network(challenge, category.network):
        updates["network"] = "bridge"
        notify(
            "the description names a remote target, so the sandbox gets network access "
            "(--network none keeps it offline)"
        )
    category = category.model_copy(update=updates) if updates else category
    sandbox = DockerSandbox(network=category.network, run_id=run_id, service=challenge.service)
    if stop is not None:
        stop.on_stop(sandbox.stop)

    ledger = CostLedger()
    runner = Runner(
        challenge=challenge,
        category=category,
        model=model,
        provider=provider,
        sandbox=sandbox,
        writer=writer,
        approval_policy=request.approval,
        max_cost_usd=request.max_cost,
        ledger=ledger,
        context=ContextBuilder(
            llm_summarize=make_utility_summarizer(utility_provider, utility, ledger)
        ),
        thinking=thinking,
        verify=verify,
        stop=stop,
    )
    try:
        with sandbox_session(sandbox):
            outcome = runner.run()
    except BaseException as exc:
        # The run directory already exists, so a failure around the loop still has to
        # leave a terminal event and a manifest that says how it ended.
        exit_code = exc.exit_code if isinstance(exc, RunectlError) else 1
        _finalize_error(store, writer, run_id, runner, exit_code)
        raise

    finish(store, writer, run_id, outcome)
    return RunResult(run_id=run_id, outcome=outcome)


def parse_network(value: str) -> str:
    """Only none|bridge: `host` would hand the container the host's network namespace."""
    if value not in NETWORKS:
        raise UsageError(f"--network {value!r} is not one of {', '.join(NETWORKS)}")
    return value


def finish(store: Store, writer: TraceWriter, run_id: str, outcome: RunOutcome) -> None:
    """Close the trace and write the run's terminal manifest."""
    writer.close()
    store.finish_run(
        run_id,
        outcome=outcome.outcome,
        exit_code=outcome.exit_code,
        flag=outcome.flag,
        cost_usd=outcome.cost_usd,
        steps_used=outcome.steps_used,
        progress_steps=outcome.progress_steps,
        blocked_steps=outcome.blocked_steps,
        thinking_level=outcome.thinking_level,
    )


def _finalize_error(store: Store, writer: TraceWriter, run_id: str, runner: Runner, exit_code: int) -> None:
    """Write a terminal `run.finished` event and manifest for a run that raised
    before/around the loop, carrying whatever spend and steps did happen."""
    state = runner.state
    writer.emit(
        RunFinished(
            outcome="error",
            flag=state.flag,
            steps_used=state.step,
            progress_steps=state.progress_steps,
            blocked_steps=state.blocked_steps,
            cost_usd=state.cost_usd,
            duration_s=0.0,
            exit_code=exit_code,
        )
    )
    writer.close()
    store.finish_run(
        run_id,
        outcome="error",
        exit_code=exit_code,
        flag=state.flag,
        cost_usd=state.cost_usd,
        steps_used=state.step,
        progress_steps=state.progress_steps,
        blocked_steps=state.blocked_steps,
    )


def solve(
    challenge: Challenge,
    request: RunRequest,
    *,
    models: tuple[str, ...] = (),
    attempts: int = 1,
    parallel: int = 1,
    agree: int = 1,
    carry_notes: bool = False,
    store: Store | None = None,
    on_event: EventSink | None = None,
    notify: Notify | None = None,
    verify: Verify | None = None,
    stop: StopSignal | None = None,
) -> SolveResult:
    """Make up to `attempts` independent attempts per model; the first good flag ends it.

    A flag is good once `agree` attempts have finalized it, or as soon as `verify`
    confirms it. Attempts share nothing, so agreement between them is evidence. With
    `carry_notes` an attempt is told what the previous one ran, which gives that up.
    """
    plan = [m for _ in range(attempts) for m in (models or (request.model,))]
    if agree > len(plan):
        raise UsageError(f"--agree {agree} needs at least {agree} attempts, and there are {len(plan)}")
    for model_id in plan:
        usable_model(model_id)
    if carry_notes and (parallel > 1 or agree > 1):
        raise UsageError("carried notes need one attempt at a time and no --agree")
    stop = stop if stop is not None else StopSignal()
    group = request.group or uuid4().hex[:8]
    shared_store = store or Store()

    confirmed: list[str] = []
    # A "no" holds for every attempt, so nobody is asked about the same flag twice.
    wrong = dict.fromkeys(challenge.ruled_out, "the operator")

    def check(flag: str, decision: str, reason: str) -> tuple[bool, str] | None:
        if flag in wrong:
            return False, wrong[flag]
        answer = verify(flag, decision, reason) if verify is not None else None
        if answer is not None and answer[0]:
            confirmed.append(flag)
        elif answer is not None:
            wrong[flag] = answer[1]
        return answer

    pending: queue.SimpleQueue[str] = queue.SimpleQueue()
    for model_id in plan:
        pending.put(model_id)
    runs: list[RunResult] = []
    errors: list[BaseException] = []
    votes: Counter[str] = Counter()
    winner: RunResult | None = None
    settling = threading.Lock()

    def settle(item: RunResult | BaseException) -> None:
        """Decided in the attempt's own thread, so that it never starts one attempt too many."""
        nonlocal winner
        with settling:
            if isinstance(item, BaseException):
                errors.append(item)
                # A bad key or a dead daemon fails every other attempt the same way.
                one_model = len(set(plan)) == 1
                over = isinstance(item, SandboxError) or (one_model and isinstance(item, UsageError))
            else:
                runs.append(item)
                flag = item.outcome.flag
                over = False
                if winner is None and item.outcome.outcome == "solved" and flag:
                    votes[flag] += 1
                    if votes[flag] >= agree or flag in confirmed:
                        winner, over = item, True
        if over:
            stop.trigger()

    def worker() -> None:
        while not stop.is_set():
            try:
                model_id = pending.get_nowait()
            except queue.Empty:
                return
            try:
                briefed = challenge
                if carry_notes and runs:
                    _, events = load_run(runs[-1].run_id, store=shared_store)
                    notes = notes_from(events, earlier=challenge.notes)
                    briefed = challenge.model_copy(update={"notes": notes})
                result = execute_run(
                    briefed,
                    replace(request, model=model_id, group=group),
                    store=shared_store,
                    on_event=on_event,
                    notify=notify,
                    verify=check,
                    stop=stop,
                )
            except BaseException as exc:
                settle(exc)
            else:
                settle(result)

    threads = [
        threading.Thread(target=worker, daemon=True, name=f"attempt-{n}")
        for n in range(max(1, min(parallel, len(plan))))
    ]
    for thread in threads:
        thread.start()
    try:
        while any(thread.is_alive() for thread in threads) and not stop.is_set():
            time.sleep(0.05)
    finally:
        # Also reached by Ctrl-C and SIGTERM: the sandboxes go first, then each attempt
        # gets a moment to write its manifest. A provider call in flight cannot be cancelled.
        stop.trigger()
        deadline = time.monotonic() + _WIND_DOWN_S
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))

    if winner is not None:
        return SolveResult("solved", winner.outcome.flag, 0, winner.run_id, tuple(runs))
    found = [run for run in runs if run.outcome.outcome in ("candidate", "solved")]
    if found:
        # A solve that lacks agreement, then a held flag, then one that looked planted.
        held = min(found, key=lambda run: (run.outcome.suspect, run.outcome.outcome != "solved"))
        return SolveResult("candidate", held.outcome.flag, 2, held.run_id, tuple(runs))
    if not runs and errors:
        raise errors[0]
    last = next((run.outcome for run in reversed(runs) if run.outcome.outcome != "stopped"), None)
    if last is None:
        return SolveResult("stopped", None, 130, None, tuple(runs))
    return SolveResult(last.outcome, None, last.exit_code, None, tuple(runs))
