"""The CTFd client and the challenge-directory writer, against hostile input."""

from __future__ import annotations

import urllib.request
from pathlib import Path
from typing import Any

import pytest

from runectl.challenges import challenge_from_file
from runectl.ctfd.client import Client, CtfdError
from runectl.ctfd.event import easiest_first, selected
from runectl.ctfd.pull import pull_challenge, slugs, to_text
from runectl.errors import UsageError

TOKEN = "ctfd_placeholder_token"


@pytest.mark.parametrize(
    "url",
    ["https://ctf.example.test", "http://127.0.0.1:8000", "http://10.0.0.5/ctf", "http://localhost"],
)
def test_urls_that_may_carry_the_token(url: str) -> None:
    Client(url, TOKEN)


@pytest.mark.parametrize(
    "url", ["http://ctf.example.test", "http://8.8.8.8", "ftp://ctf.example.test", "ctf"]
)
def test_urls_that_may_not(url: str) -> None:
    with pytest.raises(UsageError):
        Client(url, TOKEN)


def test_insecure_allows_public_http() -> None:
    Client("http://ctf.example.test", TOKEN, insecure=True)


def test_token_with_a_newline_is_refused_without_echoing_it() -> None:
    with pytest.raises(UsageError) as caught:
        Client("https://ctf.example.test", "abc\ndef")
    assert "abc" not in str(caught.value)


def test_token_only_goes_to_the_scoreboard_origin() -> None:
    client = Client("https://ctf.example.test", TOKEN)
    for url, expected in (
        ("https://ctf.example.test/files/a", True),
        ("https://ctf.example.test:443/files/a", True),
        ("http://ctf.example.test/files/a", False),
        ("https://cdn.example.test/a", False),
    ):
        request = urllib.request.Request(url)
        client._authorize(request)
        assert request.has_header("Authorization") is expected, url


def test_html_becomes_text_with_links_and_spacing_kept() -> None:
    html = '<p>a &lt; b   <a href="https://x.example.test">here</a></p><script>no()</script><li>one</li>'
    assert to_text(html) == "a < b   here (https://x.example.test)\n\n- one"


def test_markdown_autolinks_survive() -> None:
    assert to_text("see <https://x.example.test/a>") == "see https://x.example.test/a"


def test_repeated_names_get_distinct_directories() -> None:
    listing = [{"id": 2, "name": "Same"}, {"id": 1, "name": "same"}, {"id": 3, "name": "../.."}]
    assert slugs(listing) == {1: "same", 2: "same-2", 3: "challenge-3"}


def test_order_and_selection() -> None:
    items: list[dict[str, Any]] = [
        {"id": 1, "solves": 2, "value": 100, "name": "a", "category": "Web Exploitation"},
        {"id": 2, "solves": 9, "value": 500, "name": "b", "category": "Crypto"},
        {"id": 3, "solves": 2, "value": 50, "name": "c", "category": "misc"},
    ]
    assert [c["id"] for c in sorted(items, key=easiest_first)] == [2, 3, 1]
    assert selected(items[0], ("web",), ())
    assert selected(items[0], ("1",), ())
    assert not selected(items[1], (), ("CRYPTO",))


class _Files(Client):
    def __init__(self) -> None:
        super().__init__("https://ctf.example.test", TOKEN)

    def download(self, url: str, dest: Path) -> None:
        dest.write_text("placeholder")


def test_pull_keeps_file_names_inside_the_directory(tmp_path: Path) -> None:
    client = _Files()
    dest = tmp_path / "out" / "x"
    description = 'quotes " \\ and\ttabs \x7f, format flag{...}, emoji \U0001f600'
    files = ["/files/a/..%2F..%2Fetc%2Fpasswd", "/files/b/.hidden", "/files/c/passwd", "/files/d/.."]
    pull_challenge(
        client,
        {
            "name": 'N "1"\x1b', "category": "Cryptography", "description": description,
            "connection_info": "nc host.example.test 1337", "files": files,
        },
        dest,
    )
    challenge = challenge_from_file(dest / "chal.toml")
    assert [f.name for f in challenge.files] == ["passwd", "hidden", "2-passwd", "file"]
    assert all(f.parent == (dest / "files").resolve() for f in challenge.files)
    assert challenge.name == 'N "1"'
    assert challenge.category == "crypto"
    assert challenge.description.endswith("Connect to: nc host.example.test 1337")
    assert challenge.flag_format == r"flag\{.+\}"
    with pytest.raises(CtfdError, match="already exists"):
        pull_challenge(client, {"name": "again"}, dest)


def test_a_failed_download_leaves_nothing_behind(tmp_path: Path) -> None:
    class Broken(_Files):
        def download(self, url: str, dest: Path) -> None:
            raise CtfdError("boom")

    with pytest.raises(CtfdError):
        pull_challenge(Broken(), {"name": "x", "files": ["/files/a"]}, tmp_path / "x")
    assert list(tmp_path.iterdir()) == []
