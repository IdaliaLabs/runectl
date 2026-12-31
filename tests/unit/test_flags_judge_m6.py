"""Each judge check and the approval policy on top.

A check that cannot be satisfied leaves a candidate pending; only a violated one rejects.
"""

from __future__ import annotations

import pytest

from runectl.flags.judge import FlagJudge, ToolObservation
from runectl.sandbox.base import ExecResult

FLAG = "csictf{you_are_a_basic_person}"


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
            timed_out=False,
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


def _corroborated() -> list[ToolObservation]:
    """Two different commands and outputs showing the same flag."""
    return [
        _observation(10, f"decoded: {FLAG}", command='{"command": "solve.py"}', shell="python3 solve.py"),
        _observation(
            20,
            f"/ctf/out.txt:1:{FLAG}",
            command='{"flag_pattern": "csictf"}',
            shell="grep -rn csictf /ctf/",
        ),
    ]


def _judge(**kwargs: object) -> FlagJudge:
    defaults: dict[str, object] = {
        "approval_policy": "gated",
        "sandbox": _Executor({"python3 solve.py": f"decoded: {FLAG}"}),
    }
    defaults.update(kwargs)
    return FlagJudge(**defaults)  # type: ignore[arg-type]


def test_gated_finalizes_a_rederivable_reviewed_candidate() -> None:
    verdict = _judge(flag_format=r"csictf\{\w+\}").judge(
        flag=FLAG, history=_corroborated(), fallback_seq=99, provenance="10"
    )
    assert verdict.decision == "finalized"
    assert verdict.provenance_seq == 10
    assert verdict.corroboration == 2


def test_one_sighting_is_enough_when_the_review_is_clean() -> None:
    """A single sighting is enough; corroboration does not gate."""
    history = [_observation(10, f"decoded: {FLAG}")]
    verdict = _judge().judge(flag=FLAG, history=history, fallback_seq=99, provenance="10")
    assert verdict.decision == "finalized"
    assert verdict.corroboration == 1


def test_a_flag_that_cannot_be_re_derived_is_still_held() -> None:
    executor = _Executor({})  # the cited command produces nothing the second time
    verdict = _judge(sandbox=executor).judge(
        flag=FLAG, history=_corroborated(), fallback_seq=99, provenance="10"
    )
    assert verdict.decision == "pending"
    assert "rederivation" in verdict.reason


def test_provenance_is_mandatory() -> None:
    verdict = _judge().judge(flag=FLAG, history=_corroborated(), fallback_seq=99, provenance="")
    assert verdict.decision == "rejected"
    assert "provenance" in verdict.reason


def test_a_wrong_citation_is_judged_on_the_output_that_does_show_the_flag() -> None:
    history = _corroborated()
    verdict = _judge().judge(flag=FLAG, history=history, fallback_seq=99, provenance="seq 7")
    assert verdict.decision == "finalized"
    assert FLAG in next(obs for obs in history if obs.seq == verdict.provenance_seq).text


def test_citing_the_agents_own_echo_is_rejected() -> None:
    history = [
        _observation(
            10,
            FLAG,
            command=f'{{"command": "echo {FLAG}"}}',
            shell=f"echo {FLAG}",
        )
    ]
    verdict = _judge().judge(flag=FLAG, history=history, fallback_seq=99, provenance="10")
    assert verdict.decision == "rejected"
    assert "echoing its own guess" in verdict.reason


def test_a_placeholder_is_rejected_before_anything_expensive() -> None:
    sandbox = _Executor()
    judge = _judge(sandbox=sandbox)
    verdict = judge.judge(
        flag="csictf{flag}",
        history=[_observation(10, "csictf{flag}")],
        fallback_seq=99,
        provenance="10",
    )
    assert verdict.decision == "rejected"
    assert sandbox.calls == []  # no sandbox work spent on an obvious placeholder


def test_a_decoy_named_source_is_rejected() -> None:
    history = [
        _observation(
            10,
            f"{FLAG}",
            command='{"command": "cat /ctf/decoy_flag.txt"}',
            shell="cat /ctf/decoy_flag.txt",
        )
    ]
    verdict = _judge().judge(flag=FLAG, history=history, fallback_seq=99, provenance="10")
    assert verdict.decision == "rejected"
    assert "planted" in verdict.reason


def test_a_token_from_the_description_is_rejected() -> None:
    """Echoing the description's own example is not a discovery."""
    verdict = _judge(description=f"The flag looks like {FLAG}").judge(
        flag=FLAG, history=_corroborated(), fallback_seq=99, provenance="10"
    )
    assert verdict.decision == "rejected"
    assert "challenge description" in verdict.reason


def test_a_candidate_that_does_not_re_derive_is_held() -> None:
    judge = _judge(sandbox=_Executor({"python3 solve.py": "nondeterministic output"}))
    verdict = judge.judge(flag=FLAG, history=_corroborated(), fallback_seq=99, provenance="10")
    assert verdict.decision == "pending"
    assert "rederivation" in verdict.reason


def test_re_derivation_re_runs_the_command_that_actually_ran() -> None:
    sandbox = _Executor({"python3 solve.py": f"decoded: {FLAG}"})
    _judge(sandbox=sandbox).judge(
        flag=FLAG, history=_corroborated(), fallback_seq=99, provenance="10"
    )
    assert sandbox.calls == ["python3 solve.py"]


def test_a_flag_format_mismatch_is_held_not_finalized() -> None:
    verdict = _judge(flag_format=r"picoCTF\{\w+\}").judge(
        flag=FLAG, history=_corroborated(), fallback_seq=99, provenance="10"
    )
    assert verdict.decision == "pending"
    assert "flag_format" in verdict.reason


def test_no_flag_format_supplied_does_not_block_finalizing() -> None:
    """Otherwise `gated` would silently become `strict`."""
    verdict = _judge().judge(flag=FLAG, history=_corroborated(), fallback_seq=99, provenance="10")
    assert verdict.decision == "finalized"


@pytest.mark.parametrize("policy,expected", [("strict", "pending"), ("auto", "finalized")])
def test_the_approval_policy_decides_only_what_a_cleared_candidate_becomes(
    policy: str, expected: str
) -> None:
    history = [_observation(10, f"decoded: {FLAG}")]  # uncorroborated on purpose
    verdict = _judge(approval_policy=policy).judge(
        flag=FLAG, history=history, fallback_seq=99, provenance="10"
    )
    assert verdict.decision == expected


@pytest.mark.parametrize("policy", ["strict", "auto", "gated"])
def test_provenance_and_decoy_checks_are_unconditional(policy: str) -> None:
    invented = _judge(approval_policy=policy).judge(
        flag=FLAG, history=[_observation(10, "nothing here")], fallback_seq=99, provenance="10"
    )
    assert invented.decision == "rejected"

    planted = _judge(approval_policy=policy, description=f"e.g. {FLAG}").judge(
        flag=FLAG, history=_corroborated(), fallback_seq=99, provenance="10"
    )
    assert planted.decision == "rejected"


def test_a_verdict_records_every_check_it_ran() -> None:
    verdict = _judge().judge(flag=FLAG, history=_corroborated(), fallback_seq=99, provenance="10")
    names = [check.name for check in verdict.checks]
    assert names == [
        "plausibility", "provenance", "decoy", "corroboration", "flag_format",
        "not_assembled", "rederivation",
    ]


# -- payload provenance -------------------------------------------------------
#
# A computed value in a published wrapper only appears whole if the agent types the wrapper.

_COMPUTED = "csictf{785539772602034710213927792950}"
_PAYLOAD = "785539772602034710213927792950"
_STATED = "The flag would be of the format csictf{answer_you_get_from_above}."


def _payload_judge(**kwargs: object) -> FlagJudge:
    executor = _Executor({"python3 solve.py": _PAYLOAD})
    defaults: dict[str, object] = {
        "description": _STATED,
        "flag_format": r"csictf\{[\w]{3,60}\}",
        "sandbox": executor,
    }
    defaults.update(kwargs)
    return FlagJudge(**defaults)  # type: ignore[arg-type]


def test_payload_alone_is_provenance_when_the_challenge_states_the_wrapper() -> None:
    history = [_observation(7, _PAYLOAD, command='{"command": "python3 solve.py"}')]
    verdict = _payload_judge().judge(
        flag=_COMPUTED, history=history, fallback_seq=7, provenance="seq 7"
    )
    assert verdict.decision == "finalized"
    assert verdict.provenance_seq == 7


def test_payload_provenance_still_rejects_the_agent_echoing_its_own_answer() -> None:
    history = [
        _observation(7, _PAYLOAD, command=f'{{"command": "echo {_PAYLOAD}"}}'),
    ]
    verdict = _payload_judge().judge(
        flag=_COMPUTED, history=history, fallback_seq=7, provenance="seq 7"
    )
    assert verdict.decision == "rejected"
    assert "echoing" in verdict.reason


def test_a_wrapper_the_challenge_never_mentions_is_not_attested() -> None:
    """An invented prefix requires the whole flag verbatim."""
    history = [_observation(7, _PAYLOAD, command='{"command": "python3 solve.py"}')]
    verdict = _payload_judge(description="no format given here", flag_format=None).judge(
        flag=_COMPUTED, history=history, fallback_seq=7, provenance="seq 7"
    )
    assert verdict.decision == "rejected"
    assert "does not appear in any tool output" in verdict.reason


def test_a_short_payload_is_coincidence_not_provenance() -> None:
    """`_MIN_PAYLOAD_LEN` guards an acceptance."""
    history = [_observation(7, "exit status 1337", command='{"command": "python3 solve.py"}')]
    verdict = _payload_judge().judge(
        flag="csictf{1337}", history=history, fallback_seq=7, provenance="seq 7"
    )
    assert verdict.decision == "rejected"


def test_payload_provenance_reports_which_kind_of_sighting_it_was() -> None:
    history = [_observation(7, _PAYLOAD, command='{"command": "python3 solve.py"}')]
    verdict = _payload_judge().judge(
        flag=_COMPUTED, history=history, fallback_seq=7, provenance="seq 7"
    )
    provenance = next(check for check in verdict.checks if check.name == "provenance")
    assert "payload observed" in provenance.detail


@pytest.mark.parametrize(
    "command",
    [
        "python3 -c \"print('_'.join(['reads','like','words']))\"",
        "printf 'reads''_like_''words'",
        "python3 - <<'EOF'\nprint('reads_' +\n 'like_words')\nEOF",
    ],
)
def test_a_value_the_agent_joined_from_typed_pieces_is_held(command: str) -> None:
    history = [_observation(7, "reads_like_words", command=command, shell=command)]
    judge = FlagJudge(
        description="Flag format: flag{...}", sandbox=_Executor({command: "reads_like_words"})
    )
    verdict = judge.judge(
        flag="flag{reads_like_words}", history=history, fallback_seq=7, provenance="7"
    )
    assert verdict.decision == "pending"
    assert "typed this value in pieces" in verdict.reason


@pytest.mark.parametrize(
    ("output", "command", "decision"),
    [
        ("61", "python3 -c 'print(int(\"3D\", 16))'", "finalized"),
        ("total 61 files", "ls -l", "rejected"),
        ("61", "python3 -c 'print(61)'", "rejected"),
    ],
)
def test_a_short_computed_answer_needs_its_own_line_and_its_own_derivation(
    output: str, command: str, decision: str
) -> None:
    history = [_observation(7, output, command=command, shell=command)]
    verdict = _judge(
        description="The flag format is csictf{...}.", sandbox=_Executor({command: output})
    ).judge(flag="csictf{61}", history=history, fallback_seq=7, provenance="7")
    assert verdict.decision == decision


def test_a_compiler_symbol_near_the_flag_is_not_a_decoy() -> None:
    history = [_observation(7, f"frame_dummy\n{FLAG}\nmain", shell="strings run")]
    verdict = _judge(sandbox=_Executor({"strings run": FLAG})).judge(
        flag=FLAG, history=history, fallback_seq=7, provenance="7"
    )
    assert verdict.decision == "finalized"


def test_a_suspect_flag_submitted_twice_is_held_for_the_operator() -> None:
    history = [_observation(7, f"this is not the flag, keep looking\n{FLAG}", shell="pdftotext x")]
    judge = _judge(sandbox=_Executor({"pdftotext x": FLAG}))
    first = judge.judge(flag=FLAG, history=history, fallback_seq=7, provenance="7")
    second = judge.judge(flag=FLAG, history=history, fallback_seq=7, provenance="7")
    assert (first.decision, second.decision) == ("rejected", "pending")


@pytest.mark.parametrize(("output", "seen"), [
    ("message: 1337", True), ("m = '1337'\nok", True), ("exit status 1337", False), ("port: 13370", False),
])
def test_a_short_value_counts_when_it_stands_alone(output: str, seen: bool) -> None:
    history = [_observation(7, output, command='{"command": "python3 solve.py"}')]
    judge = _payload_judge(description="Format: csictf{...}", flag_format=None)
    verdict = judge.judge(flag="csictf{1337}", history=history, fallback_seq=7, provenance="seq 7")
    assert (verdict.decision != "rejected") is seen
