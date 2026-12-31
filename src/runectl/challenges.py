"""Turn what the user points at (a directory, a file, a URL, pasted text) into a Challenge."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from runectl.errors import UsageError
from runectl.loop.state import Challenge
from runectl.sandbox.base import ServiceSpec

_DESCRIPTION_FILES = ("description.md", "description.txt", "readme.md", "readme.txt", "challenge.txt")
_MAX_FILES = 200

_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_FLAG_EXAMPLE = re.compile(r"\b([A-Za-z][A-Za-z0-9_]{1,30})\{[^{}\n]{0,80}\}")
_FLAG_CUE = re.compile(r"flag|format|wrap|submit", re.IGNORECASE)

_CATEGORY_ALIASES = {
    "cryptography": "crypto", "reversing": "rev", "reverse": "rev", "reverse engineering": "rev",
    "binary": "pwn", "binary exploitation": "pwn", "exploitation": "pwn",
    "web exploitation": "web", "forensic": "forensics", "stego": "forensics",
    "steganography": "forensics", "networking": "network", "general skills": "misc",
    "miscellaneous": "misc",
}
_CATEGORIES = frozenset({"crypto", "forensics", "misc", "network", "osint", "pwn", "rev", "web"})
_MEDIA = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".svg", ".wav", ".mp3", ".flac",
    ".ogg", ".mp4", ".avi", ".img", ".dd", ".raw", ".mem", ".vmem", ".e01", ".zip", ".7z", ".rar",
    ".tar", ".gz", ".pdf", ".docx", ".xlsx", ".evtx",
})
_CATEGORY_WORDS = (
    ("crypto", r"\b(rsa|aes|ciphers?|ciphertext|encrypt\w*|decrypt\w*|xor|modulus|ecdsa|lattice|nonce)\b"),
    ("pwn", r"\b(overflow|rop|libc|shellcode|heap|format string|canary)\b"),
    ("rev", r"\b(reverse|binary|disassembl\w*|decompil\w*|crackme|obfuscat\w*)\b"),
    ("web", r"\b(website|web ?page|cookies?|login page|sql|javascript|browser)\b"),
    ("forensics", r"\b(memory dump|disk image|metadata|exif|hidden in|steg\w*|recover)\b"),
    ("network", r"\b(pcap|wireshark|packets?|captured traffic)\b"),
    ("osint", r"\b(osint|geolocat\w*|where was this|which city|username)\b"),
)


def normalize_category(name: str) -> str | None:
    """A scoreboard's own category label as one of runectl's, or None."""
    label = name.strip().lower()
    label = _CATEGORY_ALIASES.get(label, label)
    return label if label in _CATEGORIES else None


def guess_category(description: str, files: Sequence[Path] = (), hint: str = "") -> str:
    """Best guess from the files first, then the wording. Falls back to `misc`."""
    for part in reversed(re.split(r"[/\\]", hint)):
        if found := normalize_category(part):
            return found
    text = description.lower()
    suffixes = {f.suffix.lower() for f in files}
    if suffixes & {".pcap", ".pcapng", ".cap"}:
        return "network"
    if any(_is_executable(f) for f in files):
        remote = _NETCAT.search(description) or re.search(_CATEGORY_WORDS[1][1], text)
        return "pwn" if remote else "rev"
    scores = {name: len(re.findall(pattern, text)) for name, pattern in _CATEGORY_WORDS}
    best = max(scores, key=lambda name: scores[name])
    if scores[best]:
        return best
    if suffixes & _MEDIA:
        return "forensics"
    return "web" if _URL.search(description) else "misc"


def _is_executable(path: Path) -> bool:
    if path.suffix.lower() in {".exe", ".dll", ".so", ".elf", ".class", ".jar", ".apk", ".pyc"}:
        return True
    try:
        with path.open("rb") as fh:
            return fh.read(4) == b"\x7fELF"
    except OSError:
        return False


def guess_flag_format(description: str) -> str | None:
    """A regex from an example such as `picoCTF{...}`, if the text presents one as the format."""
    for line in description.splitlines():
        match = _FLAG_EXAMPLE.search(line)
        if match and _FLAG_CUE.search(line):
            return rf"{re.escape(match.group(1))}\{{.+\}}"
    return None


def resolve_challenge(
    target: str | None,
    *,
    description: str = "",
    files: Sequence[str] = (),
    name: str | None = None,
    category: str | None = None,
    flag_format: str | None = None,
) -> Challenge:
    """Build a challenge from whatever was given, inferring what was not."""
    base: Challenge | None = None
    found: list[Path] = []
    path = Path(target).expanduser() if target and "\n" not in target and len(target) < 1000 else None
    if path is not None and path.is_dir():
        if (path / "chal.toml").is_file():
            base = challenge_from_file(path / "chal.toml")
        else:
            found = _files_in(path)
            described = next(
                (f for wanted in _DESCRIPTION_FILES for f in found if f.name.lower() == wanted), None
            )
            if described is not None:
                description = "\n\n".join(
                    filter(None, (described.read_text(errors="replace").strip(), description))
                )
            name = name or path.resolve().name
    elif path is not None and path.is_file():
        if path.suffix == ".toml":
            base = challenge_from_file(path)
        else:
            found = [path]
            name = name or path.stem
    elif target:
        if path is not None and " " not in target and not _URL.match(target) and "/" in target:
            raise UsageError(f"no such file or directory: {target}")
        description = "\n\n".join(filter(None, (target.strip(), description)))

    for entry in files:
        extra = Path(entry).expanduser()
        if not extra.is_file():
            raise UsageError(f"no such --file: {entry}")
        found.append(extra)

    if base is not None:
        joined = "\n\n".join(filter(None, (base.description, description)))
        return base.model_copy(
            update={
                "name": name or base.name,
                "category": _checked_category(category) or base.category,
                "description": joined,
                "files": (*base.files, *found),
                "flag_format": flag_format or base.flag_format or guess_flag_format(joined),
            }
        )
    if not description and not found:
        raise UsageError("nothing to solve: give a directory, a file, a URL or a description")
    return Challenge(
        name=name or _name_from(description),
        category=_checked_category(category)
        or guess_category(description, found, hint=str(path.resolve()) if path and found else ""),
        description=description,
        files=tuple(found),
        flag_format=flag_format or guess_flag_format(description),
    )


def _checked_category(category: str | None) -> str | None:
    if category is None:
        return None
    known = normalize_category(category)
    if known is None:
        raise UsageError(f"--category {category!r} is not one of {', '.join(sorted(_CATEGORIES))}")
    return known


def _files_in(directory: Path) -> list[Path]:
    root = directory.resolve()
    files = [
        f
        for f in sorted(directory.rglob("*"))
        if f.is_file()
        and f.resolve().is_relative_to(root)
        and not any(part.startswith(".") for part in f.relative_to(directory).parts)
    ]
    if len(files) > _MAX_FILES:
        raise UsageError(f"{directory} holds {len(files)} files; pass the ones that matter with --file")
    return files


def _name_from(description: str) -> str:
    words = re.findall(r"[a-z0-9]+", _URL.sub("", description).lower())
    return "-".join(words[:4]) or "challenge"


def challenge_from_file(path: Path) -> Challenge:
    """Load a challenge TOML, resolving its `files` relative to the TOML itself.

    Not relative to the working directory: a challenge directory is a unit that
    gets moved and vendored as a whole, and `runectl run --challenge
    bench/practice/easy-03/chal.toml` from the repo root has to find
    `easy-03/files/enc.txt` — not `./files/enc.txt`. Absolute paths are left
    alone so a one-off challenge can still point anywhere.
    """
    # D4: a mistyped path is a usage error with an actionable message, not a
    # traceback. Pointing --challenge at the challenge *directory* is the
    # obvious slip (the directory is the unit you think in), and it used to
    # raise a raw IsADirectoryError through the whole Typer stack.
    if path.is_dir():
        candidate = path / "chal.toml"
        hint = f" — did you mean {candidate}?" if candidate.is_file() else ""
        raise UsageError(f"--challenge wants the TOML file, not the directory {path}{hint}")
    if not path.is_file():
        raise UsageError(f"no such challenge file: {path}")
    try:
        raw = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise UsageError(f"{path} is not valid TOML: {exc}") from exc
    if not raw.get("name") or not raw.get("category"):
        raise UsageError(f"{path} must set both `name` and `category`")
    base = path.parent.resolve()
    files: list[Path] = []
    for f in raw.get("files", []):
        resolved = _inside(base, f)
        if not resolved.is_file():
            raise UsageError(f"challenge file not found: {resolved}")
        files.append(resolved)
    return Challenge(
        name=raw["name"],
        category=raw["category"],
        description=raw.get("description", ""),
        files=tuple(files),
        flag_format=raw.get("flag_format"),
        service=_service_from(raw["service"], base, path) if "service" in raw else None,
    )


def _inside(base: Path, entry: str) -> Path:
    """Resolve a path from a challenge TOML, refusing one that leaves the directory.

    A challenge directory is a self-contained unit; an entry that is absolute or
    climbs out of it (`../../etc/passwd`) is either a mistake or an attempt to pull
    host data into a bridge-networked container.
    """
    if Path(entry).is_absolute():
        raise UsageError(
            f"challenge file {entry!r} is an absolute path — list files relative to the "
            "challenge directory, or use --file for a one-off outside it"
        )
    resolved = (base / entry).resolve()
    if not resolved.is_relative_to(base):
        raise UsageError(
            f"challenge file {entry!r} escapes the challenge directory {base} — "
            "list files inside the challenge directory, or use --file for one-offs"
        )
    return resolved


def _service_from(raw: object, base: Path, path: Path) -> ServiceSpec:
    """The `[service]` table: `command`, `port`, and `dir` (default `service`)."""
    if not isinstance(raw, dict):
        raise UsageError(f"{path}: `service` must be a table with `command` and `port`")
    fields = dict(raw)
    directory = _inside(base, str(fields.pop("dir", "service")))
    if not directory.is_dir():
        raise UsageError(f"challenge service directory not found: {directory}")
    try:
        return ServiceSpec(directory=directory, **fields)
    except ValidationError as exc:
        problems = "; ".join(f"{e['loc'][0]}: {e['msg']}" for e in exc.errors())
        raise UsageError(f"{path}: invalid [service] table: {problems}") from exc


# `nc host 1337` is unambiguous. A URL or `host:port` is not: it can be a reference
# link, a file and line, or an address from the story, so it also needs a word that
# says something is there to connect to.
_NETCAT = re.compile(r"\bnc(?:at)?\s+(?:-\S+\s+)*[\w.-]+\s+\d{2,5}\b", re.IGNORECASE)
_ADDRESS = re.compile(
    r"https?://\S+"
    r"|\b(?:\d{1,3}(?:\.\d{1,3}){3}|(?:[\w-]+\.)+(?!(?:py|c|cpp|h|js|rb|go|rs|java|php|sh|sage"
    r"|txt|md|log|json)\b)[a-z]{2,}):\d{2,5}\b",
    re.IGNORECASE,
)
_CONNECT_CUE = re.compile(
    r"\b(?:connect|visit|browse to|(?:is|are) (?:running|listening|hosted|live|up|available|at)"
    r"|running at|remote (?:service|server|host|instance)|instance|oracle)\b",
    re.IGNORECASE,
)


def needs_network(challenge: Challenge, default: str) -> bool:
    """Does the description name a remote target the category's default cannot reach?

    `crypto` and `misc` run offline by default, so a remote oracle used to fail every
    connection with nothing saying why. This picks the network mode and nothing else:
    triage still never sees the description (D10).
    """
    text = challenge.description
    named = _NETCAT.search(text) or (_ADDRESS.search(text) and _CONNECT_CUE.search(text))
    return default == "none" and bool(named)
