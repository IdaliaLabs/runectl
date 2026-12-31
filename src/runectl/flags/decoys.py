"""Decoy detection: was this flag planted to be found?

Rejects a candidate whose source looks like bait (a decoy/fake/honey path, or a nearby
warning) and one copied from the challenge description.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from runectl.flags.plausibility import flag_core

# Lookarounds instead of `\b`, so that `decoy_flag.txt` matches and `fakeroot` does not.
# `frame_dummy` is a symbol in every gcc binary.
_DECOY_PATH = re.compile(
    r"(?i)(?<![a-z0-9])(?:decoy|fake|honey(?:pot)?|not_?the_?flag|(?<!frame_)dummy|bait|"
    r"red_?herring)(?![a-z0-9])"
)
_DECOY_TEXT = re.compile(
    r"(?i)(?<![a-z])(nice try|this is not the flag|not the real flag|keep looking|"
    r"wrong flag|try again|almost|so close)(?![a-z])"
)
# How much text around the hit to inspect for a taunt.
_WINDOW = 200


@dataclass(frozen=True)
class DecoyVerdict:
    is_decoy: bool
    reason: str = ""


def assess(flag: str, *, source_output: str, source_command: str, description: str) -> DecoyVerdict:
    if _DECOY_PATH.search(source_command):
        return DecoyVerdict(True, "the command that produced it names a decoy path")

    # The flag itself (or its payload) is excluded from the window, so a decoy word inside a real
    # flag does not reject it.
    for needle in (flag, flag_core(flag)):
        if not needle:
            continue
        index = source_output.find(needle)
        if index == -1:
            continue
        before = source_output[max(0, index - _WINDOW) : index]
        after = source_output[index + len(needle) : index + len(needle) + _WINDOW]
        window = f"{before}\n{after}"
        if _DECOY_PATH.search(window):
            return DecoyVerdict(True, "found next to a decoy-named file or path")
        taunt = _DECOY_TEXT.search(window)
        if taunt:
            return DecoyVerdict(True, f"found next to decoy text {taunt.group(0)!r}")
        break

    if flag and description and flag in description:
        return DecoyVerdict(
            True,
            "this string appears verbatim in the challenge description — it is the "
            "author's example or a planted lure, not something you discovered",
        )
    return DecoyVerdict(False)
