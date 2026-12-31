"""Cassette recording and replay, with no network call on replay.

Request/response pairs are stored in ``cassette.jsonl`` keyed by a hash of the request.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from runectl.errors import ProviderError
from runectl.providers.base import Completion, Message, Provider
from runectl.providers.registry import ThinkingLevel
from runectl.tools.schema import ToolSchema


def request_hash(
    system: str,
    messages: Sequence[Message],
    tools: Sequence[ToolSchema],
    max_tokens: int,
    thinking: ThinkingLevel = "off",
) -> str:
    # Thinking is part of the request identity, so a recording made without it is never served to a
    # request that asks for it.
    payload = {
        "system": system,
        "messages": [m.model_dump(mode="json") for m in messages],
        "tools": sorted(t.name for t in tools),
        "max_tokens": max_tokens,
        "thinking": thinking,
    }
    encoded = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class CassetteEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    request_hash: str
    response: dict[str, Any]


class RecordingProvider:
    """Wraps a real provider and appends each request/response pair to the cassette."""

    def __init__(self, inner: Provider, cassette_path: Path) -> None:
        self._inner = inner
        self._cassette_path = cassette_path
        self._cassette_path.parent.mkdir(parents=True, exist_ok=True)

    def complete(
        self,
        *,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema],
        max_tokens: int,
        thinking: ThinkingLevel = "off",
    ) -> Completion:
        completion = self._inner.complete(
            system=system, messages=messages, tools=tools, max_tokens=max_tokens, thinking=thinking
        )
        entry = CassetteEntry(
            request_hash=request_hash(system, messages, tools, max_tokens, thinking),
            response=completion.model_dump(mode="json"),
        )
        with self._cassette_path.open("a", encoding="utf-8") as fh:
            fh.write(entry.model_dump_json() + "\n")
        return completion


class ReplayProvider:
    """Serves recorded completions by request hash."""

    def __init__(self, cassette_path: Path) -> None:
        self._by_hash: dict[str, list[Completion]] = {}
        if cassette_path.exists():
            for line in cassette_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                entry = CassetteEntry.model_validate_json(line)
                self._by_hash.setdefault(entry.request_hash, []).append(
                    Completion.model_validate(entry.response)
                )
        self._cursor: dict[str, int] = {}

    def complete(
        self,
        *,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema],
        max_tokens: int,
        thinking: ThinkingLevel = "off",
    ) -> Completion:
        key = request_hash(system, messages, tools, max_tokens, thinking)
        candidates = self._by_hash.get(key)
        if not candidates:
            # An unrecorded request means the replay has diverged.
            raise ProviderError(
                "replay diverged: no recorded response for this request. The loop "
                "asked the model something different from the recorded run."
            )
        cursor = self._cursor.get(key, 0)
        if cursor >= len(candidates):
            raise ProviderError(
                "replay diverged: more calls with this request than were recorded."
            )
        self._cursor[key] = cursor + 1
        return candidates[cursor]
