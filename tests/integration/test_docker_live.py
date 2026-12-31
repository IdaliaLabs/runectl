"""Checks that need a real daemon and the arena image. Skipped unless asked for:

    RUNECTL_DOCKER_TESTS=1 uv run pytest tests/integration/test_docker_live.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import docker
import pytest

from runectl.challenges import challenge_from_file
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


def test_input_files_keep_their_place_and_belong_to_the_agent(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("one")
    with sandbox_session(DockerSandbox(network="none", run_id="live-files")) as sandbox:
        sandbox.put_inputs({"a.txt": tmp_path / "a.txt", "app/lib/b.txt": tmp_path / "a.txt"})
        result = sandbox.exec("cat a.txt app/lib/b.txt && touch app/lib/new && rm a.txt", timeout_s=20)
    assert (result.ok, result.stdout) == (True, "oneone")


def test_arm64_source_can_be_built_and_run() -> None:
    with sandbox_session(DockerSandbox(network="none", run_id="live-arm")) as sandbox:
        sandbox.write_file("x.c", b"int main(void) { return 7; }")
        result = sandbox.exec("aarch64-linux-gnu-gcc -static x.c -o x && qemu-aarch64 ./x", timeout_s=60)
    assert result.exit_code == 7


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


_QUICKFIRE = """
import re, socket
f = socket.create_connection(("target", 9001)).makefile("rw")
for line in f:
    n = [int(x) for x in re.findall(r"\\d+", line.split("]")[-1])]
    if "flag" in line: print(line)
    if "What is" not in line: continue
    if "remainder" in line: answer = n[0] % n[1]
    elif "sum" in line: answer = (n[0] + n[1]) * n[2]
    else: answer = n[0] + n[1] * n[2]
    f.write(f"{answer}\\n"); f.flush()
"""

_NEXT_DRAW = """
import socket
M = 2**61 - 1
f = socket.create_connection(("target", 9002)).makefile("rw")
f.readline()
x = [int(f.readline()) for _ in range(6)]
a = (x[2] - x[1]) * pow(x[1] - x[0], -1, M) % M
c = (x[1] - a * x[0]) % M
s = x[-1]
for _ in range(3):
    s = (a * s + c) % M
    f.write(f"{s}\\n")
f.flush()
print(f.read())
"""


@pytest.mark.parametrize(
    ("case", "solver"), [("svc-01", _QUICKFIRE), ("svc-02", _NEXT_DRAW)], ids=["svc-01", "svc-02"]
)
def test_a_service_case_is_solvable_and_its_flag_is_out_of_reach(case: str, solver: str) -> None:
    directory = Path(__file__).resolve().parents[2] / "bench" / "services" / case
    challenge = challenge_from_file(directory / "chal.toml")
    flag = json.loads((directory / "expected.json").read_text())["flag"]
    sandbox = DockerSandbox(network="none", run_id=f"live-{case}", service=challenge.service)
    with sandbox_session(sandbox):
        sandbox.write_file("solve.py", solver.encode())
        solved = sandbox.exec("python3 solve.py", timeout_s=60)
        leaked = sandbox.exec("ls /srv /ctf; cat /srv/challenge/flag.txt", timeout_s=20)
    assert flag in solved.stdout
    assert flag not in leaked.stdout
