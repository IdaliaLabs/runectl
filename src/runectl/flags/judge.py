"""Decides whether a submitted flag is finalized, held as `pending`, or rejected.

Checks: provenance with anti-echo, decoy markers, `--flag-format`, and re-derivation in the
sandbox. Corroboration is counted and reported but does not gate.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal, Protocol

from runectl.flags import decoys, plausibility
from runectl.progress.fingerprint import fingerprint

Decision = Literal["finalized", "pending", "rejected"]

# The closed set of `--approval` policies, shared by the CLI and the TUI.
ApprovalPolicy = Literal["gated", "strict", "auto"]
APPROVAL_POLICIES: tuple[ApprovalPolicy, ...] = ("gated", "strict", "auto")

# Minimum time for re-running a command; extended when the original run was slower.
REDERIVE_TIMEOUT_S = 60

# `name{payload}`: the payload is what sits inside the outermost braces. Unwrapped flags are used whole.
_FLAG_CORE = re.compile(r"^(?P<prefix>[^{]*)\{(?P<core>.+)\}\Z", re.DOTALL)

# Shorter payloads would match almost any command text.
_MIN_CORE_LEN = 4

# A shorter payload counts as seen only when it stands alone in the output.
_MIN_PAYLOAD_LEN = 8

_SEQ_IN_TEXT = re.compile(r"\d+")

# A row of `xxd` or `hexdump -C`.
_DUMP_ROW = re.compile(
    r"^[0-9a-f]{7,8}(?::[ ](?P<xxd>(?:(?:[0-9a-f]{2}){1,2}[ ])+)[ ]"
    r"|[ ]{2}(?P<hexdump>(?:[0-9a-f]{2}[ ]{1,2})+)[ ]*\|)",
    re.MULTILINE,
)

_HEX_BYTES = re.compile(r"(?:[0-9a-fA-F]{2}){4,}")

_HEX_SEPARATORS = re.compile(r"\\+x|0x|[\s:,'\"]+")

# Checks whose failure holds a candidate under `gated`; other results are only recorded.
_GATING_CHECKS = frozenset({"flag_format", "rederivation", "not_assembled"})

# JSON escapes and everything that is not a letter or digit.
_JOINERS = re.compile(r"\\[nrt]|[\W_]+")


def _undumped(text: str) -> str:
    """The bytes behind the hex dumps in this text, where a flag is otherwise cut at each row."""
    rows = (m["xxd"] or m["hexdump"] for m in _DUMP_ROW.finditer(text))
    return "".join(bytes.fromhex(row).decode("latin-1") for row in rows)


def _hex_digits(text: str) -> str:
    """The text with the separators people put between hex bytes removed."""
    return _HEX_SEPARATORS.sub("", text).lower()


def _payload_of(flag: str) -> str:
    """The earned part of a flag: what sits inside the wrapper, else the whole."""
    match = _FLAG_CORE.match(flag)
    return match.group("core") if match else flag


def _prefix_of(flag: str) -> str:
    """The wrapper's name (`csictf{...}` -> `csictf`), or empty when unwrapped."""
    match = _FLAG_CORE.match(flag)
    return match.group("prefix").strip() if match else ""


class _Executor(Protocol):
    """The slice of `Sandbox` that re-derivation needs."""

    def exec(self, argv_or_script: str, *, timeout_s: int) -> object: ...


def _authored_in(flag: str, command: str) -> bool:
    """Whether the agent wrote this flag's payload into the command.

    Matching the payload catches quoting such as doubled braces in an f-string.
    """
    if not command:
        return False
    if flag in command:
        return True
    core = _payload_of(flag)
    if core == flag:
        return False
    return len(core) >= _MIN_CORE_LEN and core in command


def _types_short_value(flag: str, command: str) -> bool:
    core = _payload_of(flag)
    if core == flag or len(core) >= _MIN_CORE_LEN:
        return False
    return re.search(rf"(?<!\w){re.escape(core)}(?!\w)", command) is not None


def _is_undecoded(flag: str) -> bool:
    payload = _payload_of(flag)
    if payload == flag or not _HEX_BYTES.fullmatch(payload):
        return False
    return all(0x20 <= byte < 0x7F for byte in bytes.fromhex(payload))


def _assembled_in(flag: str, command: str) -> bool:
    """Whether the agent typed this payload in pieces for the command to join.

    ``'_'.join([...])`` prints a value that appears nowhere in the command.
    """
    core = _JOINERS.sub("", _payload_of(flag))
    return len(core) >= _MIN_PAYLOAD_LEN and core in _JOINERS.sub("", command)


@dataclass(frozen=True)
class ToolObservation:
    """One past tool result the judge can search for provenance.

    ``command`` is the serialized call arguments; ``shell_command`` is its re-runnable form, empty
    for tools that have none, which cannot be re-derived or auto-finalized under `gated`.
    """

    seq: int
    stdout: str
    stderr: str
    command: str = ""
    tool: str = ""
    shell_command: str = ""
    duration_s: float = 0.0
    # Text a separate model call read off the picture this result carried. That call saw
    # the picture and nothing else, so it stands in for re-running a command.
    image_text: str = ""

    @property
    def text(self) -> str:
        return f"{self.stdout}\n{self.stderr}\n{self.image_text}\n{_undumped(self.stdout)}"


@dataclass(frozen=True)
class Check:
    """The result of one check, kept for the trace and for `flag list`."""

    name: str
    passed: bool
    detail: str = ""


@dataclass(frozen=True)
class Rederivation:
    """The sandbox call made during re-derivation, returned for the runner to record."""

    source_seq: int
    command: str
    matched: bool
    stdout: str
    stderr: str
    exit_code: int
    duration_s: float
    truncated: bool = False
    errored: bool = False


@dataclass(frozen=True)
class JudgeVerdict:
    decision: Decision
    provenance_seq: int
    reason: str
    corroboration: int = 0
    checks: tuple[Check, ...] = field(default_factory=tuple)
    # Set whenever re-derivation executed a command; recorded as `flag.rederived`.
    rederivation: Rederivation | None = None
    # Rejected only for looking planted: held after all if the run finds nothing better.
    suspect: bool = False

    @property
    def accepted(self) -> bool:
        """True when the flag is finalized."""
        return self.decision == "finalized"


class FlagJudge:
    """Runs the checks for one run and returns verdicts."""

    def __init__(
        self,
        *,
        approval_policy: ApprovalPolicy = "gated",
        flag_format: str | None = None,
        description: str = "",
        sandbox: _Executor | None = None,
        require_provenance: bool = True,
    ) -> None:
        self._policy = approval_policy
        self._flag_format = flag_format
        self._description = description
        self._sandbox = sandbox
        self._require_provenance = require_provenance
        self._questioned: set[str] = set()

    def judge(
        self,
        *,
        flag: str,
        history: Sequence[ToolObservation],
        fallback_seq: int,
        provenance: str = "",
    ) -> JudgeVerdict:
        checks: list[Check] = []

        # Plausibility first: the cheapest rejections, before any sandbox work.
        verdict = plausibility.assess(flag)
        checks.append(Check("plausibility", verdict.plausible, verdict.reason))
        if not verdict.plausible:
            return self._rejected(fallback_seq, f"implausible flag: {verdict.reason}", checks)

        # A last decoding step left undone. Only questioned once: some flags are hex.
        if flag not in self._questioned and _is_undecoded(flag):
            self._questioned.add(flag)
            detail = (
                "the value inside the wrapper is hex for readable text, so the last decoding "
                "step may be missing. Decode it, print the result and submit that. If the "
                "challenge really asks for the hex, submit the same flag again."
            )
            checks.append(Check("decoded", False, detail))
            return self._rejected(fallback_seq, detail, checks)

        # Provenance, under every policy.
        source, error = self._resolve_provenance(flag, history, provenance)
        if source is None:
            checks.append(Check("provenance", False, error))
            return self._rejected(fallback_seq, error, checks)
        checks.append(Check("provenance", True, self._provenance_detail(flag, source)))

        # Decoy detection, under every policy.
        decoy = decoys.assess(
            flag,
            source_output=source.text,
            source_command=source.command,
            description=self._description,
        )
        checks.append(Check("decoy", not decoy.is_decoy, decoy.reason))
        if decoy.is_decoy:
            if flag in self._description or f"decoy {flag}" not in self._questioned:
                self._questioned.add(f"decoy {flag}")
                detail = (
                    f"looks planted: {decoy.reason}. Look for another flag. If this one still "
                    "stands after that, submit it again and it is held for the operator"
                )
                rejected = self._rejected(source.seq, detail, checks)
                return replace(rejected, suspect=flag not in self._description)
            return JudgeVerdict(
                decision="pending",
                provenance_seq=source.seq,
                reason=f"held for approval: {decoy.reason}",
                checks=tuple(checks),
            )

        # Gating checks never reject; they decide whether a candidate can be finalized without a human.
        corroboration = self._corroboration(flag, history)
        checks.append(
            Check(
                # Always passes: reported for review, never a reason to hold.
                "corroboration",
                True,
                f"{corroboration} independent observation(s)",
            )
        )

        format_ok, format_detail = self._format_check(flag)
        checks.append(Check("flag_format", format_ok, format_detail))

        # Held, not rejected: joining parts that were each found is a real way to
        # finish a challenge, and guessing where the underscores go is not.
        assembled = any(
            _assembled_in(flag, obs.shell_command or obs.command)
            for obs in history
            if obs.seq <= source.seq
        )
        checks.append(
            Check(
                "not_assembled",
                not assembled,
                "the agent typed this value in pieces and joined them" if assembled else "",
            )
        )

        rederived = False
        rederivation = None
        if self._policy == "gated":
            rederived, rederive_detail, rederivation = self._rederive(flag, source)
            checks.append(Check("rederivation", rederived, rederive_detail))

        return self._apply_policy(
            source_seq=source.seq,
            corroboration=corroboration,
            format_ok=format_ok,
            rederived=rederived,
            assembled=assembled,
            checks=checks,
            rederivation=rederivation,
        )

    # -- stages ---------------------------------------------------------------

    def _payload_is_provenance(self, flag: str) -> bool:
        """Whether a sighting of the payload alone can stand as provenance.

        For a computed value in a known wrapper, the whole flag only reaches output if the agent
        types the wrapper. The wrapper must appear in the description or match `--flag-format`.
        """
        payload = _payload_of(flag)
        if payload == flag:
            return False
        prefix = _prefix_of(flag)
        if not prefix:
            return False
        # Case-sensitive and anchored on the brace, so the word "flag" does not attest `flag{...}`.
        if f"{prefix}{{" in self._description:
            return True
        # A matching --flag-format also attests the wrapper.
        if self._flag_format:
            try:
                if re.fullmatch(self._flag_format, flag):
                    return True
            except re.error:
                return False
        return False

    def _evident_in(self, text: str, flag: str) -> bool:
        """Does this text carry the flag — whole, or as its earned payload?"""
        if flag in text or flag in _undumped(text):
            return True
        if not self._payload_is_provenance(flag):
            return False
        payload = _payload_of(flag)
        if len(payload) < _MIN_PAYLOAD_LEN:
            # Alone on its line, or as the value of a label: `decoded: 9fa3`.
            shown = re.compile(rf"(?:^|[:=])\s*['\"]?{re.escape(payload)}['\"]?\s*$", re.MULTILINE)
            return shown.search(text) is not None
        return payload in text

    def _observes(self, obs: ToolObservation, flag: str) -> bool:
        return any(self._evident_in(t, flag) for t in (obs.stdout, obs.stderr, obs.image_text))

    def _provenance_detail(self, flag: str, source: ToolObservation) -> str:
        if flag in source.text:
            return f"observed at seq {source.seq}"
        return f"payload observed at seq {source.seq}, inside a wrapper the challenge states"

    def _authored_before(
        self, flag: str, obs: ToolObservation, history: Sequence[ToolObservation]
    ) -> bool:
        """Whether the agent wrote this flag into any command up to this observation, including an earlier
        `write_file` or `echo` that a later command reads back.
        """
        commands = [other.command for other in history if other.seq <= obs.seq]
        if any(_authored_in(flag, command) for command in commands):
            return True
        # A guess typed as hex, unless the challenge gave that hex.
        hexed = _payload_of(flag).encode().hex()
        if len(hexed) >= 2 * _MIN_CORE_LEN and any(hexed in _hex_digits(c) for c in commands):
            given = [self._description, *(other.text for other in history if other.seq < obs.seq)]
            if not any(hexed in _hex_digits(text) for text in given):
                return True
        # Seeing "61" is no evidence if the agent typed it; seeing the whole flag still is.
        return flag not in obs.text and any(_types_short_value(flag, c) for c in commands)

    def _resolve_provenance(
        self, flag: str, history: Sequence[ToolObservation], provenance: str
    ) -> tuple[ToolObservation | None, str]:
        """The cited observation, or why no observation can support this flag."""
        matches = [obs for obs in history if self._observes(obs, flag)]
        supported = [obs for obs in matches if not self._authored_before(flag, obs, history)]

        if not matches:
            if self._payload_is_provenance(flag):
                alone = " on a line of its own" if len(_payload_of(flag)) < _MIN_PAYLOAD_LEN else ""
                return None, (
                    "neither the flag nor the value inside its wrapper appears in any tool output. "
                    f"Compute the whole value from the challenge data in one command, print it{alone}, "
                    "and submit again; the wrapper does not have to be printed"
                )
            return None, (
                "the flag does not appear in any tool output, which does not mean it is wrong. If a "
                "command showed it in parts, print it whole with a command that does not contain it and "
                "submit it again. If the challenge states a wrapper for a computed value, keep that "
                "wrapper exactly"
            )
        if not supported:
            return None, (
                "the flag only appears in output produced by a command that already "
                "contained it — that is the agent echoing its own guess, not evidence. "
                "Derive the flag from the challenge data and cite the command that "
                "produced it."
            )

        cited = parse_seq(provenance)
        if cited is None:
            if not self._require_provenance:
                return supported[-1], ""
            return None, (
                "submit_flag needs `provenance`: the seq number shown in the "
                "[observation seq=N] header of the tool result where the flag appeared."
            )

        # A wrong citation is a slip, not a wrong flag: judge the first output that shows the value.
        return next((obs for obs in supported if obs.seq == cited), supported[0]), ""

    def _corroboration(self, flag: str, history: Sequence[ToolObservation]) -> int:
        """How many independent observations produced this string.

        Independent means a different tool call and a different output fingerprint.
        """
        seen_commands: set[str] = set()
        seen_prints: set[str] = set()
        count = 0
        for obs in history:
            if not self._observes(obs, flag) or self._authored_before(flag, obs, history):
                continue
            print_ = fingerprint(obs.text)
            if obs.command in seen_commands or print_ in seen_prints:
                continue
            seen_commands.add(obs.command)
            seen_prints.add(print_)
            count += 1
        return count

    def _format_check(self, flag: str) -> tuple[bool, str]:
        """Match `--flag-format`. Passes when none was supplied."""
        if not self._flag_format:
            return True, "no --flag-format supplied; nothing to match against"
        try:
            pattern = re.compile(self._flag_format)
        except re.error as exc:
            return False, f"--flag-format is not a valid regex: {exc}"
        if pattern.fullmatch(flag):
            return True, f"matches {self._flag_format}"
        return False, f"does not match {self._flag_format}"

    def _rederive(
        self, flag: str, source: ToolObservation
    ) -> tuple[bool, str, Rederivation | None]:
        """Re-run the cited command and require the same string back.

        Returns a record of the execution only when a command actually ran.
        """
        if source.image_text and self._evident_in(source.image_text, flag):
            return True, "a second, separate reading of the picture shows the same flag", None
        if self._sandbox is None:
            return False, "no sandbox available to re-derive in", None
        if not source.shell_command:
            return False, f"the cited observation (seq {source.seq}) has no re-runnable command", None
        try:
            result = self._sandbox.exec(
                source.shell_command,
                timeout_s=max(REDERIVE_TIMEOUT_S, int(source.duration_s * 2)),
            )
        except Exception as exc:  # a failed re-derivation is a verdict, not a crash
            detail = f"re-running the cited command failed: {exc}"
            # Recorded even on failure: replay calls exec here too, and an unrecorded call would desynchronize
            # its queue.
            return (
                False,
                detail,
                Rederivation(
                    source_seq=source.seq,
                    command=source.shell_command,
                    matched=False,
                    stdout="",
                    stderr=str(exc),
                    exit_code=-1,
                    duration_s=0.0,
                    errored=True,
                ),
            )
        stdout = str(getattr(result, "stdout", ""))
        stderr = str(getattr(result, "stderr", ""))
        matched = self._evident_in(stdout, flag) or self._evident_in(stderr, flag)
        record = Rederivation(
            source_seq=source.seq,
            command=source.shell_command,
            matched=matched,
            stdout=stdout,
            stderr=stderr,
            exit_code=int(getattr(result, "exit_code", 0) or 0),
            duration_s=float(getattr(result, "duration_s", 0.0) or 0.0),
            truncated=bool(getattr(result, "truncated", False)),
        )
        if matched:
            return True, "re-running the cited command produced the same flag", record
        return False, "re-running the cited command did not produce the flag again", record

    def _apply_policy(
        self,
        *,
        source_seq: int,
        corroboration: int,
        format_ok: bool,
        rederived: bool,
        assembled: bool,
        checks: list[Check],
        rederivation: Rederivation | None = None,
    ) -> JudgeVerdict:
        if self._policy == "auto":
            if not format_ok:
                return JudgeVerdict(
                    decision="pending",
                    provenance_seq=source_seq,
                    reason=(
                        "--approval auto, but the flag does not match the required "
                        "--flag-format; held for approval"
                    ),
                    corroboration=corroboration,
                    checks=tuple(checks),
                    rederivation=rederivation,
                )
            return JudgeVerdict(
                decision="finalized",
                provenance_seq=source_seq,
                reason="--approval auto: finalized on plausibility and provenance alone",
                corroboration=corroboration,
                checks=tuple(checks),
                rederivation=rederivation,
            )
        if self._policy == "strict":
            return JudgeVerdict(
                decision="pending",
                provenance_seq=source_seq,
                reason="--approval strict: candidates are never auto-finalized",
                corroboration=corroboration,
                checks=tuple(checks),
                rederivation=rederivation,
            )

        if format_ok and rederived and not assembled:
            return JudgeVerdict(
                decision="finalized",
                provenance_seq=source_seq,
                reason=f"{next(c.detail for c in checks if c.name == 'rederivation')}, "
                "and it matches the expected format",
                corroboration=corroboration,
                checks=tuple(checks),
                rederivation=rederivation,
            )
        unmet = "; ".join(
            f"{check.name}: {check.detail}"
            for check in checks
            if not check.passed and check.name in _GATING_CHECKS
        )
        return JudgeVerdict(
            decision="pending",
            provenance_seq=source_seq,
            reason=f"held for approval — {unmet}" if unmet else "held for approval",
            corroboration=corroboration,
            checks=tuple(checks),
            rederivation=rederivation,
        )

    @staticmethod
    def _rejected(seq: int, reason: str, checks: list[Check]) -> JudgeVerdict:
        return JudgeVerdict(
            decision="rejected", provenance_seq=seq, reason=reason, checks=tuple(checks)
        )


def parse_seq(provenance: str) -> int | None:
    match = _SEQ_IN_TEXT.search(provenance or "")
    return int(match.group(0)) if match else None


def judge_candidate(
    *,
    flag: str,
    history: list[ToolObservation],
    fallback_seq: int,
) -> JudgeVerdict:
    """Plausibility, provenance and anti-echo only, with no approval policy. Used by tests; runs use
    `FlagJudge`.
    """
    verdict = FlagJudge(approval_policy="auto", require_provenance=False).judge(
        flag=flag, history=history, fallback_seq=fallback_seq
    )
    if verdict.decision == "finalized":
        return JudgeVerdict(
            decision="finalized",
            provenance_seq=verdict.provenance_seq,
            reason=f"flag observed verbatim in tool output at seq {verdict.provenance_seq}",
            corroboration=verdict.corroboration,
            checks=verdict.checks,
        )
    return verdict
