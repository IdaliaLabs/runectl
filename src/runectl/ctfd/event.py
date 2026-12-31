"""Work through a scoreboard's open challenges, keeping <home>/ctf/<slug>/event.json current."""

from __future__ import annotations

import contextlib
import json
import os
import queue
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from runectl.challenges import challenge_from_file, normalize_category
from runectl.ctfd.client import Client, CtfdError, printable
from runectl.ctfd.pull import pull_challenge, slugify, slugs
from runectl.engine import RunRequest, solve
from runectl.errors import UsageError
from runectl.loop.runner import StopSignal, Verify
from runectl.trace.events import Event
from runectl.trace.store import Store

Notify = Callable[[str], None]

_MAX_WRONG = 3
_RETRY_WAITS_S = (20.0, 40.0, 60.0)
_WIND_DOWN_S = 30.0
_BY = "the scoreboard"


def easiest_first(item: dict[str, Any]) -> tuple[int, int, int]:
    return -int(item.get("solves") or 0), int(item.get("value") or 0), int(item["id"])


def selected(item: dict[str, Any], only: tuple[str, ...], skip: tuple[str, ...]) -> bool:
    """--only and --skip match a challenge id, name or category."""
    category = printable(item.get("category"))
    keys = {str(item["id"]), printable(item.get("name")), category, normalize_category(category) or ""}
    keys = {k.lower() for k in keys if k}
    if only and not keys & {o.lower() for o in only}:
        return False
    return not keys & {s.lower() for s in skip}


@dataclass(frozen=True)
class Options:
    request: RunRequest
    budget: float
    models: tuple[str, ...]
    attempts: int = 1
    parallel: int = 2
    only: tuple[str, ...] = ()
    skip: tuple[str, ...] = ()
    submit: bool = False
    watch: float | None = None

    @property
    def ceiling(self) -> float:
        """The most one challenge can spend."""
        return self.request.max_cost * self.attempts * len(self.models)


class EventState:
    """The state file. Every change goes through `update`, which rewrites it atomically."""

    def __init__(self, url: str, home: Path) -> None:
        parts = urlsplit(url)
        self.directory = home / "ctf" / slugify(f"{parts.netloc}{parts.path}", "event")
        self.path = self.directory / "event.json"
        self._lock = threading.RLock()
        self.data: dict[str, Any] = {
            "url": url, "name": parts.netloc, "started_at": time.time(), "updated_at": time.time(),
            "finished_at": None, "challenges": [],
        }
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                if saved["url"] != url:
                    raise UsageError(f"{self.path} belongs to {saved['url']}; move it aside first")
                self.data.update(saved, finished_at=None)
            except (ValueError, KeyError, TypeError) as exc:
                raise UsageError(f"{self.path} is unreadable; move it aside first") from exc
        for entry in self.data["challenges"]:
            if entry["status"] == "running":
                entry["status"] = "open"

    def merge(self, listing: list[dict[str, Any]]) -> None:
        """Add new challenges and refresh the scoreboard's numbers on known ones."""
        with self._lock:
            known = {entry["id"]: entry for entry in self.data["challenges"]}
            for item in listing:
                entry = known.get(item["id"])
                if entry is None:
                    entry = {
                        "id": item["id"], "name": "", "category": "", "value": 0, "solves": 0,
                        "status": "open", "flag": None, "submitted": None, "run_ids": [],
                        "cost_usd": 0.0, "note": "", "submissions": {},
                    }
                    self.data["challenges"].append(entry)
                entry.update(
                    name=printable(item.get("name")), category=printable(item.get("category")),
                    value=int(item.get("value") or 0), solves=int(item.get("solves") or 0),
                )
                if item.get("solved_by_me") and entry["status"] != "solved":
                    entry.update(status="solved", note="solved on the scoreboard")
            self.save()

    def entry(self, challenge_id: int) -> dict[str, Any]:
        entry: dict[str, Any] = next(e for e in self.data["challenges"] if e["id"] == challenge_id)
        return entry

    def update(self, entry: dict[str, Any], **changes: Any) -> None:
        with self._lock:
            entry.update(changes)
            self.save()

    def save(self) -> None:
        with self._lock:
            self.data["updated_at"] = time.time()
            self.directory.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=".event-", dir=self.directory)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(self.data, out, indent=1)
            os.replace(name, self.path)

    @property
    def spent(self) -> float:
        return float(sum(entry["cost_usd"] for entry in self.data["challenges"]))


def _submitter(
    client: Client, event: EventState, entry: dict[str, Any], submit: bool, stop: StopSignal, notify: Notify
) -> Verify:
    """The runner's `verify` callback for one challenge: the only place a flag leaves the machine."""
    lock = threading.Lock()
    label = entry["name"]

    def note(text: str) -> None:
        event.update(entry, note=text)
        notify(f"{label}: {text}")

    def record(flag: str, status: str | None) -> None:
        sent = dict(entry.get("submissions") or {})
        if status is None:
            sent.pop(flag, None)
        else:
            sent[flag] = status
        event.update(entry, submissions=sent)

    def send(flag: str) -> bool | None:
        for wait in (*_RETRY_WAITS_S, None):
            sent: dict[str, str] = entry.get("submissions") or {}
            if flag in sent:
                return None
            if sum(status == "incorrect" for status in sent.values()) >= _MAX_WRONG:
                note(f"not submitted: {_MAX_WRONG} wrong flags already sent")
                return None
            detail = client.challenge(entry["id"])
            limit = int(detail.get("max_attempts") or 0)
            if limit and limit - int(detail.get("attempts") or 0) <= 1:
                note("not submitted: the last attempt is left for the player")
                return None
            if stop.is_set():
                return None
            # Recorded before sending: a lost reply must not lead to the same flag going out twice.
            record(flag, "unconfirmed")
            status, message = client.attempt(entry["id"], flag)
            if status == "already_solved":
                # CTFd answers this to right and wrong flags alike once the team has solved it.
                status = message.split(" ", 1)[0].lower()
            if status == "correct":
                record(flag, "correct")
                event.update(entry, submitted="correct", note="")
                return True
            if status == "incorrect":
                record(flag, "incorrect")
                event.update(entry, submitted="incorrect")
                return False
            if status != "ratelimited":
                if status == "paused":
                    record(flag, None)
                    note("not submitted: the event is paused")
                else:
                    note(f"submission not confirmed: {message}")
                return None
            record(flag, None)
            if wait is None:
                break
            notify(f"{label}: rate limited, retrying in {wait:.0f}s")
            until = time.monotonic() + wait
            while time.monotonic() < until and not stop.is_set():
                time.sleep(min(0.2, wait))
        note("not submitted: still rate limited")
        return None

    def verify(flag: str, decision: str, reason: str) -> tuple[bool, str] | None:
        with lock:
            if (entry.get("submissions") or {}).get(flag) == "incorrect":
                return False, _BY
            if not submit or decision != "finalized":
                return None
            try:
                answer = send(flag)
            except CtfdError as exc:
                note(f"submission not confirmed: {exc}")
                return None
            return None if answer is None else (answer, _BY)

    return verify


def _send_earlier_solve(
    client: Client, event: EventState, entry: dict[str, Any], stop: StopSignal, notify: Notify
) -> None:
    """Submit a flag found by a run without --submit, instead of solving the challenge again."""
    flag = entry["flag"]
    if entry["status"] != "solved" or not flag or entry["note"] == "solved on the scoreboard":
        return
    if (entry.get("submissions") or {}).get(flag):
        return
    answer = _submitter(client, event, entry, True, stop, notify)(flag, "finalized", "")
    if answer is not None and not answer[0]:
        event.update(entry, status="open")


def _approved_flag(run_ids: list[str], store: Store) -> str | None:
    for run_id in reversed(run_ids):
        with contextlib.suppress(OSError, ValueError):
            manifest = store.read_manifest(run_id)
            if manifest.approved_at:
                return manifest.flag
    return None


def _cost_of(run_ids: list[str], store: Store) -> float:
    total = 0.0
    for run_id in run_ids:
        try:
            total += store.read_manifest(run_id).cost_usd
        except (OSError, ValueError):
            continue
    return total


def _work(
    client: Client, event: EventState, entry: dict[str, Any], slug: str, options: Options,
    store: Store, stop: StopSignal, notify: Notify,
) -> None:
    """One challenge, start to finish."""
    detail = client.challenge(entry["id"])
    if detail.get("solved_by_me"):
        event.update(entry, status="solved", note="solved on the scoreboard")
        return
    directory = event.directory / "challenges" / slug
    shutil.rmtree(directory, ignore_errors=True)
    pull_challenge(client, detail, directory)
    challenge = challenge_from_file(directory / "chal.toml")
    wrong = [f for f, status in (entry.get("submissions") or {}).items() if status == "incorrect"]
    if wrong:
        challenge = challenge.model_copy(
            update={"notes": "The scoreboard says these flags are wrong: " + ", ".join(wrong)}
        )

    run_ids: list[str] = []
    before = float(entry["cost_usd"])

    def on_event(emitted: Event) -> None:
        if emitted.run_id not in run_ids:
            run_ids.append(emitted.run_id)
            event.update(entry, run_ids=[*entry["run_ids"], emitted.run_id])

    # `solve` triggers its signal when it has a winner, so each challenge gets its own.
    own = StopSignal()
    stop.on_stop(own.trigger)
    if stop.is_set():
        own.trigger()

    result = None
    try:
        result = solve(
            challenge,
            options.request,
            models=options.models,
            attempts=options.attempts,
            store=store,
            on_event=on_event,
            notify=notify,
            verify=_submitter(client, event, entry, options.submit, own, notify),
            stop=own,
        )
    finally:
        cost = result.cost_usd if result is not None else _cost_of(run_ids, store)
        event.update(entry, cost_usd=round(before + cost, 6))

    status = {"solved": "solved", "candidate": "held", "stopped": "open"}.get(result.outcome, "failed")
    changes: dict[str, Any] = {"status": status}
    if result.flag:
        changes["flag"] = result.flag
        changes["submitted"] = {"correct": "correct", "incorrect": "incorrect"}.get(
            (entry.get("submissions") or {}).get(result.flag, "")
        )
    if status == "failed":
        changes["note"] = entry["note"] or result.outcome
    event.update(entry, **changes)


def run_event(
    client: Client, options: Options, *, notify: Notify, store: Store | None = None,
    stop: StopSignal | None = None,
) -> EventState:
    """Easiest first, `options.parallel` at a time, never past the budget. Returns the final state."""
    store = store or Store()
    stop = stop or StopSignal()
    event = EventState(client.url, store.home)
    done: queue.SimpleQueue[tuple[int, BaseException | None]] = queue.SimpleQueue()
    running: dict[int, threading.Thread] = {}
    tried: set[int] = set()

    def worker(entry: dict[str, Any], slug: str) -> None:
        failure: BaseException | None = None
        try:
            _work(client, event, entry, slug, options, store, stop, notify)
        except CtfdError as exc:
            event.update(entry, status="failed", note=str(exc))
            notify(f"{entry['name']}: {exc}")
        except BaseException as exc:
            # A missing key or a dead daemon fails every other challenge the same way.
            event.update(entry, status="failed", note=printable(exc)[:300] or type(exc).__name__)
            failure = exc
        done.put((entry["id"], failure))

    listing = client.challenges()
    try:
        while True:
            event.merge(listing)
            names = slugs(listing)
            todo = []
            for item in sorted(listing, key=easiest_first):
                entry = event.entry(item["id"])
                if entry["status"] == "held" and (flag := _approved_flag(entry["run_ids"], store)):
                    event.update(entry, status="solved", flag=flag, note="")
                if options.submit and selected(item, options.only, options.skip):
                    _send_earlier_solve(client, event, entry, stop, notify)
                if item["id"] in tried or entry["status"] == "solved":
                    continue
                if not selected(item, options.only, options.skip):
                    if entry["status"] in ("open", "skipped", "running"):
                        event.update(entry, status="skipped", note="excluded by --only/--skip")
                    continue
                if entry["status"] == "held" and not options.only:
                    continue  # waits for `runectl approve`; name it with --only to solve it again
                event.update(entry, status="open")
                todo.append(entry)

            out_of_budget = False
            while todo or running:
                while todo and len(running) < options.parallel:
                    committed = event.spent + options.ceiling * (len(running) + 1)
                    if committed > options.budget + 1e-9:
                        break
                    entry = todo.pop(0)
                    tried.add(entry["id"])
                    event.update(entry, status="running", note="")
                    notify(f"{entry['name']}: solving (${event.spent:.2f} of ${options.budget:.2f} spent)")
                    thread = threading.Thread(
                        target=worker, args=(entry, names[entry["id"]]), daemon=True
                    )
                    running[entry["id"]] = thread
                    thread.start()
                if not running:
                    out_of_budget = bool(todo)
                    for entry in todo:
                        event.update(entry, status="skipped", note="not started: budget")
                    break
                try:
                    # A short timeout keeps Ctrl-C responsive.
                    finished, failure = done.get(timeout=0.2)
                except queue.Empty:
                    continue
                running.pop(finished).join()
                if failure is not None:
                    raise failure
                entry = event.entry(finished)
                notify(f"{entry['name']}: {entry['status']}")

            if options.watch is None or out_of_budget or stop.is_set():
                break
            time.sleep(options.watch)
            try:
                listing = client.challenges()
            except CtfdError as exc:
                notify(str(exc))
    finally:
        if running:
            stop.trigger()
            deadline = time.monotonic() + _WIND_DOWN_S
            for thread in running.values():
                thread.join(max(0.0, deadline - time.monotonic()))
            for challenge_id in running:
                entry = event.entry(challenge_id)
                if entry["status"] in ("running", "failed"):
                    event.update(entry, status="open", note="stopped")
        event.data["finished_at"] = time.time()
        event.save()
    return event
