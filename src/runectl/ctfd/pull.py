"""One scoreboard challenge turned into a directory that `runectl solve` understands."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from runectl.challenges import guess_category, guess_flag_format, normalize_category
from runectl.ctfd.client import Client, CtfdError, printable

_MAX_FILES = 50
_BLOCKS = frozenset({
    "address", "article", "blockquote", "br", "div", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "li",
    "ol", "p", "pre", "section", "table", "tr", "ul",
})


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0
        self._href = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in _BLOCKS:
            self.parts.append("\n- " if tag == "li" else "\n")
        elif tag == "a":
            self._href = dict(attrs).get("href") or ""
        elif tag == "img" and (src := dict(attrs).get("src")):
            self.parts.append(f"[image: {src}]")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCKS:
            self.parts.append("\n")
        elif tag == "a" and self._href:
            if not self.parts or self.parts[-1] != self._href:
                self.parts.append(f" ({self._href})")
            self._href = ""

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def to_text(html: str) -> str:
    """Tags out, links kept, whitespace left alone (it can be part of the puzzle)."""
    parser = _Text()
    # CTFd sends Markdown source, where <https://...> is a link and not a tag.
    html = re.sub(r"<(https?://[^\s<>]+)>", r"\1", html.replace("\r\n", "\n"))
    parser.feed(html)
    parser.close()
    return re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()


def slugify(text: str, fallback: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or fallback


def slugs(listing: list[dict[str, Any]]) -> dict[int, str]:
    """Directory name per challenge id; a repeated name gets the id appended."""
    out: dict[int, str] = {}
    for item in sorted(listing, key=lambda c: int(c["id"])):
        slug = slugify(str(item.get("name") or ""), f"challenge-{item['id']}")
        out[item["id"]] = f"{slug}-{item['id']}" if slug in out.values() else slug
    return out


def _file_name(url: str, taken: set[str]) -> str:
    base = unquote(urlsplit(url).path).replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", base).lstrip(".")[-120:].lstrip(".") or "file"
    unique, n = name, 1
    while unique.lower() in taken:
        n += 1
        unique = f"{n}-{name}"
    taken.add(unique.lower())
    return unique


def _toml(value: str) -> str:
    # A JSON string is a TOML basic string, apart from DEL and lone surrogates.
    text = json.dumps(value, ensure_ascii=False).replace("\x7f", chr(92) + "u007f")
    return text.encode("utf-8", "replace").decode()


def pull_challenge(client: Client, detail: dict[str, Any], dest: Path) -> None:
    """Write `dest`/chal.toml and files/. All or nothing; `dest` must not exist."""
    if dest.exists() or dest.is_symlink():
        raise CtfdError(f"{dest} already exists")
    urls = [u for u in detail.get("files") or [] if isinstance(u, str)]
    if len(urls) > _MAX_FILES:
        raise CtfdError(f"the challenge lists {len(urls)} files, more than {_MAX_FILES}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".pull-", dir=dest.parent))
    try:
        files: list[Path] = []
        taken: set[str] = set()
        if urls:
            (work / "files").mkdir()
        for url in urls:
            files.append(work / "files" / _file_name(url, taken))
            client.download(url, files[-1])

        description = to_text(str(detail.get("description") or ""))
        if connect := to_text(str(detail.get("connection_info") or "")):
            description = f"{description}\n\nConnect to: {connect}".strip()
        label = printable(detail.get("category"))
        category = normalize_category(label) or guess_category(description, files, label)
        listed = ", ".join(_toml(f"files/{f.name}") for f in files)
        lines = [
            f"name = {_toml(printable(detail.get('name')) or dest.name)}",
            f"category = {_toml(category)}",
            f"description = {_toml(description)}",
            f"files = [{listed}]",
        ]
        if flag_format := guess_flag_format(description):
            lines.append(f"flag_format = {_toml(flag_format)}")
        (work / "chal.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
        work.chmod(0o755)
        work.rename(dest)
    finally:
        shutil.rmtree(work, ignore_errors=True)
