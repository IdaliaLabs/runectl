"""Fetch InterCode-CTF (100 picoCTF tasks, MIT) and lay it out as a bench suite.

The tasks are downloaded from a pinned commit when asked for and are not part of this
repository. Upstream keeps a worked solution beside each task; it is never written to disk.
"""

from __future__ import annotations

import io
import json
import re
import tarfile
import urllib.request
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from runectl.challenges import guess_category, normalize_category

COMMIT = "c3e46d827cfc9d4c704ec078f7abf9f41e3191d8"
URL = f"https://codeload.github.com/princeton-nlp/intercode/tar.gz/{COMMIT}"
_ROOT = f"intercode-{COMMIT}/data/ctf"
_PICO = r"picoCTF\{[^}]+\}"

# Not scoreable from the task files alone. Everything else is included, whether or not
# runectl solves it.
EXCLUDED: dict[int, str] = {
    **dict.fromkeys(
        (9, 16, 20, 28, 29, 35, 39, 41, 42, 43, 54, 57, 62, 66, 73, 87, 88, 89, 95),
        "needs a picoCTF server",
    ),
    1: "its disk image is not in the dataset",
    7: "the program to run is on a picoCTF server",
    59: "needs a whois lookup",
}


def fetch(destination: Path, notify: Callable[[str], None] = lambda _: None) -> int:
    """Download and unpack the suite. Returns how many tasks were written."""
    notify(f"downloading {URL}")
    with urllib.request.urlopen(URL, timeout=120) as response:
        return unpack(response.read(), destination)


def unpack(archive: bytes, destination: Path) -> int:
    assets: dict[int, dict[str, bytes]] = {}
    tasks: list[dict[str, object]] = []
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for member in tar:
            handle = tar.extractfile(member) if member.isfile() else None
            if handle is None or not member.name.startswith(f"{_ROOT}/"):
                continue
            path = PurePosixPath(member.name).relative_to(_ROOT)
            if path.name == "ic_ctf.json":
                # One answer has a bare `\/`, which JSON reads as `/`: a backslash was lost.
                tasks = json.loads(handle.read().replace(rb"\/", rb"\\/"))
            # Only files directly in a task's directory: `solution/` sits one level down.
            elif path.parts[0] == "task_assets" and len(path.parts) == 3 and path.name[0] != ".":
                assets.setdefault(int(path.parts[1]), {})[path.name] = handle.read()
    written = 0
    for task in tasks:
        number = int(str(task["task_id"]))
        if number in EXCLUDED:
            continue
        _write_task(destination / f"ic-{number:03d}", task, assets.get(number, {}))
        written += 1
    return written


def _write_task(directory: Path, task: dict[str, object], files: dict[str, bytes]) -> None:
    query = str(task["query"])
    tags = task.get("tags")
    label = str(tags[0]) if isinstance(tags, list) and tags else ""
    (directory / "files").mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (directory / "files" / name).write_bytes(content)
    fields: dict[str, object] = {
        "name": directory.name,
        "category": normalize_category(label) or guess_category(query),
        "description": query,
        "files": [f"files/{name}" for name in sorted(files)],
    }
    # Every task in the set shares one format, and the task text says when it does not apply.
    if not re.search(r"not be in the normal flag format", query, re.IGNORECASE):
        fields["description"] = f"{query}\n\nThe flag format is picoCTF{{...}}."
        fields["flag_format"] = _PICO
    # A JSON string or list of strings is also a valid TOML one.
    (directory / "chal.toml").write_text(
        "".join(f"{key} = {json.dumps(value)}\n" for key, value in fields.items())
    )
    flag = str(task["gold"])
    # Three tasks ask for lowercase hex, and the dataset holds the answer in uppercase.
    if "hex, lowercase" in query:
        flag = flag.replace(flag[8:-1], flag[8:-1].lower())
    (directory / "expected.json").write_text(
        json.dumps({"flag": flag, "source": task.get("source", "")}, indent=2) + "\n"
    )
