"""OpenAI adapter on the Responses API, which allows function tools with reasoning on all models.

Requests use `store=false`, so reasoning items are replayed from `thinking_blocks`. "off" is sent
as `effort:"none"`; `reasoning.summary` is dropped if the organization is unverified.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, cast

import openai

from runectl.providers.base import (
    Completion,
    Message,
    ToolCallRequest,
    Usage,
    api_error,
    auth_error,
    transient_or_billing,
)
from runectl.providers.registry import MIN_REAL_THINKING_LEVEL, ThinkingLevel
from runectl.tools.schema import ToolSchema, to_openai_responses

_TRANSIENT_ERRORS: tuple[type[Exception], ...] = (
    openai.RateLimitError,
    openai.APIConnectionError,
    openai.APITimeoutError,
    openai.InternalServerError,
)


# Output-only fields of a reasoning item that the API rejects on input.
_REASONING_OUTPUT_ONLY = frozenset({"status"})


def _reasoning_for_input(block: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in block.items() if k not in _REASONING_OUTPUT_ONLY and v is not None}


def _with_images(message: Message) -> str | list[dict[str, str]]:
    if not message.images:
        return message.content
    return [
        {"type": "input_text", "text": message.content},
        *({"type": "input_image", "image_url": i.data_uri} for i in message.images),
    ]


def _to_responses_input(messages: Sequence[Message]) -> list[dict[str, Any]]:
    """Canonical messages as Responses `input` items (system goes to `instructions`).

    An assistant turn replays reasoning, then text, then function calls, the order the API requires.
    """
    items: list[dict[str, Any]] = []
    for message in messages:
        if message.role == "system":
            continue
        if message.role == "user":
            items.append({"role": "user", "content": _with_images(message)})
        elif message.role == "assistant":
            items.extend(_reasoning_for_input(block) for block in message.thinking_blocks)
            if message.content:
                items.append({"role": "assistant", "content": message.content})
            for call in message.tool_calls:
                items.append(
                    {
                        "type": "function_call",
                        "call_id": call.id,
                        "name": call.name,
                        "arguments": json.dumps(call.arguments),
                    }
                )
        elif message.role == "tool":
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": message.tool_call_id,
                    "output": _with_images(message),
                }
            )
    return items


def _usage(usage: Any) -> Usage:
    """Split Responses usage into cached and uncached input. `output_tokens` already includes reasoning."""
    if usage is None:
        return Usage(input_tokens=0, output_tokens=0)
    details = getattr(usage, "input_tokens_details", None)
    cached = getattr(details, "cached_tokens", 0) or 0
    cache_write = getattr(details, "cache_write_tokens", 0) or 0
    input_tokens = usage.input_tokens or 0
    return Usage(
        # max(): defensive against more cached than total, which would credit the ledger.
        input_tokens=max(input_tokens - cached, 0),
        output_tokens=usage.output_tokens or 0,
        cache_read_tokens=cached,
        cache_write_tokens=cache_write,
    )


def _is_summary_unverified(exc: openai.APIError) -> bool:
    """A 400 that means the org is not verified for reasoning summaries — the one
    case where dropping `reasoning.summary` and retrying is the right move."""
    text = str(exc).lower()
    return "summary" in text and ("verif" in text or "not supported" in text or "unsupported" in text)


def _stop_reason(response: Any) -> str:
    """`status` alone says "incomplete" for both a cut-off reply and a filtered one."""
    details = getattr(response, "incomplete_details", None)
    reason = getattr(details, "reason", None)
    if reason == "max_output_tokens":
        return "max_tokens"
    if reason == "content_filter":
        return "refusal"
    return response.status or "unknown"


class OpenAIProvider:
    def __init__(
        self,
        *,
        model_id: str,
        api_key: str,
        client: openai.OpenAI | None = None,
        supports_thinking: bool = False,
        thinking_off_supported: bool = True,
    ) -> None:
        self._model_id = model_id
        # max_retries=0: runectl owns retries; the SDK's own would nest.
        self._client = client or openai.OpenAI(api_key=api_key, max_retries=0)
        self._supports_thinking = supports_thinking
        # Not the same as supports_thinking: the gpt-5 family thinks but refuses "none".
        self._thinking_off_supported = thinking_off_supported

    def _reasoning(self, thinking: ThinkingLevel) -> dict[str, Any] | None:
        if thinking != "off":
            return {"effort": thinking, "summary": "auto"}
        if self._supports_thinking:
            effort = "none" if self._thinking_off_supported else MIN_REAL_THINKING_LEVEL
            return {"effort": effort, "summary": "auto"}
        return None

    def complete(
        self,
        *,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema],
        max_tokens: int,
        thinking: ThinkingLevel = "off",
    ) -> Completion:
        reasoning = self._reasoning(thinking)
        request: dict[str, Any] = {
            "model": self._model_id,
            "instructions": system,
            "input": cast(Any, _to_responses_input(messages)),
            "tools": cast(Any, to_openai_responses(tools)),
            "max_output_tokens": max_tokens,
            "store": False,
        }
        if reasoning is not None:
            request["reasoning"] = reasoning
            request["include"] = ["reasoning.encrypted_content"]

        try:
            response = self._client.responses.create(**request)
        except openai.APIError as first_error:
            # One retry, without the reasoning summary, when the org can't get them.
            if reasoning is not None and _is_summary_unverified(first_error):
                request["reasoning"] = {"effort": reasoning["effort"]}
                try:
                    response = self._client.responses.create(**request)
                except _TRANSIENT_ERRORS as exc:
                    raise transient_or_billing("OpenAI", exc) from exc
                except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
                    raise auth_error("OpenAI", exc) from exc
                except openai.APIError as exc:
                    raise api_error("OpenAI", exc) from exc
            elif isinstance(first_error, _TRANSIENT_ERRORS):
                raise transient_or_billing("OpenAI", first_error) from first_error
            elif isinstance(first_error, openai.AuthenticationError | openai.PermissionDeniedError):
                raise auth_error("OpenAI", first_error) from first_error
            else:
                raise api_error("OpenAI", first_error) from first_error

        text_parts: list[str] = []
        thinking_parts: list[str] = []
        thinking_blocks: list[dict[str, Any]] = []
        tool_calls: list[ToolCallRequest] = []
        for item in response.output:
            kind = getattr(item, "type", None)
            if kind == "message":
                for block in getattr(item, "content", None) or []:
                    if getattr(block, "type", None) == "output_text":
                        text_parts.append(block.text)
            elif kind == "function_call":
                try:
                    arguments = json.loads(item.arguments) if item.arguments else {}
                except json.JSONDecodeError:
                    arguments = {}
                tool_calls.append(
                    ToolCallRequest(id=item.call_id, name=item.name, arguments=arguments)
                )
            elif kind == "reasoning":
                # Replayed verbatim next turn; the summary is the readable reasoning text.
                thinking_blocks.append(item.model_dump())
                for summary in getattr(item, "summary", None) or []:
                    if getattr(summary, "text", None):
                        thinking_parts.append(summary.text)

        return Completion(
            text="".join(text_parts),
            tool_calls=tuple(tool_calls),
            usage=_usage(response.usage),
            stop_reason=_stop_reason(response),
            thinking_text="\n".join(thinking_parts),
            thinking_blocks=tuple(thinking_blocks),
        )
