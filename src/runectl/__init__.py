"""runectl — an agentic CTF solver CLI (Idalia Labs)."""

from importlib.metadata import PackageNotFoundError, version

try:
    # Read from the installed metadata so it cannot drift from pyproject.toml.
    __version__ = version("runectl")
except PackageNotFoundError:  # running from a source tree that was never installed
    __version__ = "0.0.0"
