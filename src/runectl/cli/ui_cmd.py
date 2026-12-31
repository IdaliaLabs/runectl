"""``runectl ui`` and ``runectl export``."""

from __future__ import annotations

import signal
import sys
import webbrowser
from pathlib import Path

import typer

from runectl.errors import RunectlError
from runectl.web.export import export_run
from runectl.web.server import DEFAULT_PORT, make_server


def ui_command(
    port: int = typer.Option(
        DEFAULT_PORT, "--port", min=0, max=65000, help="Port on 127.0.0.1; the next free one if taken"
    ),
    no_open: bool = typer.Option(False, "--no-open", help="Print the address without opening a browser"),
) -> None:
    """Open the web interface on this machine. Ctrl-C stops it and the runs started from it."""
    server = make_server(port=port)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    typer.echo(server.url)
    typer.echo("Ctrl-C to stop.", err=True)
    if not no_open:
        webbrowser.open(server.url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.stop_jobs()


def export_command(
    run_id: str = typer.Argument(..., help="A finished run"),
    output: Path | None = typer.Option(None, "--output", "-o", help="Where to write [default: RUN_ID.html]"),
) -> None:
    """Write a finished run as one HTML file that opens without a server."""
    out = output or Path(f"{run_id}.html")
    try:
        export_run(run_id, out)
    except RunectlError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=exc.exit_code) from exc
    typer.echo(str(out))
