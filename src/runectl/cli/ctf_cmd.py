"""`runectl ctf`: list, download and work through a CTFd scoreboard."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import typer

from runectl.cli.arena_cmd import offer_setup
from runectl.cli.solve_cmd import _reporting_errors, resolve_approval, resolve_max_cost
from runectl.ctfd.client import Client, CtfdError, printable
from runectl.ctfd.event import Options, easiest_first, run_event
from runectl.ctfd.pull import pull_challenge, slugs
from runectl.engine import RunRequest, pick_model, usable_model
from runectl.errors import UsageError

app = typer.Typer(no_args_is_help=True, help="Work through the challenges on a CTFd scoreboard.")

_URL = typer.Argument(..., help="The scoreboard, such as https://ctf.example.test")
_TOKEN = typer.Option(None, "--token", help="CTFd access token (default: CTFD_TOKEN, else a prompt)")
_INSECURE = typer.Option(False, "--insecure", help="Send the token over plain http to a public host")


def _client(url: str, token: str | None, insecure: bool) -> Client:
    token = token or os.environ.get("CTFD_TOKEN")
    if not token:
        if not (sys.stdin.isatty() and sys.stderr.isatty()):
            raise UsageError("no access token: pass --token or set CTFD_TOKEN")
        token = str(typer.prompt("CTFd access token", hide_input=True, err=True))
    return Client(url, token, insecure=insecure)


@app.command("list")
def list_command(
    url: str = _URL,
    token: str | None = _TOKEN,
    insecure: bool = _INSECURE,
    json_output: bool = typer.Option(False, "--json", help="One JSON object per line"),
) -> None:
    """Show the open challenges, easiest first."""
    with _reporting_errors():
        rows = [
            {
                "id": c["id"],
                "name": printable(c.get("name")),
                "category": printable(c.get("category")),
                "points": c.get("value"),
                "solves": c.get("solves"),
                "solved": bool(c.get("solved_by_me")),
            }
            for c in sorted(_client(url, token, insecure).challenges(), key=easiest_first)
        ]
    if json_output:
        for row in rows:
            typer.echo(json.dumps(row))
        return
    typer.echo(f"{'id':>5}  {'category':<14}  {'points':>6}  {'solves':>6}  solved  name")
    for r in rows:
        solves = "-" if r["solves"] is None else r["solves"]
        typer.echo(
            f"{r['id']:>5}  {str(r['category'])[:14]:<14}  {r['points']!s:>6}  {solves!s:>6}  "
            f"{'yes' if r['solved'] else '':<6}  {r['name']}"
        )


@app.command("pull")
def pull_command(
    url: str = _URL,
    out: Path = typer.Option(Path("."), "--out", "-o", help="Where the challenge directories go"),
    token: str | None = _TOKEN,
    insecure: bool = _INSECURE,
) -> None:
    """Download every open challenge as a directory that `runectl solve` accepts."""
    failed = 0
    with _reporting_errors():
        client = _client(url, token, insecure)
        listing = client.challenges()
        names = slugs(listing)
        for item in sorted(listing, key=easiest_first):
            dest = out / names[item["id"]]
            if dest.exists():
                typer.echo(f"kept {dest} (already there)", err=True)
                continue
            try:
                pull_challenge(client, client.challenge(item["id"]), dest)
            except CtfdError as exc:
                failed += 1
                typer.echo(f"{printable(item.get('name'))}: {exc}", err=True)
                continue
            typer.echo(str(dest))
    if failed:
        raise typer.Exit(code=CtfdError.exit_code)


@app.command("run")
def run_command(
    url: str = _URL,
    budget: float = typer.Option(..., "--budget", help="USD ceiling for the whole event"),
    token: str | None = _TOKEN,
    insecure: bool = _INSECURE,
    model: list[str] = typer.Option(
        [], "--model", "-m", help="Model to use; repeat to try several (default: from your keys)"
    ),
    attempts: int = typer.Option(1, "--attempts", "-n", min=1, max=50, help="Tries per model"),
    parallel: int = typer.Option(2, "--parallel", "-p", min=1, max=16, help="Challenges at once"),
    max_cost: float | None = typer.Option(None, "--max-cost", help="USD ceiling per attempt (default: 0.50)"),
    only: list[str] = typer.Option([], "--only", help="Challenge id, name or category; repeatable"),
    skip: list[str] = typer.Option([], "--skip", help="Challenge id, name or category; repeatable"),
    submit: bool = typer.Option(False, "--submit", help="Send solved flags to the scoreboard"),
    watch: float | None = typer.Option(
        None, "--watch", min=1, help="Keep polling for new challenges, this many seconds apart"
    ),
    json_output: bool = typer.Option(False, "--json", help="Print the final state as one JSON line"),
) -> None:
    """Work through the open challenges. Without --submit, nothing is sent to the scoreboard.

    Exit code: 0 all solved, 2 a flag is held for approval, 3 some not solved, 130 interrupted.
    """
    with _reporting_errors():
        client = _client(url, token, insecure)
        cost = resolve_max_cost(max_cost)
        if budget <= 0 or cost <= 0:
            raise UsageError("--budget and --max-cost must be above 0")
        models = tuple(model) or (pick_model(),)
        for name in models:
            usable_model(name)
        options = Options(
            request=RunRequest(model=models[0], max_cost=cost, approval=resolve_approval(None)),
            budget=budget,
            models=models,
            attempts=attempts,
            parallel=parallel,
            only=tuple(only),
            skip=tuple(skip),
            submit=submit,
            watch=watch,
        )
        if options.ceiling > budget:
            raise UsageError(
                f"--budget ${budget:.2f} is below the ${options.ceiling:.2f} one challenge can cost; "
                "raise it, or lower --max-cost or --attempts"
            )
        if sys.stdin.isatty() and sys.stderr.isatty() and not json_output:
            offer_setup()
        event = run_event(client, options, notify=lambda message: typer.echo(message, err=True))

    entries: list[dict[str, Any]] = event.data["challenges"]
    if json_output:
        typer.echo(json.dumps({"type": "ctf.finished", **event.data}))
    else:
        solved = [e for e in entries if e["status"] == "solved"]
        typer.echo(
            f"\n{len(solved)} of {len(entries)} solved, ${event.spent:.4f} spent\n{event.path}", err=True
        )
        for e in entries:
            if e["flag"] and e["status"] in ("solved", "held"):
                sent = "submitted" if e["submitted"] == "correct" else "not submitted"
                held = "held, " if e["status"] == "held" else ""
                typer.echo(f"{e['name']}  {e['flag']}  ({held}{sent})")
    states = {e["status"] for e in entries if e["status"] != "skipped" or e["note"] == "not started: budget"}
    raise typer.Exit(code=0 if states <= {"solved"} else 2 if "held" in states else 3)
