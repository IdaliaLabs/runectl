"""`runectl replay`: run the loop again from a recorded run, with no Docker and no spend."""

from __future__ import annotations

from typing import Any

import typer

from runectl.categories.loader import CategoryLoadError, CategoryNotFoundError
from runectl.categories.loader import load as load_category
from runectl.config import DEFAULT_MAX_COST_USD
from runectl.engine import finish
from runectl.errors import RunectlError, UsageError
from runectl.loop.context import ContextBuilder
from runectl.loop.runner import Runner
from runectl.loop.state import Challenge
from runectl.providers.base import make_utility_summarizer
from runectl.providers.cost import CostLedger
from runectl.providers.registry import UnknownModelError
from runectl.providers.registry import resolve as resolve_model
from runectl.providers.replay import ReplayProvider
from runectl.sandbox.base import sandbox_session
from runectl.sandbox.replay import ReplaySandbox, exec_results_from_trace
from runectl.trace.events import Event, FlagDecision, RunFinished, ToolCall, TriageResult
from runectl.trace.reader import load_run
from runectl.trace.store import Store


def replay_command(
    run_id: str,
    check: bool = typer.Option(
        False, "--check", help="Exit 1 unless the same tool calls lead to the same outcome"
    ),
) -> None:
    """Re-run a recorded run without Docker or a provider (needs `solve --record`)."""
    store = Store()
    try:
        replay_id = _replay(store, run_id)
    except RunectlError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=exc.exit_code) from exc
    typer.echo(replay_id)
    if not check:
        return
    original, replayed = list(load_run(run_id, store=store)[1]), list(load_run(replay_id, store=store)[1])
    problem = _difference(original, replayed)
    if problem:
        typer.echo(f"MISMATCH: {replay_id} is not {run_id}: {problem}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"OK: {replay_id} reproduces {run_id}: same tool calls, same outcome, no spend")


def _replay(store: Store, run_id: str) -> str:
    try:
        manifest, recorded = load_run(run_id, store=store)
    except FileNotFoundError as exc:
        raise UsageError(f"no such run: {run_id}") from exc
    cassette = store.cassette_path(run_id)
    if not cassette.exists():
        raise UsageError(f"run {run_id} was not recorded; use `runectl solve --record`")
    snapshot = manifest.config_snapshot
    try:
        challenge = Challenge.model_validate(snapshot.get("challenge"))
        category = load_category(manifest.category)
        model = resolve_model(manifest.model)
    except (ValueError, CategoryNotFoundError, CategoryLoadError, UnknownModelError) as exc:
        raise UsageError(f"run {run_id} cannot be replayed: {exc}") from exc
    if snapshot.get("max_steps"):
        category = category.model_copy(update={"step_limit": snapshot["max_steps"]})

    events = list(recorded)
    triage = next((p for e in events if isinstance(p := e.payload(), TriageResult)), None)
    # What an operator or scoreboard answered at the time is replayed, not asked again.
    answers = {
        p.flag: (p.decision == "finalized", p.by)
        for e in events
        if isinstance(p := e.payload(), FlagDecision) and p.by != "judge"
    }
    # Zero-priced, so the recorded usage does not show up as new spend.
    model = model.model_copy(update={"price_in": 0.0, "price_out": 0.0})
    provider = ReplayProvider(cassette)
    sandbox = ReplaySandbox(exec_results_from_trace(store.trace_path(run_id), store.artifacts_dir(run_id)))
    max_cost = snapshot.get("max_cost")
    replay_id, writer = store.new_run(
        challenge_name=challenge.name,
        category=challenge.category,
        model=model.id,
        provider=model.provider,
        config_snapshot={"replay_of": run_id},
    )
    ledger = CostLedger()
    runner = Runner(
        challenge=challenge,
        category=category,
        model=model,
        provider=provider,
        sandbox=sandbox,
        writer=writer,
        approval_policy=snapshot.get("approval_policy", "gated"),
        max_cost_usd=DEFAULT_MAX_COST_USD if max_cost is None else float(max_cost),
        ledger=ledger,
        context=ContextBuilder(llm_summarize=make_utility_summarizer(provider, model, ledger)),
        triage_override=triage,
        thinking=snapshot.get("thinking_requested", "off"),
        verify=lambda flag, _decision, _reason: answers.get(flag),
    )
    with sandbox_session(sandbox):
        outcome = runner.run()
    finish(store, writer, replay_id, outcome)
    return replay_id


def _difference(original: list[Event], replayed: list[Event]) -> str | None:
    if _tool_calls(original) != _tool_calls(replayed):
        return "the tool calls differ"
    before, after = _outcome(original), _outcome(replayed)
    return None if before == after else f"it ended {after}, not {before}"


def _tool_calls(events: list[Event]) -> list[tuple[str, dict[str, Any]]]:
    return [(p.tool, p.arguments) for e in events if isinstance(p := e.payload(), ToolCall)]


def _outcome(events: list[Event]) -> str | None:
    """From the trace, not the manifest: a later approval rewrites the manifest."""
    return next((p.outcome for e in reversed(events) if isinstance(p := e.payload(), RunFinished)), None)
