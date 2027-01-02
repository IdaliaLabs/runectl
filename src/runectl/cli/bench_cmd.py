"""`runectl bench`: score a suite of challenges with known answers.

Runs go through `engine.solve`, the same path as `runectl solve`, so a score says
something about the command people use. `--max-cost` caps one run and `--max-total-cost`
the whole suite.
"""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import typer

from runectl.bench import intercode
from runectl.bench.suite import (
    BenchCase,
    BenchReport,
    CaseResult,
    SuiteError,
    load_suite,
    render_report,
    score,
)
from runectl.challenges import challenge_from_file
from runectl.cli.render import human_renderer
from runectl.cli.solve_cmd import parse_thinking, resolve_approval, resolve_max_cost
from runectl.config import runectl_home
from runectl.engine import RunRequest, parse_network, solve
from runectl.errors import ProviderError, SandboxError, UsageError
from runectl.loop.runner import StopSignal

app = typer.Typer(no_args_is_help=True, help="Score runectl on challenges with known answers.")


def _suite_path(name: str) -> Path:
    """A directory, or the name of a fetched suite."""
    path = Path(name)
    return path if path.is_dir() else runectl_home() / "bench" / name


@app.command("fetch")
def bench_fetch(
    name: str = typer.Argument("intercode", help="Which public suite: intercode"),
) -> None:
    """Download a public benchmark: InterCode-CTF, 78 offline picoCTF tasks (about 100 MB)."""
    if name != "intercode":
        typer.echo(f"unknown suite {name!r}; available: intercode", err=True)
        raise typer.Exit(code=6)
    destination = runectl_home() / "bench" / name
    try:
        written = intercode.fetch(destination, lambda text: typer.echo(text, err=True))
    except OSError as exc:
        typer.echo(f"could not fetch {name}: {exc}", err=True)
        raise typer.Exit(code=6) from exc
    typer.echo(f"{written} tasks in {destination}")
    typer.echo(f"{len(intercode.EXCLUDED)} left out because they need something outside the task files")
    typer.echo("next: runectl bench run --suite intercode --model <id>")


@app.command("run")
def bench_run(
    suite: str = typer.Option(
        "bench/practice", "--suite", help="A suite directory, or the name of a fetched one"
    ),
    model: list[str] = typer.Option(
        ..., "--model", help="Repeat to try models in order, cheapest first, until one solves it"
    ),
    only: list[str] = typer.Option([], "--only", help="Challenge name or directory; repeatable"),
    repeat: int = typer.Option(1, "--repeat", min=1, help="Solve every challenge this many times"),
    parallel: int = typer.Option(1, "--parallel", min=1, help="Challenges to run at once"),
    attempts: int = typer.Option(1, "--attempts", min=1, help="Attempts per solve, as in `solve`"),
    agree: int = typer.Option(1, "--agree", min=1, help="Attempts that must agree on a flag"),
    max_steps: int | None = typer.Option(None, "--max-steps"),
    max_cost: float | None = typer.Option(
        None, "--max-cost", help="USD ceiling per run (config: run.max_cost)"
    ),
    max_total_cost: float = typer.Option(
        0.0, "--max-total-cost", help="USD ceiling for the whole suite; 0 disables it"
    ),
    approval: str | None = typer.Option(
        None, "--approval", help="gated | strict | auto (config: run.approval)"
    ),
    thinking: str = typer.Option("off", "--thinking", help="off|low|medium|high|xhigh|max"),
    utility_model: str | None = typer.Option(None, "--utility-model"),
    api_key: str | None = typer.Option(None, "--api-key"),
    carry_notes: bool = typer.Option(
        False, "--carry-notes", help="Tell each attempt what the one before it ran"
    ),
    record: bool = typer.Option(False, "--record"),
    network: str = typer.Option(
        "none", "--network", help="none or bridge. With bridge, a run can look up a published write-up"
    ),
    report_path: str | None = typer.Option(None, "--report", help="Write the JSON report here too"),
    output: str = typer.Option("human", "--output", help="human | json"),
    dry_run: bool = typer.Option(False, "--dry-run", help="List what would run, spend nothing"),
) -> None:
    """Solve every challenge in a suite and score it. Exits 1 on any wrong flag."""
    try:
        request = RunRequest(
            model=model[0],
            utility_model=utility_model,
            api_key=api_key,
            approval=resolve_approval(approval),
            max_steps=max_steps,
            max_cost=resolve_max_cost(max_cost),
            record=record,
            thinking=parse_thinking(thinking),
            network=parse_network(network),
        )
        if carry_notes and agree > 1:
            raise UsageError("--carry-notes gives up the independence --agree relies on")
        if agree > attempts:
            raise UsageError(f"--agree {agree} needs at least {agree} --attempts")
        cases = load_suite(_suite_path(suite), only=only)
    except (UsageError, SuiteError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=6) from exc

    if dry_run:
        for case in cases:
            typer.echo(f"{case.name}\t{case.category}\t{case.challenge_path}")
        return

    results, stopped_early = _run_all(
        cases, request, repeat=repeat, parallel=parallel, attempts=attempts, agree=agree,
        max_total_cost=max_total_cost, models=tuple(model), carry_notes=carry_notes,
    )
    report = BenchReport(suite=suite, model="+".join(model), results=tuple(results))
    payload = report.as_dict() | {
        "repeat": repeat, "attempts": attempts, "agree": agree, "network": network,
        "carry_notes": carry_notes,
    }
    if stopped_early:
        payload["stopped_early"] = stopped_early
    typer.echo(json.dumps(payload) if output == "json" else render_report(report))
    if stopped_early:
        typer.echo(stopped_early, err=True)
    # After printing: a bad path must not discard a suite that cost money to produce.
    if report_path:
        try:
            Path(report_path).write_text(json.dumps(payload, indent=2) + "\n")
        except OSError as exc:
            typer.echo(f"could not write --report {report_path}: {exc}", err=True)
            raise typer.Exit(code=6) from exc
    if report.count("false_flag"):
        raise typer.Exit(code=1)


def _run_all(
    cases: list[BenchCase], request: RunRequest, *, repeat: int, parallel: int, attempts: int,
    agree: int, max_total_cost: float, models: tuple[str, ...] = (), carry_notes: bool = False,
) -> tuple[list[CaseResult], str]:
    # Escalation and carried notes need the attempts one after another.
    sequential = carry_notes or len(models) > 1
    tries = attempts * max(1, len(models))
    jobs = [(rep, case) for rep in range(1, repeat + 1) for case in cases]
    lock = threading.Condition()
    stop = StopSignal()
    spent = reserved = 0.0
    skipped = running = 0
    fatal: list[UsageError] = []
    on_event = human_renderer(labelled=parallel * attempts > 1)

    def one(job: tuple[int, BenchCase]) -> CaseResult | None:
        nonlocal spent, reserved, skipped, running
        rep, case = job
        mine = StopSignal()  # `solve` sets its own when it wins, which must not end the others
        stop.on_stop(mine.trigger)
        per_run = request.max_cost
        with lock:
            if fatal or stop.is_set():
                return None
            if max_total_cost > 0:
                # What runs in flight may still spend counts as spent, until they finish below it.
                while (left := (max_total_cost - spent - reserved) / tries) < 0.01 and running:
                    if fatal or stop.is_set():
                        return None
                    lock.wait(1)
                if left < 0.01:
                    skipped += 1
                    return None
                per_run = min(per_run, left) if per_run > 0 else left
                reserved += per_run * tries
                running += 1
        started = time.monotonic()
        cost = 0.0
        try:
            result = solve(
                challenge_from_file(case.challenge_path),
                replace(request, max_cost=per_run),
                models=models, attempts=attempts, parallel=1 if sequential else attempts,
                agree=agree, carry_notes=carry_notes, on_event=on_event, stop=mine,
            )
            cost = result.cost_usd
            outcomes = [run.outcome for run in result.runs]
            return score(
                case, run_id=result.winner or (result.runs[-1].run_id if result.runs else None),
                outcome=result.outcome, flag=result.flag, exit_code=result.exit_code,
                steps_used=sum(o.steps_used for o in outcomes),
                progress_steps=sum(o.progress_steps for o in outcomes),
                blocked_steps=sum(o.blocked_steps for o in outcomes),
                cost_usd=cost, rep=rep, seconds=time.monotonic() - started,
            )
        except UsageError as exc:
            # A bad key or model id fails every other case the same way.
            fatal.append(exc)
            return None
        except (SandboxError, ProviderError) as exc:
            typer.echo(f"{case.name}: {exc}", err=True)
            return score(case, run_id=None, outcome="error", flag=None, exit_code=exc.exit_code, rep=rep)
        finally:
            with lock:
                spent += cost
                if max_total_cost > 0:
                    reserved -= per_run * tries
                    running -= 1
                    lock.notify_all()

    with ThreadPoolExecutor(parallel) as pool:
        try:
            results = [r for r in pool.map(one, jobs) if r is not None]
        except BaseException:
            stop.trigger()
            pool.shutdown(wait=True, cancel_futures=True)
            raise
    if fatal:
        typer.echo(str(fatal[0]), err=True)
        raise typer.Exit(code=6) from fatal[0]
    note = (
        f"stopped after {len(results)}/{len(jobs)} runs: the ${max_total_cost:.2f} suite ceiling "
        f"left nothing for the rest (${spent:.4f} spent)"
        if skipped
        else ""
    )
    return results, note
