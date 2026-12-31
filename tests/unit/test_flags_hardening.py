"""False-flag checks: wrapper attestation, anti-echo, trailing junk, `auto` with `--flag-format`,
`search_flag` and decoy taunts.
"""

from __future__ import annotations

import shlex

import pytest

from runectl.flags.judge import FlagJudge, ToolObservation
from runectl.sandbox.base import ExecResult
from runectl.sandbox.stub import StubSandbox, ok
from runectl.tools.dispatch import ToolDispatcher


class _Executor:
    """Replays fixed output per command and records re-runs."""

    def __init__(self, script: dict[str, str] | None = None) -> None:
        self.script = script or {}
        self.calls: list[str] = []

    def exec(self, argv_or_script: str, *, timeout_s: int) -> ExecResult:
        self.calls.append(argv_or_script)
        return ExecResult(
            ok=True,
            stdout=self.script.get(argv_or_script, ""),
            stderr="",
            exit_code=0,
            duration_s=0.01,
        )


def _observation(seq: int, stdout: str, *, command: str = "", shell: str = "") -> ToolObservation:
    return ToolObservation(
        seq=seq,
        stdout=stdout,
        stderr="",
        command=command or '{"command": "solve.py"}',
        tool="run_command",
        shell_command=shell or "python3 solve.py",
    )


# -- wrapper attestation is case-sensitive and structural -----------------

_INVENTED_FLAG = "flag{deadbeef1234}"
_INVENTED_PAYLOAD = "deadbeef1234"


def test_generic_flag_word_does_not_attest_an_invented_wrapper() -> None:
    # The bare word "flag" in a description does not attest "flag{".
    history = [_observation(5, f"leaked: {_INVENTED_PAYLOAD}", shell="python3 solve.py")]
    verdict = FlagJudge(
        approval_policy="auto",
        description="Find the flag in the binary.",
    ).judge(flag=_INVENTED_FLAG, history=history, fallback_seq=99, provenance="5")
    assert verdict.decision != "finalized"


def test_wrapper_named_in_description_supports_payload_only_provenance() -> None:
    # A spelled-out wrapper attests.
    flag = "csictf{deadbeef1234}"
    payload = "deadbeef1234"
    history = [_observation(5, payload, shell="python3 solve.py")]
    verdict = FlagJudge(
        approval_policy="auto",
        description="Flags look like csictf{...}.",
        sandbox=_Executor({"python3 solve.py": payload}),
    ).judge(flag=flag, history=history, fallback_seq=99, provenance="5")
    assert verdict.decision == "finalized"


def test_wrapper_attestation_is_case_sensitive() -> None:
    # Attestation is case-sensitive.
    flag = "csictf{deadbeef1234}"
    payload = "deadbeef1234"
    history = [_observation(5, payload, shell="python3 solve.py")]
    verdict = FlagJudge(
        approval_policy="auto",
        description="Flags look like CSICTF{...}.",
        sandbox=_Executor({"python3 solve.py": payload}),
    ).judge(flag=flag, history=history, fallback_seq=99, provenance="5")
    assert verdict.decision != "finalized"


def test_flag_format_alone_can_attest_the_wrapper() -> None:
    # A wrapper stated only in an escaped --flag-format regex also attests.
    flag = "zctf{deadbeef1234}"
    payload = "deadbeef1234"
    history = [_observation(5, payload, shell="python3 solve.py")]
    verdict = FlagJudge(
        approval_policy="auto",
        flag_format=r"zctf\{[\w]{3,60}\}",
        sandbox=_Executor({"python3 solve.py": payload}),
    ).judge(flag=flag, history=history, fallback_seq=99, provenance="5")
    assert verdict.decision == "finalized"


# -- anti-echo covers earlier history, including non-ASCII ----------------

_SELF_AUTHORED_FLAG = "flag{selfauthored12}"


def test_earlier_self_authored_payload_taints_a_later_clean_looking_citation() -> None:
    # Every earlier observation is scanned, not just the cited one.
    history = [
        ToolObservation(
            seq=10,
            stdout="wrote guess",
            stderr="",
            command=f'{{"filename": "guess.txt", "content": "{_SELF_AUTHORED_FLAG}"}}',
            tool="write_file",
            shell_command=f"echo '{_SELF_AUTHORED_FLAG}' > guess.txt",
        ),
        ToolObservation(
            seq=20,
            stdout=f"contents: {_SELF_AUTHORED_FLAG}",
            stderr="",
            command='{"command": "cat guess.txt"}',
            tool="run_command",
            shell_command="cat guess.txt",
        ),
    ]
    verdict = FlagJudge().judge(
        flag=_SELF_AUTHORED_FLAG, history=history, fallback_seq=99, provenance="20"
    )
    assert verdict.decision != "finalized"


_UNICODE_FLAG = "flag{ünïcødé_payload}"


def test_anti_echo_catches_a_non_ascii_payload_written_earlier() -> None:
    # Non-ASCII payloads are covered too.
    history = [
        ToolObservation(
            seq=1,
            stdout="",
            stderr="",
            command=f'{{"command": "echo {_UNICODE_FLAG}"}}',
            tool="run_command",
            shell_command=f"echo {_UNICODE_FLAG}",
        ),
        ToolObservation(
            seq=2,
            stdout=f"result: {_UNICODE_FLAG}",
            stderr="",
            command='{"command": "cat out.txt"}',
            tool="run_command",
            shell_command="cat out.txt",
        ),
    ]
    verdict = FlagJudge().judge(flag=_UNICODE_FLAG, history=history, fallback_seq=99, provenance="2")
    assert verdict.decision != "finalized"


# -- trailing junk is not accepted ----------------------------------------


@pytest.mark.parametrize("junk", [".", "\n"], ids=["trailing-dot", "trailing-newline"])
def test_trailing_junk_on_the_candidate_is_not_accepted(junk: str) -> None:
    # The wrapper is attested by the description, isolating the trailing-junk check.
    clean_flag = "flag{real_payload_x}"
    dirty_flag = clean_flag + junk
    history = [_observation(1, f"decoded: {clean_flag} done", shell="python3 solve.py")]
    verdict = FlagJudge(
        approval_policy="auto",
        description="Flags here look like flag{...}.",
        flag_format=r"flag\{.+\}",
        sandbox=_Executor({"python3 solve.py": f"decoded: {clean_flag} done"}),
    ).judge(flag=dirty_flag, history=history, fallback_seq=99, provenance="1")
    assert verdict.decision != "finalized"


def test_trailing_newline_does_not_slip_through_without_an_explicit_format() -> None:
    # Trailing junk is rejected even without --flag-format.
    clean_flag = "flag{real_payload_x}"
    dirty_flag = clean_flag + "\n"
    history = [_observation(1, f"decoded: {clean_flag} done", shell="python3 solve.py")]
    verdict = FlagJudge(
        approval_policy="auto",
        description="Flags here look like flag{...}.",
        sandbox=_Executor({"python3 solve.py": f"decoded: {clean_flag} done"}),
    ).judge(flag=dirty_flag, history=history, fallback_seq=99, provenance="1")
    assert verdict.decision != "finalized"


# -- `auto` still respects an explicit flag_format ------------------------

_FLAG = "csictf{you_are_a_basic_person}"


def test_auto_holds_a_flag_format_mismatch_instead_of_finalizing() -> None:
    # `auto` does not bypass a failing --flag-format.
    history = [_observation(10, f"decoded: {_FLAG}", shell="python3 solve.py")]
    verdict = FlagJudge(
        approval_policy="auto",
        flag_format=r"picoCTF\{\w+\}",
        sandbox=_Executor({"python3 solve.py": f"decoded: {_FLAG}"}),
    ).judge(flag=_FLAG, history=history, fallback_seq=99, provenance="10")
    assert verdict.decision == "pending"


def test_auto_without_flag_format_still_finalizes_a_plausible_cited_flag() -> None:
    # No --flag-format is not a failed one.
    history = [_observation(10, f"decoded: {_FLAG}", shell="python3 solve.py")]
    verdict = FlagJudge(
        approval_policy="auto",
        sandbox=_Executor({"python3 solve.py": f"decoded: {_FLAG}"}),
    ).judge(flag=_FLAG, history=history, fallback_seq=99, provenance="10")
    assert verdict.decision == "finalized"


# -- `search_flag` grep shape ---------------------------------------------


def test_search_flag_returns_full_lines_and_excludes_the_live_log() -> None:
    # No -o, and .agent_live.log is excluded.
    stub = StubSandbox(default=ok(""))
    stub.start()
    result = ToolDispatcher(stub).dispatch("search_flag", {"flag_pattern": "picoCTF{"})
    tokens = shlex.split(result.shell_command)
    assert "-o" not in tokens
    assert ".agent_live.log" in result.shell_command
    assert "exclude" in result.shell_command.lower()


# -- decoy detection ------------------------------------------------------


def test_a_taunt_around_a_payload_is_still_caught_as_a_decoy() -> None:
    # A payload next to "nice try, not the flag" is a decoy.
    flag = "csictf{legit_but_teased}"
    payload = "legit_but_teased"
    history = [
        _observation(
            1,
            f"nice try, not the flag: {payload}",
            command='{"command": "cat trap.txt"}',
            shell="cat trap.txt",
        )
    ]
    verdict = FlagJudge(
        description="Flags look like csictf{...}.",
        sandbox=_Executor({"cat trap.txt": f"nice try, not the flag: {payload}"}),
    ).judge(flag=flag, history=history, fallback_seq=99, provenance="1")
    assert verdict.decision == "rejected"


def test_a_decoy_word_inside_a_genuine_payload_is_not_rejected() -> None:
    # "almost" inside the payload is not a taunt.
    flag = "flag{almost_there_but_real}"
    history = [_observation(1, f"decoded: {flag}", shell="python3 solve.py")]
    verdict = FlagJudge(
        sandbox=_Executor({"python3 solve.py": f"decoded: {flag}"}),
    ).judge(flag=flag, history=history, fallback_seq=99, provenance="1")
    assert verdict.decision == "finalized"
