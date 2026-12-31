"""The web interface: what the local server refuses, the flow it drives, and what an export contains."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

import pytest

from runectl.errors import UsageError
from runectl.trace.events import FlagCandidate, FlagDecision, ToolResultEvent
from runectl.trace.store import Store
from runectl.web.export import export_run
from runectl.web.server import Server, make_server

_SEPARATORS = chr(0x2028) + chr(0x2029)
_HOSTILE = "</script><script>alert(1)</script><!--" + _SEPARATORS + "<img src=x>"

_STUB = """
import json, sys, time
from runectl.trace.store import Store
args = sys.argv[1:]
run_id, writer = Store().new_run(challenge_name="stub", category="misc", model="m", provider="p",
                                 config_snapshot={"argv": args, "challenge": {}})
print(json.dumps({"run_id": run_id}), flush=True)
time.sleep(30)
"""


@pytest.fixture()
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Store:
    monkeypatch.setenv("RUNECTL_HOME", str(tmp_path / "home"))
    return Store()


@pytest.fixture()
def server(store: Store, tmp_path: Path) -> Iterator[Server]:
    stub = tmp_path / "stub.py"
    stub.write_text(_STUB)
    web = make_server(store, 0)
    web.command = [sys.executable, str(stub)]
    threading.Thread(target=web.serve_forever, daemon=True).start()
    yield web
    web.shutdown()
    web.server_close()
    web.stop_jobs()


def _held_run(store: Store, text: str = "benign placeholder") -> str:
    files = [str(Path.home() / "ctf-files" / "note.txt")]
    run_id, writer = store.new_run(
        challenge_name="placeholder", category="misc", model="m", provider="p",
        config_snapshot={"challenge": {"description": text, "files": files}},
    )
    writer.emit(
        ToolResultEvent(
            step=1, tool="run_command", ok=True, kind="output", duration_s=0.1, truncated=False,
            stdout=f"{text} {Path.home()}/ctf-files/note.txt {store.home}/x " + "A " * 50_000, stderr="",
        )
    )
    writer.emit(FlagCandidate(step=1, flag="flag{placeholder}", how_found="printed", provenance_seq=1))
    writer.emit(FlagDecision(step=1, flag="flag{placeholder}", decision="pending", reason="unsure"))
    writer.close()
    store.finish_run(run_id, outcome="candidate", exit_code=2, flag="flag{placeholder}")
    return run_id


def _request(
    web: Server, path: str, body: Any = None, *, token: str | None = None, **headers: str
) -> tuple[int, Any]:
    conn = HTTPConnection("127.0.0.1", web.server_port, timeout=60)
    headers.setdefault("X-Runectl-Token", web.token if token is None else token)
    payload = None if body is None else json.dumps(body)
    conn.request("GET" if body is None else "POST", path, payload, headers)
    response = conn.getresponse()
    raw = response.read()
    conn.close()
    is_json = response.headers["Content-Type"] == "application/json"
    return response.status, json.loads(raw) if is_json else raw.decode()


def test_refuses_what_it_should(server: Server, store: Store) -> None:
    run_id = _held_run(store)
    approve = f"/api/runs/{run_id}/approve"
    flag = {"flag": "flag{placeholder}"}
    assert _request(server, "/api/runs", token="")[0] == 401
    assert _request(server, "/api/runs", token="wrong")[0] == 401
    assert _request(server, "/api/runs", Host="evil.example")[0] == 403
    assert _request(server, "/", Host=f"evil.example:{server.server_port}")[0] == 403
    assert _request(server, approve, flag, Origin="http://evil.example")[0] == 403
    for bad in ("..", "%2e%2e", "..%2f..%2fetc", "nope"):
        assert _request(server, f"/api/runs/{bad}")[0] == 404
        assert _request(server, f"/api/runs/{bad}/approve", flag)[0] == 404
    assert store.read_manifest(run_id).outcome == "candidate"
    status, page = _request(server, "/", token="")
    assert status == 200 and server.token not in page


def test_list_read_approve(server: Server, store: Store) -> None:
    run_id = _held_run(store)
    assert [r["run_id"] for r in _request(server, "/api/runs")[1]["runs"]] == [run_id]
    run = _request(server, f"/api/runs/{run_id}")[1]
    assert run["held"] == ["flag{placeholder}"] and run["run"]["files"] == ["note.txt"]
    assert "config_snapshot" not in run["run"]
    assert [e["seq"] for e in _request(server, f"/api/runs/{run_id}?after=2")[1]["events"]] == [3]
    origin = f"http://127.0.0.1:{server.server_port}"
    approve = f"/api/runs/{run_id}/approve"
    assert _request(server, approve, {"flag": "flag{other}"}, Origin=origin)[0] == 409
    assert _request(server, approve, {"flag": "flag{placeholder}"}, Origin=origin)[0] == 200
    assert store.read_manifest(run_id).outcome == "solved"


def test_solve_resume_and_stop(server: Server, store: Store) -> None:
    upload = {"name": "../../note.txt", "data": base64.b64encode(b"placeholder").decode()}
    body = {"description": "--api-key=oops", "files": [upload], "models": ["a", "b"]}
    status, started = _request(server, "/api/solve", body)
    assert status == 200, started
    argv = store.read_manifest(started["run_id"]).config_snapshot["argv"]
    assert argv[:2] == ["solve", "--description=--api-key=oops"]
    saved = Path(next(a for a in argv if a.startswith("--file=")).removeprefix("--file="))
    assert saved.parent.parent == store.home / "uploads" and saved.read_bytes() == b"placeholder"
    assert {"--model=a", "--model=b", "--json", "--no-input"} <= set(argv)

    stop = f"/api/runs/{started['run_id']}/stop"
    assert _request(server, f"/api/runs/{started['run_id']}")[1]["stoppable"]
    assert _request(server, stop, {})[0] == 200
    server.jobs[0].process.wait(timeout=10)
    assert _request(server, stop, {})[0] == 409

    held = _held_run(store)
    again = {"wrong": "flag{placeholder}", "hint": "-h"}
    resumed = _request(server, f"/api/runs/{held}/resume", again)[1]
    argv = store.read_manifest(resumed["run_id"]).config_snapshot["argv"]
    assert argv[:4] == ["resume", held, "--hint=-h", "--wrong=flag{placeholder}"]
    assert _request(server, "/api/solve", {"description": " "})[0] == 400


def test_a_solve_that_dies_reports_why(server: Server) -> None:
    server.command = [sys.executable, "-c", "import sys; sys.exit('no provider key')"]
    assert _request(server, "/api/solve", {"description": "x"}) == (400, {"error": "no provider key"})


def test_the_cli_module_runs() -> None:
    argv = [sys.executable, "-m", "runectl.cli.app", "--version"]
    done = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and done.stdout.startswith("runectl ")


def test_event_files(server: Server, store: Store) -> None:
    for slug, text in (("good", json.dumps({"name": "x", "challenges": []})), ("torn", "{")):
        (store.home / "ctf" / slug).mkdir(parents=True)
        (store.home / "ctf" / slug / "event.json").write_text(text)
    assert [e["slug"] for e in _request(server, "/api/runs")[1]["events"]] == ["good"]


def test_export_is_inert_and_private(store: Store, tmp_path: Path) -> None:
    run_id = _held_run(store, _HOSTILE)
    out = tmp_path / "run.html"
    export_run(run_id, out, store=store)
    html = out.read_text(encoding="utf-8")
    blob = html.split('<script type="application/json" id="run-data">')[1].split("</script>")[0]
    assert not set("<>&" + _SEPARATORS) & set(blob)
    data = json.loads(blob)
    assert data["run"]["description"] == _HOSTILE
    assert str(Path.home()) not in html and str(store.home) not in html
    stdout = data["events"][0]["data"]["stdout"]
    assert len(stdout) < 41_000 and "[clipped:" in stdout
    assert "connect-src 'none'" in html
    assert "http://" not in html.replace("http://www.w3.org/2000/svg", "") and "https://" not in html
    with pytest.raises(UsageError, match="already exists"):
        export_run(run_id, out, store=store)
    with pytest.raises(UsageError, match="no such run"):
        export_run("../x", tmp_path / "other.html", store=store)


def test_export_refuses_an_unfinished_run(store: Store, tmp_path: Path) -> None:
    run_id, writer = store.new_run(
        challenge_name="x", category="misc", model="m", provider="p", config_snapshot={}
    )
    writer.close()
    with pytest.raises(UsageError, match="still going"):
        export_run(run_id, tmp_path / "x.html", store=store)
