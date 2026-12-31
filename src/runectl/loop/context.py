"""Context management: oversized tool output is cut deterministically and history is summarized.

Sizes are in characters. The summarizer is an injected callback, so this module is
provider-agnostic.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from runectl.categories.schema import Category
from runectl.config import DEFAULT_MAX_HISTORY_CHARS, DEFAULT_TOOL_OUTPUT_LIMIT
from runectl.providers.base import Message

_SALIENT_PATTERN = re.compile(
    r"(?i)[A-Za-z0-9_]{2,}\{[^}]{4,}\}|flag\{|error|fail|not found|permission denied|"
    r"[A-Za-z0-9+/]{20,}={0,2}"
)

# Shorter output is always shown again: a back-reference is no shorter and can read as a failed command.
_DEDUPE_MIN_CHARS = 500

BASE_RULES = """\
You are a CTF solving agent working inside a sandbox at /ctf/. The challenge is a
sanctioned puzzle: the files and any host it names are yours to attack, nothing
else is.

Use exactly one tool call per turn; chain related shell commands in one call.
Never guess a flag: only submit_flag a value you observed verbatim in a tool's
output or in a picture, and say how you found it. If the flag is a value you
compute inside a wrapper the challenge states, printing the computed value alone
is enough; never echo the assembled flag back through a command. The wrapper
itself never has to appear in any output, only the value inside it: put the
stated wrapper around the value in submit_flag, and cite the output that shows
the value. Submit exactly what the output says: do not add separators, fix
spelling or change case. Once your solver has printed a value that fits, submit
it; retyping it into more checks only weakens the evidence.

With your first tool call, write a plan of at most four lines: what kind of
challenge this is, the likeliest route to the flag, and what would show that
route is wrong. Replace the plan when the evidence does.

Do not ask for approval; act on the best next step yourself. Before each call,
state in a sentence what you expect it to show. If two actions in a row on the
same hypothesis produce no new information, change approach rather than
repeating a wider version of the same command. Decode any base64/hex/encoded
string fully the moment you see it, before moving on to something else. No flag
beats a guess.

Working in the sandbox:
- You are an unprivileged user: no root, no sudo, no apt. Do not spend steps
  installing or searching for tools; the ones that matter are listed below.
- Put anything longer than a few lines in a file with write_file, then run it.
  Print intermediate values so a failed run still tells you something.
- A command is stopped after 30 seconds. Set long_running for brute force,
  factoring, symbolic execution or a slow remote (10 minutes).
- Nothing can be typed into a running program. Drive interactive programs and
  remote services from a script (pwntools `process` / `remote`), and give every
  receive a timeout.
- Start a local service with `cmd >/tmp/svc.log 2>&1 &`; it keeps running
  between calls.
"""


def build_system_prompt(category: Category) -> str:
    """The static system prompt, identical across steps so provider prompt caching applies."""
    installed = ", ".join(category.required_tools)
    tools = f"Installed for this category: {installed}.\n" if installed else ""
    return f"{BASE_RULES}{tools}\nCATEGORY: {category.name}\n{category.brief}\n\n{category.playbook}"


def summarize_tool_output(text: str, *, limit: int = DEFAULT_TOOL_OUTPUT_LIMIT) -> str:
    """Head, salient middle lines and tail, about ``limit`` characters.

    No model is used: a paraphrase of disassembly or hex is useless to the solver.
    """
    if len(text) <= limit:
        return text
    head, tail = text[: limit // 2], text[-limit // 4 :]
    middle = text[len(head) : len(text) - len(tail)]
    # Each line is bounded so one huge line cannot crowd out the rest.
    salient = [line[:300] for line in middle.splitlines() if _SALIENT_PATTERN.search(line)]
    return (
        f"[output is {len(text)} chars and is cut below. To read the missing part, run the "
        f"command again into a file under /tmp and page it with sed -n or grep]\n{head}\n"
        f"--- salient lines from the cut part ---\n{chr(10).join(salient)[: limit // 4]}\n"
        f"--- tail ---\n{tail}"
    )


@dataclass
class ContextBuilder:
    """Dedupes identical tool output by digest, applies the output limit, and compacts history."""

    limit: int = DEFAULT_TOOL_OUTPUT_LIMIT
    max_chars: int = DEFAULT_MAX_HISTORY_CHARS
    llm_summarize: Callable[[str], str] | None = None
    _seen_digests: dict[str, int] = field(default_factory=dict)

    def render_tool_output(self, text: str, *, step: int) -> str:
        if len(text) < _DEDUPE_MIN_CHARS:
            return text
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        seen_at = self._seen_digests.get(digest)
        if seen_at is not None:
            return f"[identical to output already seen at step {seen_at}]"
        self._seen_digests[digest] = step
        return summarize_tool_output(text, limit=self.limit)

    def maybe_compact(self, history: list[Message]) -> list[Message]:
        """Compact once history outgrows the budget; a no-op below it."""
        compacted = compact_history(
            history, max_chars=self.max_chars, summarize=self._summarize_messages
        )
        if compacted is not history:
            # The outputs these digests point at are gone from the conversation, so
            # "identical to output already seen" would now point at nothing.
            self._seen_digests.clear()
        return compacted

    def _summarize_messages(self, messages: list[Message]) -> str:
        rendered = "\n".join(_render_for_summary(m) for m in messages)
        if self.llm_summarize is not None:
            summary = self.llm_summarize(rendered)
            if summary.strip():
                return summary
            # No summarizer, or an empty summary: fall back to extraction so older context is not dropped.
        return summarize_tool_output(rendered, limit=self.limit)


def _render_for_summary(message: Message) -> str:
    """One message rendered for the summarizer, including tool call arguments so it can report which
    commands were already tried.
    """
    parts = [f"[{message.role}] {message.content}".rstrip()]
    if message.images:
        parts.append(f"[{message.role} viewed {len(message.images)} image(s), not kept]")
    for call in message.tool_calls:
        parts.append(
            f"[{message.role} ran {call.name}] "
            + json.dumps(call.arguments, sort_keys=True, ensure_ascii=False)
        )
    return "\n".join(parts)


def _history_chars(history: list[Message]) -> int:
    return sum(len(_render_for_summary(message)) for message in history)


def compact_history(
    history: list[Message],
    *,
    max_chars: int,
    summarize: Callable[[list[Message]], str],
) -> list[Message]:
    """Once history exceeds ``max_chars``, fold everything after the first message into one summary.

    ``history[0]`` (the challenge) stays verbatim. No earlier assistant turn is replayed, so a
    provider thinking block is never sent against an edited prefix.
    """
    # Two messages is a first turn or already compacted; folding again would summarize a summary.
    if len(history) <= 2 or _history_chars(history) <= max_chars:
        return history
    head, older = history[0], history[1:]
    summary_text = summarize(older)
    summary_message = Message(
        role="user",
        content=f"[compacted summary of {len(older)} earlier messages]\n{summary_text}",
    )
    return [head, summary_message]
