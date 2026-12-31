"""The false-flag subsystem (D15, D11) — the judge that decides a submitted flag.

A wrong flag scores worse than no flag, so this module's bias is explicit: every
check that cannot be *satisfied* leaves a candidate `pending` rather than
finalizing it. Five mechanisms, in the order D15 names them:

1. **Provenance is mandatory** — `submit_flag(flag, how_found, provenance)`. The
   agent cites the `seq` of the observation it saw the flag in; the judge
   re-reads that observation and confirms the flag literally appears there, and
   that the flag did not appear *because the agent wrote it into the command*.
   That last part is not hypothetical: the first real run of this tool printed
   its own guess and had it accepted (run 20260908-033407-cfa0ad, 2026-09-07).
   What must appear is the flag's **payload** — the part inside the wrapper —
   because the wrapper is published in the challenge and nobody earns it
   (`_payload_is_provenance`, 2026-09-08).
2. **Verification re-derivation** — the cited command is re-run in the sandbox
   and must produce the same string again. A model-judgement disconfirmation
   pass ran here too, from 2026-09-08; it was advisory (D11) by the same day,
   and removed outright 2026-09-10 for costing a call on every candidate
   without ever changing a verdict — see the D11 amendment.
3. **Decoy detection** — `flags/decoys.py`.
4. **Independent corroboration** is still counted and reported, but **no longer
   gates** — see the 2026-09-08 D11 amendment and `bench/results/README.md`. It
   held four correct flags and finalized a wrong one, because a clean solve
   produces its answer once and a stubborn agent produces it as many times as
   the checker asks for.

What actually gates a candidate under `gated`, then, is the deterministic set:
provenance and anti-echo, decoy markers, `--flag-format`, and re-derivation in
the sandbox. That is not a retreat — it is what the bench evidence supports.
Both model-judgement mechanisms tried so far were satisfiable or fooled by the
model they were judging; the sandbox is not.
5. **No-flag-is-success** — enforced by the loop, not here: a rejection is
   feedback and the run continues; exhausting without a flag exits 3 rather
   than fabricating one. The base rules (`loop/context.py`) say so to the model.

`--approval` (D11) decides what a *cleared* candidate becomes, and nothing else:
mechanisms 1 and 3 are unconditional under every policy.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from runectl.flags import decoys, plausibility
from runectl.progress.fingerprint import fingerprint

Decision = Literal["finalized", "pending", "rejected"]

# The closed set of `--approval` policies (D11). Declared here, beside the judge
# that is the authority on what each one means, so the CLI and the TUI validate
# against the same vocabulary rather than each keeping their own copy.
ApprovalPolicy = Literal["gated", "strict", "auto"]
APPROVAL_POLICIES: tuple[ApprovalPolicy, ...] = ("gated", "strict", "auto")

# A re-derivation repeats a command that already ran once, so it is given at least
# this long, and longer when the original was slower. A flat 60s held every correct
# flag that came out of a longer solver (fixed 2026-12-30).
REDERIVE_TIMEOUT_S = 60

# The distinctive part of a flag: whatever sits inside the outermost braces.
# `csictf{h45t4d}` -> prefix `csictf`, payload `h45t4d`. Flags without braces
# have no wrapper and are used whole.
_FLAG_CORE = re.compile(r"^(?P<prefix>[^{]*)\{(?P<core>.+)\}\Z", re.DOTALL)

# Below this length a payload is too generic to be evidence of authorship —
# `flag{a}` would match nearly any command text. This threshold guards a
# *rejection*, so erring short is the safe direction.
_MIN_CORE_LEN = 4

# The threshold for letting a payload sighting stand as provenance. This one
# guards an *acceptance*, so it errs long: a short string appearing somewhere in
# a wall of output is coincidence, not evidence.
_MIN_PAYLOAD_LEN = 8

_SEQ_IN_TEXT = re.compile(r"\d+")

_HEX_BYTES = re.compile(r"(?:[0-9a-fA-F]{2}){4,}")

# The checks whose failure can hold a candidate under `gated`. Everything else
# a verdict carries — corroboration — is recorded for whoever reads it and
# decides nothing (D11, amended 2026-09-08).
_GATING_CHECKS = frozenset({"flag_format", "rederivation", "not_assembled"})

# JSON escapes and everything that is not a letter or digit.
_JOINERS = re.compile(r"\\[nrt]|[\W_]+")


def _payload_of(flag: str) -> str:
    """The earned part of a flag: what sits inside the wrapper, else the whole."""
    match = _FLAG_CORE.match(flag)
    return match.group("core") if match else flag


def _prefix_of(flag: str) -> str:
    """The wrapper's name — `csictf{...}` -> `csictf`. Empty when unwrapped."""
    match = _FLAG_CORE.match(flag)
    return match.group("prefix").strip() if match else ""


class _Executor(Protocol):
    """Just the slice of `Sandbox` re-derivation needs (D6: take what you need)."""

    def exec(self, argv_or_script: str, *, timeout_s: int) -> object: ...


def _authored_in(flag: str, command: str) -> bool:
    """Did the agent write this flag's payload into the command itself?

    Matching the whole flag string is not enough: the run that motivated this
    check printed its guess from an f-string (`print(f"csictf{{{{...}}}}")`), so
    the command contained doubled braces and the literal flag never appeared in
    it. The payload inside the braces is what the agent actually had to type,
    and it survives that kind of quoting.
    """
    if not command:
        return False
    if flag in command:
        return True
    core = _payload_of(flag)
    if core == flag:
        return False
    return len(core) >= _MIN_CORE_LEN and core in command


def _is_undecoded(flag: str) -> bool:
    payload = _payload_of(flag)
    if payload == flag or not _HEX_BYTES.fullmatch(payload):
        return False
    return all(0x20 <= byte < 0x7F for byte in bytes.fromhex(payload))


def _assembled_in(flag: str, command: str) -> bool:
    """Did the agent type this payload in pieces, for the command to join?

    ``'_'.join(['reads', 'like', 'words'])`` prints a value that is nowhere in the
    command, so `_authored_in` misses it, and re-running it proves nothing.
    """
    core = _JOINERS.sub("", _payload_of(flag))
    return len(core) >= _MIN_PAYLOAD_LEN and core in _JOINERS.sub("", command)


@dataclass(frozen=True)
class ToolObservation:
    """One past tool result the judge can search for provenance.

    ``command`` is the serialized arguments of the call that produced it — the
    judge needs it to tell evidence from echo. ``shell_command`` is the same
    call reduced to something re-runnable, and is empty for tools that have no
    such form; without it a candidate cannot be re-derived (D15 mechanism 2)
    and so cannot be auto-finalized under `gated`.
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
        return f"{self.stdout}\n{self.stderr}\n{self.image_text}"


@dataclass(frozen=True)
class Check:
    """One named mechanism's result, kept for the trace and for `flag list`."""

    name: str
    passed: bool
    detail: str = ""


@dataclass(frozen=True)
class Rederivation:
    """What mechanism 2's sandbox call actually did, for the runner to record.

    The judge returns this rather than emitting it: it mutates nothing and owns
    no writer (D6). ``None`` on the paths that never reach ``exec`` at all — no
    sandbox, or a cited observation with no re-runnable command — so the runner
    emits an event only when a command genuinely ran.
    """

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
    # Set whenever mechanism 2 actually executed something; the runner turns it
    # into a `flag.rederived` event so the trace records every sandbox command.
    rederivation: Rederivation | None = None

    @property
    def accepted(self) -> bool:
        """Back-compatible with the M4 judge: accepted means *finalized*."""
        return self.decision == "finalized"


class FlagJudge:
    """Runs the D15 pipeline for one run and returns verdicts."""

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

        # 1. Plausibility (D11) — cheapest rejections first, before any sandbox work.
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

        # 2. Provenance (D15 mechanism 1) — unconditional under every policy.
        source, error = self._resolve_provenance(flag, history, provenance)
        if source is None:
            checks.append(Check("provenance", False, error))
            return self._rejected(fallback_seq, error, checks)
        checks.append(Check("provenance", True, self._provenance_detail(flag, source)))

        # 3. Decoy detection (D15 mechanism 3) — also unconditional.
        decoy = decoys.assess(
            flag,
            source_output=source.text,
            source_command=source.command,
            description=self._description,
        )
        checks.append(Check("decoy", not decoy.is_decoy, decoy.reason))
        if decoy.is_decoy:
            return self._rejected(source.seq, f"looks planted: {decoy.reason}", checks)

        # 4. The gating checks. These never reject — they decide whether a
        #    candidate is eligible to be finalized without a human (D11).
        corroboration = self._corroboration(flag, history)
        checks.append(
            Check(
                # Always passes: reported for whoever reads a held candidate,
                # never a reason to hold one (D11, amended 2026-09-08).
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
        """May a sighting of the payload alone stand as provenance?

        The wrapper is public. It is printed in the challenge description and
        passed as `--flag-format`, so nobody earns it, and no correct solver can
        be required to make it appear in output. For a flag that is a computed
        value inside a known wrapper — `csictf{785539772602034710213927792950}`,
        bench `machine-fix` — the whole string can only reach a tool's output if
        the agent types the wrapper into the command, which is exactly what the
        anti-echo rule rejects. Provenance therefore matches on the payload, and
        the wrapper has to be attested by the challenge rather than invented by
        the agent: if the agent made the prefix up, this returns False and the
        whole flag is required as before.
        """
        payload = _payload_of(flag)
        if payload == flag or len(payload) < _MIN_PAYLOAD_LEN:
            return False
        prefix = _prefix_of(flag)
        if not prefix:
            return False
        # `f"{prefix}{{"` — the wrapper as it is actually written, e.g. `csictf{`.
        # Case-sensitive and anchored on the brace so the generic word "flag" in a
        # description does not attest an invented `flag{...}` wrapper (D15).
        if f"{prefix}{{" in self._description:
            return True
        # A --flag-format that fully matches the flag attests the wrapper too — the
        # user wrote the exact shape, braces included (as an escaped `\{` regex, so
        # the literal-substring test above never sees it).
        if self._flag_format:
            try:
                if re.fullmatch(self._flag_format, flag):
                    return True
            except re.error:
                return False
        return False

    def _evident_in(self, text: str, flag: str) -> bool:
        """Does this text carry the flag — whole, or as its earned payload?"""
        if flag in text:
            return True
        return self._payload_is_provenance(flag) and _payload_of(flag) in text

    def _observes(self, obs: ToolObservation, flag: str) -> bool:
        return any(self._evident_in(t, flag) for t in (obs.stdout, obs.stderr, obs.image_text))

    def _provenance_detail(self, flag: str, source: ToolObservation) -> str:
        if flag in source.text:
            return f"observed at seq {source.seq}"
        return f"payload observed at seq {source.seq}, inside a wrapper the challenge states"

    def _authored_before(
        self, flag: str, obs: ToolObservation, history: Sequence[ToolObservation]
    ) -> bool:
        """Did the agent write this flag into *any* command up to this observation?

        Not just the observation's own command (D15): a guess written with
        `write_file`/`echo` at an earlier step, then surfaced by a later
        `cat`/`search_flag`, is the same self-authorship one hop removed.
        """
        return any(
            _authored_in(flag, other.command) for other in history if other.seq <= obs.seq
        )

    def _resolve_provenance(
        self, flag: str, history: Sequence[ToolObservation], provenance: str
    ) -> tuple[ToolObservation | None, str]:
        """The cited observation, or why no observation can support this flag."""
        matches = [obs for obs in history if self._observes(obs, flag)]
        supported = [obs for obs in matches if not self._authored_before(flag, obs, history)]

        if not matches:
            if self._payload_is_provenance(flag):
                return None, (
                    "neither the flag nor the value inside its wrapper appears in any "
                    "tool output this run has observed"
                )
            return None, "flag does not appear verbatim in any tool output this run has observed"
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

        by_seq = {obs.seq: obs for obs in supported}
        if cited in by_seq:
            return by_seq[cited], ""
        if any(obs.seq == cited for obs in matches):
            # The cited output came after the agent had typed the value, but an
            # earlier one shows it with no command having contained it. That one is
            # the evidence, so it is what gets judged and re-derived. Rejecting here
            # threw away a correct flag over which copy was cited (2026-12-30).
            return supported[0], ""
        return None, (
            f"the flag does not appear in the observation you cited (seq {cited}). "
            "Cite the seq of the tool result you actually read it in."
        )

    def _corroboration(self, flag: str, history: Sequence[ToolObservation]) -> int:
        """How many *independent* observations produced this string (D15 §4).

        Independent means a different tool call and a different output
        fingerprint (D8): running the same solver twice, or two commands whose
        output normalizes to the same thing, is one piece of evidence seen
        twice, not two.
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
        """Match `--flag-format` when one was supplied (D11).

        With no format supplied there is nothing to match, and treating that as
        a failure would silently turn `gated` into `strict` for every challenge
        whose format the user did not type out. It passes, and says so.
        """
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
        """Re-run the cited command and require the same string back (D15 §2).

        Returns the verdict plus, when a command actually executed, a record of
        it for the caller to write to the trace. The two early returns below
        never reach ``exec``, so they carry no record and produce no event.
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
            # Recorded even though nothing came back: a replay will call exec
            # here too, and an unrecorded call is exactly what desynchronizes
            # ReplaySandbox's queue.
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
    """Provenance-only judging: does a tool *produce* this flag, or echo it back?

    The M4 entry point, kept because it is exactly the subset of the pipeline
    that has no policy in it — plausibility, provenance, anti-echo — and the
    regression tests for the laundering incident are written against it. New
    code uses `FlagJudge`, which adds decoys, corroboration, re-derivation and
    the `--approval` policy on top of these same stages.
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
