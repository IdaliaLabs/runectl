"""The minimal flag path: reject a flag with no provenance in tool output, accept one that appeared."""

from __future__ import annotations

from runectl.flags.judge import ToolObservation, judge_candidate


def test_accepts_flag_seen_in_tool_output() -> None:
    history = [ToolObservation(seq=3, stdout="flag{abc}", stderr="")]
    decision = judge_candidate(flag="flag{abc}", history=history, fallback_seq=99)
    assert decision.accepted
    assert decision.provenance_seq == 3


def test_rejects_flag_never_observed() -> None:
    history = [ToolObservation(seq=3, stdout="nothing here", stderr="")]
    decision = judge_candidate(flag="flag{invented}", history=history, fallback_seq=99)
    assert not decision.accepted
    assert decision.provenance_seq == 99


def test_prefers_most_recent_matching_observation() -> None:
    history = [
        ToolObservation(seq=1, stdout="flag{old}", stderr=""),
        ToolObservation(seq=5, stdout="flag{old}", stderr=""),
    ]
    decision = judge_candidate(flag="flag{old}", history=history, fallback_seq=99)
    assert decision.accepted
    assert decision.provenance_seq == 5


def test_a_flag_cut_across_hex_dump_rows_is_evidence() -> None:
    xxd = (
        "== ls.txt\n"
        "00000000: 6373 6963 7466 7b6a 306b 6572 5f77 3473  csictf{j0ker_w4s\n"
        "00000010: 6e74 5f68 6170 7079 7d                   nt_happy}\n"
    )
    hexdump = (
        "00000000  63 73 69 63 74 66 7b 6a  30 6b 65 72 5f 77 34 73  |csictf{j0ker_w4s|\n"
        "00000010  6e 74 5f 68 61 70 70 79  7d                       |nt_happy}|\n"
    )
    for dump in (xxd, hexdump):
        history = [ToolObservation(seq=3, stdout=dump, stderr="")]
        assert judge_candidate(flag="csictf{j0ker_w4snt_happy}", history=history, fallback_seq=9).accepted
        assert not judge_candidate(flag="csictf{j0ker_w4s}", history=history, fallback_seq=9).accepted


def test_the_unseen_rejection_does_not_call_the_value_wrong() -> None:
    decision = judge_candidate(flag="flag{cut_in_two}", history=[], fallback_seq=9)
    assert "does not mean it is wrong" in decision.reason


def test_a_guess_typed_as_a_hex_dump_row_is_not_evidence() -> None:
    row = "00000000: 666c 6167 7b67 7565 7373 7d  x"
    typed = [ToolObservation(seq=3, stdout=row, stderr="", command=f"echo '{row}'")]
    assert not judge_candidate(flag="flag{guess}", history=typed, fallback_seq=9).accepted


def test_hex_that_came_from_the_challenge_may_be_typed_back() -> None:
    history = [
        ToolObservation(seq=3, stdout="secret = 67756573736564", stderr="", command="cat note.txt"),
        ToolObservation(
            seq=5, stdout="flag{guessed}", stderr="", command="python3 wrap.py 67756573736564"
        ),
    ]
    assert judge_candidate(flag="flag{guessed}", history=history, fallback_seq=9).accepted


def test_text_that_only_resembles_a_hex_dump_is_ignored() -> None:
    history = [ToolObservation(seq=3, stdout="00000000: abc abc  x\nflag{seen_here}", stderr="")]
    assert judge_candidate(flag="flag{seen_here}", history=history, fallback_seq=9).accepted
