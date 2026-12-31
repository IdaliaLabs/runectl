"""`runectl arena`: the sandbox image."""

from __future__ import annotations

import sys
from pathlib import Path

import typer

from runectl.errors import SandboxError
from runectl.sandbox import arena_build

app = typer.Typer(no_args_is_help=True, help="Set up the sandbox image that challenges run in.")


def _inspect() -> arena_build.ArenaStatus:
    try:
        return arena_build.inspect()
    except SandboxError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=exc.exit_code) from exc


@app.command("status")
def status_cmd() -> None:
    """Say whether the image is here and matches this version. Exits 4 if it is missing."""
    status = _inspect()
    if not status.present:
        typer.echo(f"{status.tag} is not here yet. {arena_build.REMEDY_MESSAGE}", err=True)
        raise typer.Exit(code=4)
    typer.echo(f"{status.tag}  {status.image_id}  {status.architecture or 'unknown architecture'}")
    if status.architecture_mismatch:
        typer.echo(
            arena_build.ARCH_WARNING.format(
                tag=status.tag, actual=status.architecture, expected=status.expected_architecture
            ),
            err=True,
        )
    typer.echo(
        "out of date: run `runectl arena setup`"
        if status.stale
        else "supplied by hand"
        if status.built_fingerprint is None
        else "up to date"
    )


@app.command("setup")
def setup_cmd(
    build: bool = typer.Option(False, "--build", help="Build it here without looking for a published one"),
    from_file: Path | None = typer.Option(None, "--from-file", help="Load a `docker save` file"),
    from_image: str | None = typer.Option(None, "--from-image", help="Use another image reference"),
) -> None:
    """Get the image: download the published one, or build it here (15 to 40 minutes)."""
    status = _inspect()
    if status.present and not status.stale and not (build or from_file or from_image):
        typer.echo(f"{status.tag} is up to date")
        return
    try:
        if from_file:
            arena_build.load_archive(from_file.expanduser())
        elif from_image:
            arena_build.pull_image(from_image)
        else:
            arena_build.setup(build_only=build)
    except SandboxError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=exc.exit_code) from exc
    except OSError as exc:
        typer.echo(f"could not run docker: {exc}", err=True)
        raise typer.Exit(code=4) from exc
    typer.echo(f"{status.tag} is ready")


def ask(question: str, *, default: bool = False) -> bool:
    """A yes or no question on stderr. `typer.confirm` also writes to stdout, where only the flag belongs."""
    typer.echo(f"{question} [{'Y/n' if default else 'y/N'}] ", nl=False, err=True)
    answer = sys.stdin.readline()
    if not answer.strip():
        return default and bool(answer)
    return answer.strip().lower() in ("y", "yes")


def offer_setup() -> None:
    """At a terminal, get the image now instead of failing with instructions."""
    status = _inspect()
    if status.present:
        return
    typer.echo(f"The sandbox image ({status.tag}, about 9 GB) is not here yet.", err=True)
    if ask("Download or build it now?", default=True):
        setup_cmd(build=False, from_file=None, from_image=None)
