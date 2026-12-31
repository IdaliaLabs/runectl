"""The local web server behind ``runectl ui``.

It never runs the agent itself: a solve is a ``runectl solve --json`` subprocess, and everything
shown is read back from the run directory.
"""

from __future__ import annotations

import base64
import hmac
import json
import re
import secrets
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from runectl.cli.runs_cmd import approve_flag, pending_candidates
from runectl.errors import SandboxError
from runectl.providers.keys import list_keys
from runectl.providers.registry import MODEL_REGISTRY
from runectl.sandbox import arena_build
from runectl.trace.reader import load_run
from runectl.trace.store import Store
from runectl.web.export import LIVE_CLIP, csp, page_text, public_run

DEFAULT_PORT = 7331
_MAX_BODY = 64 * 1024 * 1024
_MAX_TEXT = 100_000
_START_WAIT_S = 90.0


class Failure(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class Job:
    """One solve or resume process started from the page."""

    def __init__(self, argv: list[str]) -> None:
        self.run_ids: list[str] = []
        self.started = threading.Event()
        self._stderr = tempfile.TemporaryFile()  # noqa: SIM115  (lives as long as the job)
        self.process = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=self._stderr,
            # Ctrl-C reaches only the server, whose one signal lets the job remove its sandbox.
            start_new_session=True,
        )
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self) -> None:
        assert self.process.stdout is not None
        # The pipe has to be drained for as long as the run lasts, or the child blocks.
        for line in self.process.stdout:
            try:
                run_id = json.loads(line).get("run_id")
            except (ValueError, AttributeError):
                continue
            if isinstance(run_id, str) and run_id not in self.run_ids:
                self.run_ids.append(run_id)
                self.started.set()
        self.process.wait()
        self.started.set()

    def error(self) -> str:
        self._stderr.seek(0)
        text = self._stderr.read().decode("utf-8", errors="replace").strip()
        return text[-2000:] or f"runectl exited with code {self.process.returncode}"


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, store: Store, port: int) -> None:
        super().__init__(("127.0.0.1", port), Handler)
        self.store = store
        self.token = secrets.token_urlsafe(24)
        self.jobs: list[Job] = []
        self.command = [sys.executable, "-m", "runectl.cli.app"]
        self.approving = threading.Lock()

    @property
    def url(self) -> str:
        # In the fragment, so the token is never sent in a request line or a Referer.
        return f"http://127.0.0.1:{self.server_port}/#t={self.token}"

    def stop_jobs(self) -> None:
        for job in self.jobs:
            if job.process.poll() is None:
                job.process.terminate()
        for job in self.jobs:
            try:
                job.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                job.process.kill()

    def job_for(self, run_id: str) -> Job | None:
        return next((j for j in self.jobs if run_id in j.run_ids and j.process.poll() is None), None)


def make_server(store: Store | None = None, port: int = DEFAULT_PORT) -> Server:
    """Bind ``port`` or the next free one after it."""
    store = store or Store()
    for candidate in range(port, port + 20) if port else ():
        try:
            return Server(store, candidate)
        except OSError:
            continue
    return Server(store, 0)


class Handler(BaseHTTPRequestHandler):
    server: Server
    timeout = 60

    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def _handle(self, method: str) -> None:
        try:
            url = urlsplit(self.path)
            hosts = {f"{name}:{self.server.server_port}" for name in ("127.0.0.1", "localhost")}
            # A rebound DNS name reaches this socket but still sends its own Host.
            if self.headers.get("Host") not in hosts:
                raise Failure(403, "unexpected Host header")
            if method == "GET" and url.path == "/":
                page = page_text()
                policy = csp(page, connect="'self'") + "; frame-ancestors 'none'"
                self._send(200, "text/html; charset=utf-8", page.encode(), policy)
                return
            if not url.path.startswith("/api/"):
                raise Failure(404, "not found")
            sent = self.headers.get("X-Runectl-Token", "")
            if not hmac.compare_digest(sent.encode(), self.server.token.encode()):
                raise Failure(401, "missing or wrong token; open the address that runectl ui printed")
            parts = url.path[len("/api/") :].strip("/").split("/")
            if method == "GET":
                self._json(200, self._get(parts, parse_qs(url.query)))
                return
            origin = self.headers.get("Origin")
            if origin is not None and origin not in {f"http://{host}" for host in hosts}:
                raise Failure(403, "cross-origin request")
            self._json(200, self._post(parts, self._body()))
        except Failure as exc:
            self._json(exc.status, {"error": str(exc)})
        except (ValueError, KeyError, TypeError) as exc:
            self._json(400, {"error": f"bad request: {exc}"})
        except OSError as exc:
            self._json(500, {"error": str(exc)})

    def _send(self, status: int, kind: str, body: bytes, policy: str = "default-src 'none'") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", policy)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, value: object) -> None:
        self._send(status, "application/json", json.dumps(value).encode())

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 <= length <= _MAX_BODY:
            raise Failure(413, "request too large (files are limited to about 45 MB in total)")
        body = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(body, dict):
            raise Failure(400, "expected a JSON object")
        return body

    def _run_id(self, value: str) -> str:
        # Only a name the store already lists ever becomes part of a path.
        if value not in self.server.store.list_run_ids():
            raise Failure(404, "no such run")
        return value

    def _get(self, parts: list[str], query: dict[str, list[str]]) -> object:
        store = self.server.store
        if parts == ["runs"]:
            return {
                "runs": [m.model_dump(mode="json", exclude={"config_snapshot"}) for m in store.list_runs()],
                "events": _event_files(store),
            }
        if len(parts) == 2 and parts[0] == "runs":
            run_id = self._run_id(parts[1])
            manifest, events = load_run(run_id, store=store)
            seen = list(events)
            after = int(query.get("after", ["0"])[0])
            result = public_run(manifest, [e for e in seen if e.seq > after], clip=LIVE_CLIP)
            result["held"] = list(pending_candidates(seen)) if manifest.finished_at else []
            result["stoppable"] = self.server.job_for(run_id) is not None
            return result
        if parts == ["setup"]:
            return _setup()
        if parts == ["models"]:
            keys = list_keys()
            return [
                {
                    "id": m.id,
                    "provider": m.provider,
                    "price_in": m.price_in,
                    "price_out": m.price_out,
                    "has_key": keys.get(m.provider, False),
                }
                for m in MODEL_REGISTRY.values()
                if not m.retired
            ]
        raise Failure(404, "not found")

    def _post(self, parts: list[str], body: dict[str, Any]) -> object:
        store = self.server.store
        if parts == ["solve"]:
            return self._start(_solve_args(store, body))
        if len(parts) != 3 or parts[0] != "runs":
            raise Failure(404, "not found")
        run_id, action = self._run_id(parts[1]), parts[2]
        if action == "stop":
            job = self.server.job_for(run_id)
            if job is None:
                raise Failure(409, "this run was not started from here, or it has ended")
            job.process.terminate()
            return {}
        if action == "approve":
            with self.server.approving:
                manifest, events = load_run(run_id, store=store)
                seen = list(events)
                flag = str(body.get("flag", ""))
                if manifest.finished_at is None or flag not in pending_candidates(seen):
                    raise Failure(409, "that flag is not waiting for approval")
                approve_flag(store, run_id, seen, flag)
            return {}
        if action == "resume":
            args = ["resume", run_id]
            if hint := _text(body, "hint"):
                args.append(f"--hint={hint}")
            if wrong := _text(body, "wrong"):
                args.append(f"--wrong={wrong}")
            return self._start(args)
        raise Failure(404, "not found")

    def _start(self, args: list[str]) -> object:
        # "--option=value" throughout, so a value that begins with "-" is still a value.
        job = Job([*self.server.command, *args, "--json", "--no-input"])
        self.server.jobs.append(job)
        job.started.wait(_START_WAIT_S)
        if job.run_ids:
            return {"run_id": job.run_ids[0]}
        if job.process.poll() is not None:
            raise Failure(400, job.error())
        return {"run_id": None}


def _text(body: dict[str, Any], key: str) -> str:
    value = str(body.get(key) or "").strip().replace("\0", "")
    if len(value) > _MAX_TEXT:
        raise Failure(413, f"{key} is longer than {_MAX_TEXT} characters; attach it as a file")
    return value


def _solve_args(store: Store, body: dict[str, Any]) -> list[str]:
    description = _text(body, "description")
    uploads = body.get("files") or []
    if not description and not uploads:
        raise Failure(400, "paste the challenge or add a file first")
    args = ["solve"]
    if description:
        args.append(f"--description={description}")
    if uploads:
        folder = store.home / "uploads" / secrets.token_hex(8)
        folder.mkdir(parents=True)
        for entry in uploads:
            name = re.split(r"[/\\]", str(entry["name"]).replace("\0", ""))[-1]
            if name in ("", ".", "..") or (folder / name).exists():
                raise Failure(400, f"unusable or repeated file name: {name!r}")
            (folder / name).write_bytes(base64.b64decode(entry["data"], validate=True))
            args.append(f"--file={folder / name}")
    for key in ("name", "category", "hint"):
        if value := _text(body, key):
            args.append(f"--{key}={value}")
    for model in body.get("models") or []:
        args.append(f"--model={model}")
    if body.get("attempts"):
        args.append(f"--attempts={int(body['attempts'])}")
    if body.get("max_cost") not in (None, ""):
        args.append(f"--max-cost={float(body['max_cost'])}")
    return args


def _event_files(store: Store) -> list[dict[str, Any]]:
    found = []
    for path in sorted((store.home / "ctf").glob("*/event.json")):
        try:
            event = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(event, dict) and isinstance(event.get("challenges"), list):
            found.append({**event, "slug": path.parent.name})
    return sorted(found, key=lambda e: str(e.get("started_at")), reverse=True)


def _setup() -> dict[str, object]:
    """What is missing before a solve can work. Keys are reported as present or not, never read out."""
    docker, image, tag = True, False, ""
    try:
        status = arena_build.inspect()
        image, tag = status.present, status.tag
    except (SandboxError, OSError):
        docker = False
    return {"docker": docker, "image": image, "image_tag": tag, "keys": list_keys()}
