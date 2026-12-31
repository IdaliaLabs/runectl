"""What `runectl solve` makes of whatever it is pointed at."""

from __future__ import annotations

from pathlib import Path

import pytest

from runectl.challenges import guess_category, guess_flag_format, normalize_category, resolve_challenge
from runectl.errors import UsageError


def test_a_plain_directory_becomes_a_challenge(tmp_path: Path) -> None:
    folder = tmp_path / "Crypto" / "tiny-exponent"
    folder.mkdir(parents=True)
    (folder / "README.md").write_text("Recover the message. Flag format: demoCTF{...}")
    (folder / "out.txt").write_text("n = 1")
    (folder / ".DS_Store").write_text("x")
    challenge = resolve_challenge(str(folder))
    assert (challenge.name, challenge.category) == ("tiny-exponent", "crypto")
    assert challenge.description.startswith("Recover the message.")
    assert [f.name for f in challenge.files] == ["README.md", "out.txt"]
    assert challenge.flag_format == r"demoCTF\{.+\}"


def test_a_directory_with_a_toml_uses_it_and_flags_override(tmp_path: Path) -> None:
    (tmp_path / "chal.toml").write_text('name = "a"\ncategory = "misc"\ndescription = "d"\n')
    challenge = resolve_challenge(str(tmp_path), category="reversing", description="more")
    assert (challenge.name, challenge.category, challenge.description) == ("a", "rev", "d\n\nmore")


def test_pasted_text_and_a_url_are_descriptions(tmp_path: Path) -> None:
    pasted = resolve_challenge("Decrypt this RSA ciphertext:\nn = 77")
    assert (pasted.category, pasted.name) == ("crypto", "decrypt-this-rsa-ciphertext")
    site = resolve_challenge("https://example.test:8080/login")
    assert (site.category, site.name) == ("web", "challenge")


def test_a_mistyped_path_is_not_taken_for_a_description() -> None:
    with pytest.raises(UsageError, match="no such file"):
        resolve_challenge("./chals/typo")
    with pytest.raises(UsageError, match="nothing to solve"):
        resolve_challenge(None)


def test_files_outside_a_directory_are_not_followed(tmp_path: Path) -> None:
    (tmp_path / "secret").write_text("x")
    folder = tmp_path / "chal"
    folder.mkdir()
    (folder / "a.txt").write_text("a")
    (folder / "link").symlink_to(tmp_path / "secret")
    assert [f.name for f in resolve_challenge(str(folder)).files] == ["a.txt"]


@pytest.mark.parametrize(
    ("name", "content", "text", "expected"),
    [
        ("a.pcap", b"", "What did they download?", "network"),
        ("a.out", b"\x7fELF", "What does it want?", "rev"),
        ("a.out", b"\x7fELF", "Connect with nc example.test 1337", "pwn"),
        ("cat.png", b"", "Nice cat.", "forensics"),
        ("notes.txt", b"", "Look closely.", "misc"),
    ],
)
def test_category_from_files(
    tmp_path: Path, name: str, content: bytes, text: str, expected: str
) -> None:
    path = tmp_path / name
    path.write_bytes(content)
    assert guess_category(text, [path]) == expected


def test_scoreboard_labels_map_to_categories() -> None:
    assert normalize_category("Reverse Engineering") == "rev"
    assert normalize_category("Welcome") is None


def test_flag_format_needs_wording_that_says_so() -> None:
    assert guess_flag_format("The flag looks like abc{...}") == r"abc\{.+\}"
    assert guess_flag_format("struct point {int x;}") is None
    assert guess_flag_format("Use json{a}") is None


def test_a_long_line_of_text_is_a_description() -> None:
    text = "Decode this. " + "word " * 100
    assert resolve_challenge(text).description == text.strip()


def test_files_keep_their_place_below_the_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("app/a.py", "lib/a.py"):
        (tmp_path / "c" / name).parent.mkdir(parents=True)
        (tmp_path / "c" / name).write_text(name)
    (tmp_path / "extra.txt").write_text("x")
    monkeypatch.chdir(tmp_path)
    challenge = resolve_challenge("c", files=["extra.txt"])
    assert set(challenge.inputs()) == {"app/a.py", "lib/a.py", "extra.txt"}
    assert all(path.is_absolute() for path in challenge.files)

    clash = resolve_challenge("text", files=["c/app/a.py", "c/lib/a.py"])
    with pytest.raises(UsageError, match="would both be a.py"):
        clash.inputs()
