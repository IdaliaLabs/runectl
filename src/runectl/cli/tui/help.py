"""The `?` help overlay. Static reference text; nothing here reads run state."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

_HELP_TEXT = """\
[b]Run list[/b]
  Status    ✓ solved   ? candidate, held for approval   ✗ exhausted
            ! error or failed to start   ⠋ running   ◌ interrupted
  Columns   status, challenge, category, model, cost, age
  Rows      the cursor loads a run into the detail pane; Enter loads at once
  interrupted: no outcome recorded and the trace untouched for 10 minutes

[b]Keys[/b]
  n  new run              /  filter the list       k  API keys
  a  arena image          y  copy flag (or run id) ?  this screen
  q  quit                 r  refresh list and environment checks
  c  config defaults      m  model registry        b  bench suite
  x  attach to container  X  kill a run started here
  i  rebuild index        R  replay-check the selected run (no spend)
  w  save a Markdown writeup of the selected run in the current directory
  1-4  Timeline, Thinking, Flags, Raw          ctrl+p  command palette

[b]Filter[/b]
  /  opens the filter. Terms are space-separated and ANDed, case-insensitive,
  matched against challenge, category, model and outcome. Enter keeps the
  filter and returns to the list; Escape clears it.

[b]Detail tabs[/b]
  1 Timeline  steps with rule, command, output and cost; the outcome ends it
  2 Thinking  the model's reasoning in full
  3 Flags     candidates held for approval; Enter approves the highlighted one
  4 Raw       recorded events as JSON

[b]Approval policy[/b] (--approval; the launcher and config set it)
  gated   a candidate finalizes if the checks pass: provenance, no decoy
          markers, --flag-format when given, and re-derivation in the sandbox.
          Any failed gating check holds it pending. Default.
  strict  nothing finalizes. Every cleared candidate is held; the run ends as
          `candidate` until approved.
  auto    finalizes on provenance and plausibility alone, without
          re-derivation. A flag outside --flag-format is held.
  Provenance and decoy checks apply under every policy. Re-derivation shows
  that a command reproduces the string, not that the answer is correct.
  Approval runs `runectl flag approve`.

Press [b]?[/b] or [b]Escape[/b] to close.
"""


class HelpScreen(ModalScreen[None]):
    DEFAULT_CSS = """
    HelpScreen {
        align: center middle;
    }
    #help-box {
        width: 82;
        max-width: 96%;
        height: auto;
        max-height: 92%;
        border: heavy $primary;
        padding: 1 3;
        background: $surface;
    }
    """

    BINDINGS = [("escape", "dismiss", "Close"), ("question_mark", "dismiss", "Close")]

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="help-box"):
            yield Static(_HELP_TEXT)
