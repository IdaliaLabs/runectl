"""`runectl ctf` against an in-process stand-in for CTFd; the engine is replaced, the HTTP is real."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from runectl.cli.ctf_cmd import app
from runectl.ctfd import event as ctf_event
from runectl.ctfd.client import Client, CtfdError
from runectl.ctfd.event import EventState, Options, run_event
from runectl.engine import RunRequest, SolveResult
from runectl.errors import SandboxError
from runectl.loop.runner import StopSignal
from runectl.trace.store import Store

TOKEN = "ctfd_placeholder_token"


def _challenge(challenge_id: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": challenge_id, "type": "standard", "name": f"task {challenge_id}", "category": "misc",
        "value": 100, "solves": 10 - challenge_id, "solved_by_me": False,
        "description": "<p>placeholder</p>", "max_attempts": 0, "attempts": 0, "files": [],
        "flag": f"flag{{{challenge_id}}}", **extra,
    }


class Scoreboard:
    def __init__(self) -> None:
        self.challenges = [_challenge(1), _challenge(2)]
        self.submissions: list[tuple[int, str]] = []
        self.replies: list[tuple[int, str]] = []  # forced (HTTP status, status word), used first
        self.message = ""
        self.file_auth: list[str | None] = []
        self.other: Scoreboard | None = None
        self.url = ""


def _handler(board: Scoreboard) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(self, status: int, body: bytes, location: str | None = None) -> None:
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: Any) -> None:
            self._send(status, json.dumps({"success": True, "data": data}).encode())

        def do_GET(self) -> None:
            auth = self.headers.get("Authorization")
            if self.path.startswith("/files/"):
                board.file_auth.append(auth)
                if "away" in self.path and board.other:
                    self._send(302, b"", location=f"{board.other.url}/files/landed")
                elif "big" in self.path:
                    self._send(200, b"x" * 4096)
                else:
                    self._send(200, b"placeholder")
                return
            if auth != f"Token {TOKEN}" or self.headers.get("Content-Type") != "application/json":
                self._send(401, b"{}")
            elif self.path == "/api/v1/challenges":
                hidden = {"id": 99, "type": "hidden", "name": "???"}
                listed = [{k: v for k, v in c.items() if k != "flag"} for c in board.challenges]
                self._json(200, [*listed, hidden])
            else:
                wanted = int(self.path.rsplit("/", 1)[1])
                self._json(200, next(c for c in board.challenges if c["id"] == wanted))

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            challenge = next(c for c in board.challenges if c["id"] == body["challenge_id"])
            board.submissions.append((challenge["id"], body["submission"]))
            if board.replies:
                code, status = board.replies.pop(0)
            elif body["submission"] == challenge["flag"]:
                code, status = 200, "correct"
            else:
                code, status = 200, "incorrect"
                challenge["attempts"] += 1
            self._json(code, {"status": status, "message": board.message or f"{status} {TOKEN}"})

    return Handler


@contextmanager
def _serve(board: Scoreboard) -> Iterator[Scoreboard]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(board))
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    board.url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield board
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def board(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Scoreboard]:
    monkeypatch.setenv("RUNECTL_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(ctf_event, "_RETRY_WAITS_S", (0.01, 0.01))
    for name in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.delenv(name, raising=False)
    with _serve(Scoreboard()) as other, _serve(Scoreboard()) as board:
        board.other = other
        yield board


class Solver:
    """Stands in for `engine.solve`: offers each scripted flag to `verify` like the runner does."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, cost: float = 0.1) -> None:
        self.flags: dict[str, list[str]] = {}
        self.decision = "finalized"
        self.cost = cost
        self.seen: list[str] = []
        self.answers: list[tuple[bool, str] | None] = []
        self.notes: list[str] = []
        monkeypatch.setattr(ctf_event, "solve", self)

    def __call__(self, challenge: Any, request: RunRequest, **kwargs: Any) -> SolveResult:
        self.seen.append(challenge.name)
        self.notes.append(challenge.notes)
        number = challenge.name.split()[-1]
        flag = None
        for offered in self.flags.get(challenge.name, [f"flag{{{number}}}"]):
            answer = kwargs["verify"](offered, self.decision, "test")
            self.answers.append(answer)
            if answer is None or answer[0]:
                flag = offered
                break
        outcome = "exhausted" if flag is None else "candidate" if self.decision == "pending" else "solved"
        cost = self.cost

        class Result(SolveResult):
            @property
            def cost_usd(self) -> float:
                return cost

        return Result(outcome, flag, 0, None, ())


def _run(
    board: Scoreboard, *, submit: bool = True, budget: float = 10.0, parallel: int = 2,
    stop: StopSignal | None = None,
) -> EventState:
    options = Options(
        request=RunRequest(model="claude-sonnet-5", max_cost=0.5), budget=budget,
        models=("claude-sonnet-5",), parallel=parallel, submit=submit,
    )
    return run_event(Client(board.url, TOKEN), options, notify=lambda _message: None, stop=stop)


def _statuses(event: EventState) -> list[str]:
    return [entry["status"] for entry in event.data["challenges"]]


def test_submits_and_records_without_the_token(board: Scoreboard, monkeypatch: pytest.MonkeyPatch) -> None:
    solver = Solver(monkeypatch)
    event = _run(board, parallel=1)
    assert solver.seen == ["task 1", "task 2"]
    assert board.submissions == [(1, "flag{1}"), (2, "flag{2}")]
    saved = json.loads(event.path.read_text())
    assert TOKEN not in event.path.read_text()
    assert [c["submitted"] for c in saved["challenges"]] == ["correct", "correct"]
    assert saved["finished_at"] is not None
    assert [c["id"] for c in saved["challenges"]] == [1, 2]  # the locked one is left out

    _run(board)
    assert len(solver.seen) == 2 and len(board.submissions) == 2


def test_nothing_is_sent_without_submit(board: Scoreboard, monkeypatch: pytest.MonkeyPatch) -> None:
    solver = Solver(monkeypatch)
    event = _run(board, submit=False)
    assert board.submissions == []
    assert _statuses(event) == ["solved", "solved"]
    assert [e["flag"] for e in event.data["challenges"]] == ["flag{1}", "flag{2}"]

    # A later run with --submit sends what was found, without solving it again.
    event = _run(board, submit=True)
    assert board.submissions == [(1, "flag{1}"), (2, "flag{2}")] and len(solver.seen) == 2
    assert [e["submitted"] for e in event.data["challenges"]] == ["correct", "correct"]


def test_a_held_flag_is_never_sent(board: Scoreboard, monkeypatch: pytest.MonkeyPatch) -> None:
    Solver(monkeypatch).decision = "pending"
    assert _statuses(_run(board)) == ["held", "held"]
    assert board.submissions == []


def test_three_wrong_at_most_and_none_twice(board: Scoreboard, monkeypatch: pytest.MonkeyPatch) -> None:
    board.challenges = board.challenges[:1]
    solver = Solver(monkeypatch)
    solver.flags["task 1"] = ["no{a}", "no{a}", "no{b}", "no{c}", "no{d}"]
    event = _run(board)
    assert [flag for _, flag in board.submissions] == ["no{a}", "no{b}", "no{c}"]
    assert solver.answers[:2] == [(False, "the scoreboard")] * 2
    assert event.data["challenges"][0]["submitted"] is None


def test_a_restart_remembers_wrong_flags(board: Scoreboard, monkeypatch: pytest.MonkeyPatch) -> None:
    board.challenges = board.challenges[:1]
    solver = Solver(monkeypatch)
    solver.flags["task 1"] = ["no{a}"]
    assert _statuses(_run(board)) == ["failed"]
    _run(board)
    assert board.submissions == [(1, "no{a}")]
    assert "no{a}" in solver.notes[-1]


@pytest.mark.parametrize(("limit", "used"), [(1, 0), (3, 2)])
def test_the_last_attempt_is_left(
    board: Scoreboard, monkeypatch: pytest.MonkeyPatch, limit: int, used: int
) -> None:
    board.challenges = [_challenge(1, max_attempts=limit, attempts=used)]
    Solver(monkeypatch)
    event = _run(board)
    assert board.submissions == []
    assert "last attempt" in event.data["challenges"][0]["note"]


def test_rate_limit_retries_then_succeeds(board: Scoreboard, monkeypatch: pytest.MonkeyPatch) -> None:
    board.challenges = board.challenges[:1]
    board.replies = [(429, "ratelimited"), (403, "ratelimited")]
    Solver(monkeypatch)
    assert _run(board).data["challenges"][0]["submitted"] == "correct"
    assert len(board.submissions) == 3


@pytest.mark.parametrize(
    ("replies", "sent"),
    [([(429, "ratelimited")] * 5, 3), ([(403, "paused")], 1), ([(200, "partial")], 1)],
)
def test_unaccepted_submissions_stay_unconfirmed(
    board: Scoreboard, monkeypatch: pytest.MonkeyPatch, replies: list[tuple[int, str]], sent: int
) -> None:
    board.challenges = board.challenges[:1]
    board.replies = list(replies)
    solver = Solver(monkeypatch)
    entry = _run(board).data["challenges"][0]
    assert solver.answers == [None]
    assert len(board.submissions) == sent
    assert entry["submitted"] is None and entry["note"] and TOKEN not in entry["note"]


@pytest.mark.parametrize(
    ("message", "submitted"),
    [
        ("Correct but you already solved this", "correct"),
        ("Incorrect but you already solved this", "incorrect"),
    ],
)
def test_already_solved_follows_the_message(
    board: Scoreboard, monkeypatch: pytest.MonkeyPatch, message: str, submitted: str
) -> None:
    board.challenges = board.challenges[:1]
    board.replies, board.message = [(200, "already_solved")], message
    Solver(monkeypatch)
    assert _run(board).data["challenges"][0]["submitted"] == submitted


def test_budget_stops_new_challenges(board: Scoreboard, monkeypatch: pytest.MonkeyPatch) -> None:
    board.challenges = [_challenge(n) for n in (1, 2, 3)]
    solver = Solver(monkeypatch, cost=0.4)
    event = _run(board, budget=1.0)
    # Both first ceilings fit; after spending 0.8 a third 0.5 does not.
    assert len(solver.seen) == 2
    assert event.data["challenges"][2]["note"] == "not started: budget"
    # Money already spent still counts after a restart.
    _run(board, budget=1.0)
    assert len(solver.seen) == 2


def test_a_stop_leaves_the_challenge_open(board: Scoreboard, monkeypatch: pytest.MonkeyPatch) -> None:
    board.challenges = board.challenges[:1]
    stop = StopSignal()

    def stopped(challenge: Any, request: RunRequest, **kwargs: Any) -> SolveResult:
        stop.trigger()
        assert kwargs["stop"].is_set()
        return SolveResult("stopped", None, 130, None, ())

    monkeypatch.setattr(ctf_event, "solve", stopped)
    assert _statuses(_run(board, stop=stop)) == ["open"]


def test_an_engine_failure_ends_the_event(board: Scoreboard, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: Any, **kwargs: Any) -> SolveResult:
        raise SandboxError("no docker")

    monkeypatch.setattr(ctf_event, "solve", broken)
    with pytest.raises(SandboxError):
        _run(board, parallel=1)


def test_downloads_drop_the_token_off_origin_and_are_capped(board: Scoreboard, tmp_path: Path) -> None:
    assert board.other
    client = Client(board.url, TOKEN, max_bytes=1024)
    client.download("/files/plain?token=x", tmp_path / "a")
    client.download("/files/away", tmp_path / "b")
    client.download(f"{board.other.url}/files/direct", tmp_path / "c")
    assert board.file_auth == [f"Token {TOKEN}"] * 2
    assert board.other.file_auth == [None, None]
    with pytest.raises(CtfdError, match="larger than"):
        client.download("/files/big", tmp_path / "d")
    with pytest.raises(CtfdError, match="not an http"):
        client.download("file:///etc/hosts", tmp_path / "e")


def test_cli_list_and_pull(board: Scoreboard, tmp_path: Path) -> None:
    runner = CliRunner()
    board.challenges[0]["files"] = ["/files/abc/note.txt?token=x"]
    env = {"CTFD_TOKEN": TOKEN}
    listed = runner.invoke(app, ["list", board.url, "--json"], env=env)
    assert [json.loads(line)["id"] for line in listed.stdout.splitlines()] == [1, 2]
    out = tmp_path / "pulled"
    assert runner.invoke(app, ["pull", board.url, "-o", str(out)], env=env).exit_code == 0
    assert (out / "task-1" / "files" / "note.txt").read_text() == "placeholder"
    (out / "task-1" / "chal.toml").write_text("mine")
    assert runner.invoke(app, ["pull", board.url, "-o", str(out)], env=env).exit_code == 0
    assert (out / "task-1" / "chal.toml").read_text() == "mine"
    refused = runner.invoke(app, ["list", board.url, "--token", "wrong"])
    assert refused.exit_code == 5 and "rejected the access token" in refused.output


def test_cli_run_needs_a_budget(board: Scoreboard) -> None:
    assert CliRunner().invoke(app, ["run", board.url]).exit_code != 0


def test_a_held_flag_waits_and_is_sent_once_approved(
    board: Scoreboard, monkeypatch: pytest.MonkeyPatch
) -> None:
    board.challenges = board.challenges[:1]
    solver = Solver(monkeypatch)
    solver.decision = "pending"
    event = _run(board)
    store = Store()
    run_id, writer = store.new_run(
        challenge_name="task 1", category="misc", model="m", provider="local", config_snapshot={}
    )
    writer.close()
    event.update(event.data["challenges"][0], run_ids=[run_id])
    assert _statuses(_run(board)) == ["held"] and len(solver.seen) == 1

    store.approve_flag(run_id, flag="flag{1}")
    assert _statuses(_run(board)) == ["solved"]
    assert board.submissions == [(1, "flag{1}")] and len(solver.seen) == 1
