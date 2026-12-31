"""`runectl solve` and `runectl resume`."""

from __future__ import annotations

import json
import signal
import sys
import threading
from dataclasses import replace

import typer

from runectl.challenges import resolve_challenge
from runectl.cli.arena_cmd import ask, offer_setup
from runectl.cli.render import human_renderer, render_ndjson
from runectl.config import DEFAULT_MAX_COST_USD
from runectl.engine import RunRequest, SolveResult, pick_model, solve
from runectl.errors import RunectlError, UsageError
from runectl.flags.judge import APPROVAL_POLICIES, ApprovalPolicy
from runectl.loop.runner import Verify
from runectl.loop.state import Challenge
from runectl.providers.registry import THINKING_LEVELS, ThinkingLevel
from runectl.resume import notes_from
from runectl.trace.reader import load_run
from runectl.trace.store import Store
from runectl.user_config import default_approval, default_max_cost


def parse_thinking(value: str | None) -> ThinkingLevel | None:
    if value is None:
        return None
    if value not in THINKING_LEVELS:
        raise UsageError(f"--thinking {value!r} is not one of {', '.join(THINKING_LEVELS)}")
    return value


def parse_approval(value: str) -> ApprovalPolicy:
    if value not in APPROVAL_POLICIES:
        raise UsageError(f"--approval {value!r} is not one of {', '.join(APPROVAL_POLICIES)}")
    return value


def resolve_approval(flag: str | None) -> ApprovalPolicy:
    """Flag, then `run.approval` in the config, then gated."""
    return parse_approval(flag) if flag is not None else default_approval() or "gated"


def resolve_max_cost(flag: float | None) -> float:
    """Flag, then `run.max_cost` in the config, then the built-in. 0 means no ceiling."""
    if flag is not None:
        if flag < 0:
            raise UsageError("--max-cost cannot be negative (use 0 to disable the ceiling)")
        return flag
    configured = default_max_cost()
    return configured if configured is not None else DEFAULT_MAX_COST_USD


def ask_operator() -> Verify:
    """Ask at the terminal about a flag the judge held; "no" goes back to the model."""
    lock = threading.Lock()

    def verify(flag: str, decision: str, reason: str) -> tuple[bool, str] | None:
        if decision != "pending":
            return None
        with lock:
            typer.echo(f"\nheld: {flag}\n  {reason}", err=True)
            return ask("Is this the flag?"), "the operator"

    return verify


def solve_command(
    target: str | None = typer.Argument(
        None,
        help="A challenge directory, a file, a chal.toml, a URL, or the challenge text in quotes",
    ),
    description: str = typer.Option("", "--description", "-d", help="Challenge text"),
    file: list[str] = typer.Option([], "--file", "-f", help="Extra file to give the agent; repeatable"),
    model: list[str] = typer.Option(
        [], "--model", "-m", help="Model to use; repeat to try several (default: from your keys)"
    ),
    attempts: int = typer.Option(1, "--attempts", "-n", min=1, max=50, help="Independent tries per model"),
    parallel: int | None = typer.Option(
        None, "--parallel", "-p", min=1, max=16, help="Attempts at once (default: one per model)"
    ),
    agree: int = typer.Option(
        1, "--agree", min=1, help="Accept a flag only when this many attempts found the same one"
    ),
    category: str | None = typer.Option(None, "--category", "-c", help="Skip the category guess"),
    name: str | None = typer.Option(None, "--name", help="Name shown in the run list"),
    flag_format: str | None = typer.Option(None, "--flag-format", help="Regex the whole flag must match"),
    hint: str = typer.Option("", "--hint", help="Something the agent should know"),
    max_cost: float | None = typer.Option(
        None, "--max-cost", help="USD ceiling per attempt, 0 for none (default: 0.50)"
    ),
    max_steps: int | None = typer.Option(None, "--max-steps", help="Step ceiling per attempt"),
    network: str | None = typer.Option(None, "--network", help="none or bridge (default: by category)"),
    thinking: str | None = typer.Option(None, "--thinking", help="off, low, medium, high, xhigh or max"),
    approval: str | None = typer.Option(
        None, "--approval", help="gated, strict or auto: which flags need a yes (default: gated)"
    ),
    record: bool = typer.Option(False, "--record", help="Keep provider replies so the run can be replayed"),
    utility_model: str | None = typer.Option(None, "--utility-model", help="Model that writes summaries"),
    api_key: str | None = typer.Option(None, "--api-key", help="Use this key instead of the stored one"),
    json_output: bool = typer.Option(False, "--json", help="Print every event as a JSON line"),
    no_input: bool = typer.Option(False, "--no-input", help="Never ask anything"),
) -> None:
    """Solve a challenge. Prints the flag, and nothing else, on stdout.

    Exit code: 0 solved, 2 flag held for approval, 3 not solved, 4 Docker, 5 provider, 6 usage.
    """
    interactive = sys.stdin.isatty() and sys.stderr.isatty() and not (json_output or no_input)
    with _reporting_errors():
        challenge = resolve_challenge(
            target,
            description=description,
            files=file,
            name=name,
            category=category,
            flag_format=flag_format,
        )
        if hint:
            challenge = challenge.model_copy(update={"notes": hint})
        models = tuple(model) or (pick_model(),)
        request = RunRequest(
            model=models[0],
            utility_model=utility_model,
            api_key=api_key,
            approval=resolve_approval(approval),
            network=network,
            max_steps=max_steps,
            max_cost=resolve_max_cost(max_cost),
            record=record,
            thinking=parse_thinking(thinking),
        )
        run_and_report(
            challenge,
            request,
            models=models,
            attempts=attempts,
            parallel=parallel or len(models),
            agree=agree,
            json_output=json_output,
            interactive=interactive,
        )


def resume_command(
    run_id: str = typer.Argument(..., help="An earlier run that did not solve it"),
    hint: str = typer.Option("", "--hint", help="Something the agent should know"),
    wrong: list[str] = typer.Option([], "--wrong", help="A flag that turned out to be wrong; repeatable"),
    model: str | None = typer.Option(None, "--model", "-m", help="Use another model"),
    max_cost: float | None = typer.Option(None, "--max-cost", help="USD ceiling, 0 for none"),
    json_output: bool = typer.Option(False, "--json", help="Print every event as a JSON line"),
    no_input: bool = typer.Option(False, "--no-input", help="Never ask anything"),
) -> None:
    """Start again from what an earlier run found out, in a fresh sandbox."""
    interactive = sys.stdin.isatty() and sys.stderr.isatty() and not (json_output or no_input)
    with _reporting_errors():
        try:
            manifest, events = load_run(run_id, store=Store())
        except FileNotFoundError as exc:
            raise UsageError(f"no such run: {run_id}") from exc
        try:
            challenge = Challenge.model_validate(manifest.config_snapshot.get("challenge"))
        except ValueError as exc:
            raise UsageError(f"run {run_id} has no usable challenge on record: {exc}") from exc
        snapshot = manifest.config_snapshot
        request = RunRequest(
            model=model or manifest.model,
            approval=parse_approval(str(snapshot.get("approval_policy", "gated"))),
            network=snapshot.get("network"),
            max_steps=snapshot.get("max_steps"),
            thinking=snapshot.get("thinking_requested"),
            max_cost=resolve_max_cost(max_cost if max_cost is not None else snapshot.get("max_cost")),
        )
        ruled_out = (*challenge.ruled_out, *wrong)
        notes = notes_from(events, hint=hint, wrong=ruled_out, earlier=challenge.notes)
        run_and_report(
            challenge.model_copy(update={"notes": notes, "ruled_out": ruled_out}),
            request,
            json_output=json_output,
            interactive=interactive,
        )


class _reporting_errors:
    """Expected failures become one line on stderr and the documented exit code."""

    def __enter__(self) -> None:
        # A supervisor's SIGTERM unwinds like Ctrl-C, so sandboxes are removed.
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))

    def __exit__(self, _type: object, exc: BaseException | None, _tb: object) -> None:
        if isinstance(exc, RunectlError):
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=exc.exit_code) from exc


def run_and_report(
    challenge: Challenge,
    request: RunRequest,
    *,
    models: tuple[str, ...] = (),
    attempts: int = 1,
    parallel: int = 1,
    agree: int = 1,
    json_output: bool,
    interactive: bool,
) -> None:
    if interactive:
        offer_setup()
    total = attempts * max(1, len(models))
    if not json_output:
        files = f", {len(challenge.files)} file(s)" if challenge.files else ""
        typer.echo(f"{challenge.name} [{challenge.category}]{files}", err=True)
        if total > 1:
            ceiling = f", at most ${request.max_cost * total:.2f}" if request.max_cost else ""
            typer.echo(f"{total} attempts, {parallel} at a time{ceiling}", err=True)
    result = solve(
        challenge,
        replace(request),
        models=models,
        attempts=attempts,
        parallel=parallel,
        agree=agree,
        on_event=render_ndjson if json_output else human_renderer(labelled=total > 1),
        notify=lambda message: typer.echo(message, err=True),
        verify=ask_operator() if interactive else None,
    )
    if json_output:
        typer.echo(json.dumps(summary(result)))
    else:
        _print_summary(result)
    raise typer.Exit(code=result.exit_code)


def summary(result: SolveResult) -> dict[str, object]:
    return {
        "type": "solve.finished",
        "outcome": result.outcome,
        "flag": result.flag,
        "run_id": result.winner,
        "runs": [run.run_id for run in result.runs],
        "cost_usd": round(result.cost_usd, 6),
        "exit_code": result.exit_code,
    }


def _print_summary(result: SolveResult) -> None:
    runs = f"{len(result.runs)} attempt(s), ${result.cost_usd:.4f}"
    last = result.winner or (result.runs[-1].run_id if result.runs else "")
    if result.outcome == "solved":
        typer.echo(f"\nsolved: {runs}\n  runectl show {last}      what it did", err=True)
        typer.echo(f"  runectl writeup {last}   as Markdown", err=True)
        typer.echo(result.flag)
    elif result.outcome == "candidate":
        flags = sorted({run.outcome.flag for run in result.runs if run.outcome.flag})
        typer.echo(f"\nheld for approval: {runs}", err=True)
        for flag in flags:
            typer.echo(f"  {flag}", err=True)
        if any(run.outcome.outcome == "solved" for run in result.runs):
            typer.echo("  found by fewer attempts than --agree asks for", err=True)
        typer.echo(f"  runectl approve {last}\n  runectl resume {last} --wrong FLAG", err=True)
    else:
        typer.echo(f"\n{result.outcome}: {runs}", err=True)
        if last:
            typer.echo(f"  runectl resume {last} --hint '...'   carry on from here", err=True)
