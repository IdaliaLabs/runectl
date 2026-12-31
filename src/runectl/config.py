"""Paths and tunable defaults.

The tunable values are unmeasured starting points; `runectl bench` is the way to tune them.
"""

from __future__ import annotations

import os
from pathlib import Path

# Trace/store home; overridable for tests and multi-instance use.
RUNECTL_HOME_ENV = "RUNECTL_HOME"
RUNECTL_CONFIG_ENV = "RUNECTL_CONFIG_HOME"


def runectl_home() -> Path:
    """~/.local/share/runectl, or $RUNECTL_HOME (XDG_DATA_HOME-relative)."""
    override = os.environ.get(RUNECTL_HOME_ENV)
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return base / "runectl"


def runectl_config_dir() -> Path:
    """~/.config/runectl, or $RUNECTL_CONFIG_HOME (XDG_CONFIG_HOME-relative)."""
    override = os.environ.get(RUNECTL_CONFIG_ENV)
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "runectl"


def keys_file_path() -> Path:
    return runectl_config_dir() / "keys.json"


# Event values larger than this are written to artifacts/ and referenced by digest.
ARTIFACT_SPILL_THRESHOLD_BYTES = 8_000

# Large enough that a single disassembled function is not cut down to its head and tail.
DEFAULT_TOOL_OUTPUT_LIMIT = 12_000

# History size, in characters, that triggers compaction. Roughly 50-60K tokens: under the smallest
# registered context window and under the prompt size where one provider's price rises.
DEFAULT_MAX_HISTORY_CHARS = 200_000

# Default hard spend ceiling for one run, in USD. Override with --max-cost; 0 disables it.
DEFAULT_MAX_COST_USD = 0.50

# Retries use exponential backoff with jitter on 429, 5xx and timeouts.
DEFAULT_RETRY_ATTEMPTS = 4

# Sandbox resource limits.
SANDBOX_MEM_LIMIT = "2g"
SANDBOX_CPUS = 2.0
# Outside SANDBOX_WORKDIR: `search_flag` greps that directory, and a log of command output inside it
# would let an echoed guess reappear as fresh provenance.
SANDBOX_LIVE_LOG_PATH = "/tmp/.agent_live.log"
# Cap per captured stream: `container.exec_run` buffers the whole stream in host memory.
SANDBOX_OUTPUT_CAP_BYTES = 1_000_000
SANDBOX_WORKDIR = "/ctf"

# CTF binaries are overwhelmingly x86-64, so the arena is built as x86-64 on any host (emulated on arm64).
SANDBOX_PLATFORM = "linux/amd64"

# Bounds process count, which the memory and CPU caps do not; Docker's default is unlimited.
SANDBOX_PIDS_LIMIT = 512

# Docker's default TERM=dumb makes pwntools print a warning on every import, which costs tokens.
# Set at run time so it also covers an arena loaded with `arena ensure --from-file`.
SANDBOX_ENV: dict[str, str] = {"TERM": "xterm-256color"}

# Predictable names let a user attach to a live run with `docker exec -it runectl-<run_id> bash`.
CONTAINER_NAME_PREFIX = "runectl-"
