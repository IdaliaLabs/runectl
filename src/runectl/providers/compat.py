"""Provider for OpenAI-compatible Chat Completions endpoints: Ollama, LM Studio, vLLM, OpenRouter."""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from typing import Any, cast

import openai

from runectl.errors import ProviderError
from runectl.providers.base import (
    Completion,
    Message,
    ToolCallRequest,
    TransientProviderError,
    Usage,
    api_error,
    auth_error,
    transient_or_billing,
)
from runectl.providers.registry import ProviderName, ThinkingLevel
from runectl.tools.dispatch import INVALID_ARGUMENTS
from runectl.tools.schema import ToolSchema, to_openai

_LOCAL_URL = "http://localhost:11434/v1"
_OPENROUTER_URL = "https://openrouter.ai/api/v1"
_STOP_REASONS = {"length": "max_tokens", "content_filter": "refusal"}


def base_url(provider: ProviderName) -> str:
    if provider == "openrouter":
        return _OPENROUTER_URL
    return os.environ.get("RUNECTL_LOCAL_URL") or _LOCAL_URL


def _to_chat_messages(
    system: str, messages: Sequence[Message], *, send_images: bool = True
) -> list[dict[str, Any]]:
    """Tool messages are text only here, so their pictures follow in a user message,
    after the last tool message of the turn so that the results stay adjacent."""
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    pictures: list[dict[str, Any]] = []

    def flush() -> None:
        if pictures:
            intro = {"type": "text", "text": "Image from the tool result above:"}
            out.append({"role": "user", "content": [intro, *pictures]})
            pictures.clear()

    for message in messages:
        if message.role == "system":
            continue
        if message.role == "tool":
            content = message.content
            if message.images and send_images:
                pictures.extend(
                    {"type": "image_url", "image_url": {"url": i.data_uri}} for i in message.images
                )
            elif message.images:
                content += "\n[the server rejected the image; this model cannot see it]"
            out.append({"role": "tool", "tool_call_id": message.tool_call_id, "content": content})
            continue
        flush()
        if message.role == "user":
            parts = [{"type": "image_url", "image_url": {"url": i.data_uri}} for i in message.images]
            text = {"type": "text", "text": message.content}
            out.append({"role": "user", "content": [text, *parts] if parts else message.content})
            continue
        if not message.content and not message.tool_calls:
            continue
        turn: dict[str, Any] = {"role": "assistant", "content": message.content}
        if message.tool_calls:
            turn["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
                }
                for call in message.tool_calls
            ]
        out.append(turn)
    flush()
    return out


def _arguments(raw: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        parsed = None
    return parsed if isinstance(parsed, dict) else {INVALID_ARGUMENTS: (raw or "")[:500]}


class CompatProvider:
    def __init__(self, *, model_id: str, api_key: str, client: openai.OpenAI | None = None) -> None:
        prefix, _, self._model = model_id.partition("/")
        self._name = "OpenRouter" if prefix == "openrouter" else "Local"
        self._url = base_url("openrouter" if prefix == "openrouter" else "local")
        self._client = client or openai.OpenAI(api_key=api_key, base_url=self._url, max_retries=0)

    def complete(
        self,
        *,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema],
        max_tokens: int,
        thinking: ThinkingLevel = "off",
    ) -> Completion:
        request: dict[str, Any] = {"model": self._model, "max_tokens": max_tokens}
        if tools:
            request["tools"] = to_openai(tools)
        request["messages"] = _to_chat_messages(system, messages)
        try:
            try:
                response = self._create(request)
            except (openai.BadRequestError, openai.NotFoundError):
                if not any(m.images for m in messages):
                    raise
                # Whether an arbitrary model takes images is unknown until it refuses one.
                request["messages"] = _to_chat_messages(system, messages, send_images=False)
                response = self._create(request)
        except openai.APITimeoutError as exc:
            raise TransientProviderError(f"{self._url}: request timed out") from exc
        except openai.APIConnectionError as exc:
            if type(exc.__cause__).__name__ == "ConnectError":
                raise ProviderError(
                    f"could not connect to {self._url} (is the server running?)"
                ) from exc
            raise TransientProviderError(f"{self._url}: {exc}") from exc
        except (openai.RateLimitError, openai.InternalServerError) as exc:
            raise transient_or_billing(self._name, exc) from exc
        except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
            raise auth_error(self._name, exc) from exc
        except openai.APIError as exc:
            raise api_error(self._name, exc) from exc

        # OpenRouter can answer 200 with an error body and no choices.
        if not response.choices:
            raise ProviderError(f"{self._url} returned no choices: {str(response)[:300]}")
        choice = response.choices[0]
        tool_calls = tuple(
            ToolCallRequest(
                id=call.id or f"call_{len(messages)}_{n}",
                name=call.function.name or "",
                arguments=_arguments(call.function.arguments),
            )
            for n, call in enumerate(choice.message.tool_calls or [])
            if call.type != "custom"
        )
        usage = response.usage
        details = usage.prompt_tokens_details if usage else None
        cached = (details.cached_tokens if details else 0) or 0
        return Completion(
            text=choice.message.content or "",
            tool_calls=tool_calls,
            usage=Usage(
                input_tokens=max((usage.prompt_tokens or 0) - cached, 0) if usage else 0,
                output_tokens=(usage.completion_tokens or 0) if usage else 0,
                cache_read_tokens=cached,
                # OpenRouter adds the price of the call to every reply.
                cost_usd=getattr(usage, "cost", None),
            ),
            stop_reason=_STOP_REASONS.get(choice.finish_reason or "", choice.finish_reason or "unknown"),
        )

    def _create(self, request: dict[str, Any]) -> Any:
        return self._client.chat.completions.create(**cast(Any, request))
