"""Scripted completions for deterministic tests with no API spend.

A step may be a callable taking the history, so it can cite the `seq` of an observation.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from runectl.providers.base import Completion, Message
from runectl.providers.registry import ThinkingLevel
from runectl.tools.schema import ToolSchema

Step = Completion | Callable[[Sequence[Message]], Completion]


class ScriptedProvider:
    """Returns completions from a fixed list, one per call, in order."""

    def __init__(self, completions: Sequence[Step]) -> None:
        self._completions = list(completions)
        self._cursor = 0
        # Thinking level of each call, for tests to assert on.
        self.thinking_requests: list[ThinkingLevel] = []

    def complete(
        self,
        *,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema],
        max_tokens: int,
        thinking: ThinkingLevel = "off",
    ) -> Completion:
        if self._cursor >= len(self._completions):
            raise IndexError("ScriptedProvider: complete() called past the end of the script")
        self.thinking_requests.append(thinking)
        step = self._completions[self._cursor]
        self._cursor += 1
        return step(messages) if callable(step) else step
