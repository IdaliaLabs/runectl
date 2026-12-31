"""Checks that need a real daemon and the arena image. Skipped unless asked for:

    RUNECTL_DOCKER_TESTS=1 uv run pytest tests/integration/test_docker_live.py
"""

from __future__ import annotations

import os
from pathlib import Path

import docker
import pytest

from runectl.errors import SandboxError
from runectl.sandbox.base import ServiceSpec, sandbox_session
from runectl.sandbox.docker import DockerSandbox

pytestmark = pytest.mark.skipif(
    not os.environ.get("RUNECTL_DOCKER_TESTS"), reason="set RUNECTL_DOCKER_TESTS=1 to run"
)


def _leftovers(prefix: str) -> list[str]:
    client = docker.from_env()
    found = [*client.containers.list(all=True), *client.networks.list()]
    return [item.name for item in found if item.name and item.name.startswith(prefix)]


def test_foreground_output_survives_a_backgrounded_process() -> None:
    with sandbox_session(DockerSandbox(network="none", run_id="live-bg")) as sandbox:
        result = sandbox.exec("sleep 30 & echo printed; echo oops >&2", timeout_s=20)
    assert (result.stdout, result.stderr) == ("printed\n", "oops\n")


def test_a_service_is_reachable_and_its_files_are_not(tmp_path: Path) -> None:
    (tmp_path / "hello.txt").write_text("hello from the service")
    service = ServiceSpec(command="python3 -m http.server 8000", port=8000, directory=tmp_path)
    sandbox = DockerSandbox(network="none", run_id="live-svc", service=service)
    with sandbox_session(sandbox):
        page = sandbox.exec("curl -s http://target:8000/hello.txt", timeout_s=20)
        local = sandbox.exec("find / -name hello.txt 2>/dev/null", timeout_s=30)
        outside = sandbox.exec("curl -s -m 5 https://example.com", timeout_s=20)
    assert page.stdout == "hello from the service"
    assert local.stdout == ""
    assert not outside.ok
    assert _leftovers("runectl-live-svc") == []


def test_a_service_that_never_starts_is_reported_and_cleaned_up(tmp_path: Path) -> None:
    service = ServiceSpec(command="echo no such app; exit 1", port=8000, directory=tmp_path)
    sandbox = DockerSandbox(network="none", run_id="live-bad", service=service)
    with pytest.raises(SandboxError, match="no such app"), sandbox_session(sandbox):
        pass
    assert _leftovers("runectl-live-bad") == []
