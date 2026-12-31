"""The `runectl` command. Only this package prints."""

from __future__ import annotations

import typer
from typer._click.exceptions import UsageError

from runectl import __version__
from runectl.cli import (
    arena_cmd,
    bench_cmd,
    config_cmd,
    ctf_cmd,
    keys_cmd,
    models_cmd,
    replay_cmd,
    runs_cmd,
    solve_cmd,
    ui_cmd,
    writeup_cmd,
)
from runectl.errors import RunectlError


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"runectl {__version__}")
        raise typer.Exit()


app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="An AI agent that solves CTF challenges in a Docker sandbox and shows its evidence.",
)


@app.callback()
def _root(
    version: bool = typer.Option(
        False, "--version", callback=_version_callback, is_eager=True, help="Print the version and exit."
    ),
) -> None:
    return


_SOLVE, _RUNS, _SETUP = "Solve", "Look at runs", "Set up and measure"

app.command("solve", rich_help_panel=_SOLVE)(solve_cmd.solve_command)
app.command("resume", rich_help_panel=_SOLVE)(solve_cmd.resume_command)
app.command("approve", rich_help_panel=_SOLVE)(runs_cmd.approve_command)
app.add_typer(ctf_cmd.app, name="ctf", rich_help_panel=_SOLVE)
app.command("ui", rich_help_panel=_SOLVE)(ui_cmd.ui_command)

app.command("runs", rich_help_panel=_RUNS)(runs_cmd.runs_command)
app.command("show", rich_help_panel=_RUNS)(runs_cmd.show_command)
app.command("writeup", rich_help_panel=_RUNS)(writeup_cmd.writeup_command)
app.command("attach", rich_help_panel=_RUNS)(runs_cmd.attach_command)
app.command("replay", rich_help_panel=_RUNS)(replay_cmd.replay_command)
app.command("export", rich_help_panel=_RUNS)(ui_cmd.export_command)

app.add_typer(arena_cmd.app, name="arena", rich_help_panel=_SETUP)
app.add_typer(keys_cmd.app, name="keys", rich_help_panel=_SETUP)
app.add_typer(models_cmd.app, name="models", rich_help_panel=_SETUP)
app.add_typer(config_cmd.app, name="config", rich_help_panel=_SETUP)
app.add_typer(bench_cmd.app, name="bench", rich_help_panel=_SETUP)


def main() -> None:
    # Click exits 2 on a bad command line, but 2 means "flag held for approval" here,
    # so usage errors are turned into 6.
    try:
        code = app(standalone_mode=False)
    except UsageError as exc:
        exc.show()
        raise SystemExit(6) from None
    except (typer.Abort, KeyboardInterrupt):
        raise SystemExit(130) from None
    except RunectlError as exc:
        typer.echo(str(exc), err=True)
        raise SystemExit(exc.exit_code) from None
    raise SystemExit(int(code) if code else 0)


if __name__ == "__main__":
    main()
