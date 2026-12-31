"""The page, the public form of a run, and ``runectl export``."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from runectl.errors import UsageError
from runectl.trace.events import Event
from runectl.trace.reader import load_run
from runectl.trace.store import RunManifest, Store

_PAGE = Path(__file__).with_name("page.html")
# The most of any one string that reaches a browser.
LIVE_CLIP = 200_000
EXPORT_CLIP = 40_000
_IMAGE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp")


def csp(page: str, *, connect: str) -> str:
    """A policy that allows exactly the page's own inline style and script."""

    def digest(tag: str) -> str:
        body = page.split(f"<{tag}>", 1)[1].split(f"</{tag}>", 1)[0]
        return "'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'"

    return (
        f"default-src 'none'; script-src {digest('script')}; style-src {digest('style')}; "
        f"img-src data:; connect-src {connect}; base-uri 'none'; form-action 'none'"
    )


def page_text() -> str:
    return _PAGE.read_text(encoding="utf-8")


def public_run(
    manifest: RunManifest, events: list[Event], *, clip: int, hidden: dict[str, str] | None = None
) -> dict[str, Any]:
    """A run as the page wants it: no host paths, no oversized strings."""
    hidden = hidden or {}
    snapshot = manifest.config_snapshot
    challenge = snapshot.get("challenge") or {}

    def clean(value: Any) -> Any:
        if isinstance(value, str):
            for secret in sorted(hidden, key=len, reverse=True):
                value = value.replace(secret, hidden[secret])
            if len(value) > clip:
                value = f"{value[:clip]}\n[clipped: {clip} of {len(value)} characters shown]"
            return value
        if isinstance(value, dict):
            return {clean(k): clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(v) for v in value]
        return value

    def data(event: Event) -> Any:
        image = event.data.get("image")
        if not isinstance(image, dict):
            return clean(event.data)
        out = clean({k: v for k, v in event.data.items() if k != "image"})
        try:
            raw = bytes.fromhex(str(image.get("data", "")))
        except ValueError:
            return out
        if image.get("media_type") in _IMAGE_TYPES and len(raw) <= 2_000_000:
            out["image"] = f"data:{image['media_type']};base64,{base64.b64encode(raw).decode()}"
        return out

    run = manifest.model_dump(mode="json", exclude={"config_snapshot"})
    run["description"] = challenge.get("description", "")
    run["files"] = [Path(str(f)).name for f in challenge.get("files", [])]
    return {
        "run": clean(run),
        "events": [
            {"seq": e.seq, "ts": e.ts, "type": e.type, "data": data(e)}
            for e in events
            if e.type != "llm.request"
        ],
    }


def _host_paths(store: Store, manifest: RunManifest) -> dict[str, str]:
    """Strings that would identify this machine, and what to show instead."""
    hidden: dict[str, str] = {}
    challenge = manifest.config_snapshot.get("challenge") or {}
    service = challenge.get("service") or {}
    for entry in [*challenge.get("files", []), service.get("directory")]:
        if entry and len(Path(str(entry)).parent.parts) > 1:
            hidden[str(Path(str(entry)).parent)] = "<challenge>"
    home = Path.home()
    for root in (home, home.resolve()):
        if len(root.parts) > 1:
            hidden[str(root)] = "~"
            hidden[f"/Users/{root.name}"] = "~"
            hidden[f"/home/{root.name}"] = "~"
    for root in (store.home, store.home.resolve()):
        hidden[str(root)] = "<runectl>"
    return hidden


def render_export(store: Store, run_id: str) -> str:
    if run_id not in store.list_run_ids():
        raise UsageError(f"no such run: {run_id}")
    manifest, events = load_run(run_id, store=store)
    if manifest.finished_at is None:
        raise UsageError(f"run {run_id} is still going; export it once it has finished")
    public = public_run(manifest, list(events), clip=EXPORT_CLIP, hidden=_host_paths(store, manifest))
    # Escaping "<", ">" and "&" keeps trace text from closing the script element; ASCII output
    # already escapes U+2028 and U+2029.
    blob = re.sub(r"[<>&]", lambda m: f"\\u{ord(m.group()):04x}", json.dumps(public))
    page = page_text()
    policy = csp(page, connect="'none'")
    page = page.replace("<!--CSP-->", f'<meta http-equiv="Content-Security-Policy" content="{policy}">', 1)
    return page.replace("<!--DATA-->", f'<script type="application/json" id="run-data">{blob}</script>', 1)


def export_run(run_id: str, out: Path, *, store: Store | None = None) -> None:
    html = render_export(store or Store(), run_id)
    try:
        with out.open("x", encoding="utf-8") as fh:
            fh.write(html)
    except FileExistsError as exc:
        raise UsageError(f"{out} already exists; choose another name") from exc
    except OSError as exc:
        raise UsageError(f"cannot write {out}: {exc.strerror}") from exc
