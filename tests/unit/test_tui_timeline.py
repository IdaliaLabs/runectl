"""`timeline.render_event`: a pure function of one event, so no app is needed."""

from __future__ import annotations

from textual.theme import Theme

from runectl.cli.tui.timeline import MAX_COMMAND_LINES, MAX_OUTPUT_LINES, render_event
from runectl.trace.events import (
    BudgetExhausted,
    ChallengeLoaded,
    CostUpdated,
    ErrorEvent,
    FlagCandidate,
    FlagDecision,
    FlagRederived,
    FlagReviewed,
    LlmRequest,
    LlmResponse,
    LlmThinking,
    RunFinished,
    RunStarted,
    StrategyShift,
    ToolCall,
    ToolResultEvent,
    TriageResult,
)

THEME = Theme(
    name="t", primary="#111111", secondary="#222222", accent="#333333", success="#00ff00",
    warning="#ffff00", error="#ff0000", foreground="#eeeeee", background="#000000", dark=True,
)
WIDTH = 60


def _plain(payload, width: int = WIDTH) -> list[str]:  # type: ignore[no-untyped-def]
    return [t.plain for t in render_event(payload, THEME, width)]


def _result(**kw):  # type: ignore[no-untyped-def]
    base = dict(step=1, tool="run_command", ok=True, kind="output", stdout="", stderr="",
                exit_code=0, duration_s=0.4, truncated=False)
    return ToolResultEvent(**{**base, **kw})


def test_run_started_has_a_title_and_a_dim_settings_line() -> None:
    p = RunStarted(challenge_name="web-1", category="web", model="m1", provider="x",
                   approval_policy="gated", max_steps=40, network="none",
                   thinking_level="high", thinking_clamped_from="max")
    title, settings = render_event(p, THEME, WIDTH)
    assert title.plain == "▶ web-1 [web] · m1"
    assert "max 40 steps" in settings.plain and "thinking=high (clamped from max)" in settings.plain


def test_challenge_and_triage_are_single_dim_lines() -> None:
    assert _plain(ChallengeLoaded(name="n", category="c", description_chars=10, file_count=0)) == [
        "  no files · 10 chars of description"
    ]
    assert _plain(TriageResult(category="c", commands=["a", "b"], findings={})) == ["  triage: 2 command(s)"]


def test_cost_event_is_a_step_rule_filling_the_width() -> None:
    p = CostUpdated(step=3, provider="p", model="m", input_tokens=1, output_tokens=1,
                    cost_usd=0.0124, cumulative_cost_usd=0.0382)
    (line,) = _plain(p)
    assert line.startswith("── step 3 ── $0.0124 · total $0.0382 ")
    assert line.endswith("──") and len(line) == WIDTH - 1


def test_thinking_is_collapsed_and_clipped_to_about_two_lines() -> None:
    p = LlmThinking(step=1, text="word  " * 200, level="high")
    (line,) = _plain(p)
    assert "\n" not in line and "  " not in line
    assert line.endswith("…") and len(line) <= 2 * WIDTH


def test_multiline_command_is_capped_with_a_remainder_line() -> None:
    cmd = "\n".join(f"echo {i}" for i in range(12))
    lines = _plain(ToolCall(step=1, tool="run_command", arguments={"command": cmd}))
    assert lines[0] == "$ echo 0" and lines[1] == "  echo 1"
    assert len(lines) == MAX_COMMAND_LINES + 1
    assert lines[-1].strip() == "… +4 more lines"


def test_other_tools_show_tool_and_argument_summary() -> None:
    (line,) = _plain(ToolCall(step=1, tool="search_flag", arguments={"flag_pattern": "flag{.*}"}))
    assert line == "search_flag flag{.*}"


def test_output_is_indented_capped_and_followed_by_status() -> None:
    body = "\n".join(f"line {i}" for i in range(20)) + "\n" + "x" * 200
    lines = _plain(_result(stdout=body))
    assert lines[0] == "  line 0"
    assert lines[MAX_OUTPUT_LINES].strip() == "… +13 more lines"
    assert lines[-1] == "  ✓ 0.4s"
    clipped = _plain(_result(stdout="y" * 200))
    assert len(clipped[0]) <= WIDTH and clipped[0].endswith("…")


def test_output_falls_back_to_stderr_and_failures_say_why() -> None:
    lines = _plain(_result(ok=False, kind="error", stdout="", stderr="boom", exit_code=2))
    assert lines == ["  boom", "  ✗ exit 2 · 0.4s"]
    assert _plain(_result(ok=False, kind="blocked", exit_code=None)) == ["  blocked"]
    assert _plain(_result(ok=False, kind="error", exit_code=None))[-1] == "  ✗ error · 0.4s"


def test_result_status_colours() -> None:
    ok = render_event(_result(), THEME, WIDTH)[-1]
    bad = render_event(_result(ok=False, kind="error"), THEME, WIDTH)[-1]
    blocked = render_event(_result(ok=False, kind="blocked"), THEME, WIDTH)[-1]
    assert "#00ff00" in str(ok.style) and "#ff0000" in str(bad.style) and "#ffff00" in str(blocked.style)


def test_llm_response_only_when_text_without_a_tool_call() -> None:
    base = dict(
        step=1, model="m", provider="p", stop_reason="end", input_tokens=1, output_tokens=1, cost_usd=0.0
    )
    assert _plain(LlmResponse(text_chars=5, **base)) == ["· model replied with text and no tool call"]
    assert _plain(LlmResponse(text_chars=0, **base)) == []
    assert _plain(LlmRequest(step=1, model="m", provider="p", message_count=1, cached_prefix=False)) == []


def test_flag_and_diagnostic_events_render_with_their_information() -> None:
    shift = StrategyShift(step=2, reason="r", evidence_summary="stuck on sqli")
    assert _plain(shift)[0].endswith("stuck on sqli")
    assert "$0.5000 of $1.00" in _plain(BudgetExhausted(step=2, limit_usd=1.0, spent_usd=0.5))[0]
    cand = _plain(FlagCandidate(step=2, flag="flag{a}", how_found="cat flag", provenance_seq=3))
    assert cand[0] == "? candidate flag{a}" and "cat flag" in cand[1]
    assert "review doubts: odd" in _plain(FlagReviewed(step=2, flag="f", sound=False, reason="odd"))[0]
    rd = _plain(FlagRederived(step=2, source_seq=3, command="cat f", matched=True, stdout="", stderr="",
                              exit_code=0, duration_s=0.1))
    assert rd[0] == "⟲ re-derive seq 3 [same flag]" and "cat f" in rd[1]
    dec = render_event(FlagDecision(step=2, flag="flag{a}", decision="finalized", reason="ok"), THEME, WIDTH)
    assert dec[0].plain == "✓ finalized: flag{a}" and "bold" in str(dec[0].style)
    assert _plain(FlagDecision(step=2, flag="f", decision="rejected", reason="decoy"))[0] == "✗ rejected: f"
    error = ErrorEvent(step=None, kind="provider", message="down", recoverable=False)
    assert _plain(error) == ["! provider: down"]


def _finished(outcome: str, flag: str | None) -> RunFinished:
    return RunFinished(
        outcome=outcome,  # type: ignore[arg-type]
        flag=flag, steps_used=10, progress_steps=4, blocked_steps=1,
        cost_usd=0.5, duration_s=30.4, exit_code=0,
    )


def test_run_finished_has_the_outcome_line_with_the_flag_and_a_stats_line() -> None:
    blank, head, stats = render_event(_finished("solved", "flag{win}"), THEME, WIDTH)
    assert blank.plain == "" and head.plain == "■ solved — flag{win}"
    assert "#00ff00" in str(head.style) and "bold" in str(head.style)
    for part in ("10 steps (4 with progress, 40%)", "$0.5000", "exit 0"):
        assert part in stats.plain
    err = render_event(_finished("error", None), THEME, WIDTH)[1]
    assert err.plain == "■ error" and "#ff0000" in str(err.style)
    assert "#ffff00" in str(render_event(_finished("candidate", None), THEME, WIDTH)[1].style)
