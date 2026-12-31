"""Anthropic adapter.

Thinking uses adaptive mode plus an effort level; `budget_tokens` is rejected with a 400.
Thinking blocks are replayed first in the next assistant turn, as the API requires.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

import anthropic
from anthropic.types import RedactedThinkingBlock, TextBlock, ThinkingBlock, ToolUseBlock

from runectl.providers.base import (
    Completion,
    Message,
    ToolCallRequest,
    Usage,
    api_error,
    auth_error,
    transient_or_billing,
)
from runectl.providers.registry import ThinkingLevel
from runectl.tools.schema import ToolSchema, to_anthropic

# 5xx, 429 and timeouts are retried by complete_with_retry.
_TRANSIENT_ERRORS: tuple[type[Exception], ...] = (
    anthropic.RateLimitError,
    anthropic.APIConnectionError,
    anthropic.APITimeoutError,
    anthropic.InternalServerError,
    anthropic.OverloadedError,
)


def _with_images(message: Message) -> str | list[dict[str, Any]]:
    if not message.images:
        return message.content
    return [
        {"type": "text", "text": message.content},
        *(
            {"type": "image", "source": {"type": "base64", "media_type": i.media_type, "data": i.data}}
            for i in message.images
        ),
    ]


def _to_anthropic_messages(messages: Sequence[Message]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for message in messages:
        if message.role == "system":
            continue  # system is a separate top-level param
        if message.role == "user":
            out.append({"role": "user", "content": _with_images(message)})
        elif message.role == "assistant":
            # Skip a wholly empty assistant turn: content:[] is a 400.
            if not message.content and not message.tool_calls and not message.thinking_blocks:
                continue
            content: list[dict[str, Any]] = []
            # Thinking blocks go first, unmodified, as the API requires.
            content.extend(message.thinking_blocks)
            if message.content:
                content.append({"type": "text", "text": message.content})
            for call in message.tool_calls:
                content.append(
                    {"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments}
                )
            out.append({"role": "assistant", "content": content})
        elif message.role == "tool":
            out.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": message.tool_call_id,
                            "content": _with_images(message),
                        }
                    ],
                }
            )
    return out


class AnthropicProvider:
    def __init__(
        self,
        *,
        model_id: str,
        api_key: str,
        client: anthropic.Anthropic | None = None,
        prompt_cache: bool = True,
    ) -> None:
        self._model_id = model_id
        # max_retries=0: runectl owns retries; the SDK's own would nest and could bill one call twice.
        self._client = client or anthropic.Anthropic(api_key=api_key, max_retries=0)
        self._prompt_cache = prompt_cache

    def complete(
        self,
        *,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema],
        max_tokens: int,
        thinking: ThinkingLevel = "off",
    ) -> Completion:
        # Top-level auto-caching moves the breakpoint to the end of the message list, so each step reads
        # the previous prefix from cache. The system prompt alone is below the minimum cacheable size.
        extra: dict[str, Any] = (
            {"cache_control": {"type": "ephemeral"}} if self._prompt_cache else {}
        )
        # display="summarized" is required; the default returns empty thinking text.
        if thinking != "off":
            extra["thinking"] = {"type": "adaptive", "display": "summarized"}
            extra["output_config"] = {"effort": thinking}
        try:
            response = self._client.messages.create(
                model=self._model_id,
                max_tokens=max_tokens,
                system=system,
                # Plain dicts in the documented wire format; the SDK TypedDicts are stricter than needed.
                messages=cast(Any, _to_anthropic_messages(messages)),
                tools=cast(Any, to_anthropic(tools)),
                **cast(Any, extra),
            )
        except _TRANSIENT_ERRORS as exc:
            raise transient_or_billing("Anthropic", exc) from exc
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
            raise auth_error("Anthropic", exc) from exc
        except anthropic.APIError as exc:
            # Any other SDK error becomes a ProviderError.
            raise api_error("Anthropic", exc) from exc

        text_parts: list[str] = []
        thinking_parts: list[str] = []
        thinking_blocks: list[dict[str, Any]] = []
        tool_calls: list[ToolCallRequest] = []
        for block in response.content:
            if isinstance(block, TextBlock):
                text_parts.append(block.text)
            elif isinstance(block, ThinkingBlock):
                thinking_parts.append(block.thinking)
                # Stored verbatim for replay.
                thinking_blocks.append(block.model_dump())
            elif isinstance(block, RedactedThinkingBlock):
                # redacted_thinking must also be replayed unmodified, or the next request is a 400.
                thinking_blocks.append(block.model_dump())
            elif isinstance(block, ToolUseBlock):
                raw_input = block.input
                tool_calls.append(
                    ToolCallRequest(
                        id=block.id,
                        name=block.name,
                        arguments=raw_input if isinstance(raw_input, dict) else {},
                    )
                )

        return Completion(
            text="".join(text_parts),
            tool_calls=tuple(tool_calls),
            usage=Usage(
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
                cache_read_tokens=response.usage.cache_read_input_tokens or 0,
                cache_write_tokens=response.usage.cache_creation_input_tokens or 0,
            ),
            stop_reason=response.stop_reason or "unknown",
            thinking_text="\n".join(thinking_parts),
            thinking_blocks=tuple(thinking_blocks),
        )
