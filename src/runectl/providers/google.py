"""Google (Gemini) adapter.

`include_thoughts=True` is needed to get thought summaries. Each thought part and its
`thought_signature` are replayed unchanged.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Sequence

import httpx
import httpx2
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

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
from runectl.tools.schema import ToolSchema, to_google

_THINKING_LEVEL_MAP: dict[ThinkingLevel, types.ThinkingLevel] = {
    "low": types.ThinkingLevel.LOW,
    "medium": types.ThinkingLevel.MEDIUM,
    "high": types.ThinkingLevel.HIGH,
}


def _is_transient(exc: genai_errors.APIError) -> bool:
    if isinstance(exc, genai_errors.ServerError):
        return True
    return isinstance(exc, genai_errors.ClientError) and exc.code == 429


_RETRY_DELAY_RE = re.compile(r"'retryDelay':\s*'(\d+(?:\.\d+)?)s'|retry in (\d+(?:\.\d+)?)s")


# google-genai lets transport failures propagate as raw httpx errors; retry them too.
_TRANSPORT_ERRORS: tuple[type[Exception], ...] = (
    httpx.TimeoutException,
    httpx.TransportError,
    httpx2.TimeoutException,
    httpx2.TransportError,
)


def _retry_after(exc: Exception) -> float | None:
    """Gemini's stated wait from a 429, read from the error text; None falls back to backoff."""
    match = _RETRY_DELAY_RE.search(str(exc))
    if match is None:
        return None
    return float(match.group(1) or match.group(2))


def _thought_part_to_dict(part: types.Part) -> dict[str, object]:
    """A thought ``Part`` as a JSON-safe dict: `thought_signature` is raw bytes, so it is base64-encoded."""
    signature = part.thought_signature
    return {
        "thought": True,
        "text": part.text or "",
        "thought_signature_b64": base64.b64encode(signature).decode("ascii") if signature else None,
    }


def _dict_to_thought_part(data: dict[str, object]) -> types.Part:
    signature_b64 = data.get("thought_signature_b64")
    signature = base64.b64decode(str(signature_b64)) if signature_b64 else None
    return types.Part(thought=True, text=str(data.get("text", "")), thought_signature=signature)


def _to_google_contents(messages: Sequence[Message]) -> list[types.Content]:
    out: list[types.Content] = []
    for message in messages:
        if message.role == "system":
            continue
        if message.role == "user":
            pictures = [
                types.Part.from_bytes(data=base64.b64decode(i.data), mime_type=i.media_type)
                for i in message.images
            ]
            out.append(
                types.Content(role="user", parts=[types.Part(text=message.content), *pictures])
            )
        elif message.role == "assistant":
            # Skip a wholly empty assistant turn: parts=[] is a 400.
            if not message.content and not message.tool_calls and not message.thinking_blocks:
                continue
            parts: list[types.Part] = []
            # Thought parts are replayed first, ahead of text and function calls.
            parts.extend(_dict_to_thought_part(d) for d in message.thinking_blocks)
            if message.content:
                parts.append(types.Part(text=message.content))
            for call in message.tool_calls:
                parts.append(
                    types.Part(
                        function_call=types.FunctionCall(
                            id=call.id, name=call.name, args=call.arguments
                        ),
                        # Gemini rejects a function call replayed without its thought_signature.
                        thought_signature=(
                            base64.b64decode(call.provider_signature)
                            if call.provider_signature
                            else None
                        ),
                    )
                )
            out.append(types.Content(role="model", parts=parts))
        elif message.role == "tool":
            out.append(
                types.Content(
                    role="user",
                    parts=[
                        types.Part(
                            function_response=types.FunctionResponse(
                                id=message.tool_call_id,
                                name=message.tool_name or "",
                                response={"output": message.content},
                                parts=[
                                    types.FunctionResponsePart.from_bytes(
                                        data=base64.b64decode(i.data), mime_type=i.media_type
                                    )
                                    for i in message.images
                                ]
                                or None,
                            )
                        )
                    ],
                )
            )
    return out


def _function_declarations(tools: Sequence[ToolSchema]) -> list[types.FunctionDeclaration]:
    return [
        types.FunctionDeclaration(
            name=raw["name"],
            description=raw["description"],
            parameters_json_schema=raw["parameters"],
        )
        for raw in to_google(tools)
    ]


def _usage(usage: types.GenerateContentResponseUsageMetadata | None) -> Usage:
    """Split cached and thinking tokens out of the Gemini usage counts.

    `prompt_token_count` includes cached tokens, and `thoughts_token_count` is billed as output but
    not included in `candidates_token_count`.
    """
    if usage is None:
        return Usage(input_tokens=0, output_tokens=0)
    cached = usage.cached_content_token_count or 0
    prompt_tokens = usage.prompt_token_count or 0
    return Usage(
        # max(): a negative count would silently credit the ledger.
        input_tokens=max(prompt_tokens - cached, 0),
        output_tokens=(usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0),
        cache_read_tokens=cached,
    )


class GoogleProvider:
    def __init__(self, *, model_id: str, api_key: str, client: genai.Client | None = None) -> None:
        self._model_id = model_id
        # The SDK has no request timeout by default.
        self._client = client or genai.Client(
            api_key=api_key, http_options=types.HttpOptions(timeout=120_000)
        )

    def complete(
        self,
        *,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema],
        max_tokens: int,
        thinking: ThinkingLevel = "off",
    ) -> Completion:
        thinking_config = None
        if thinking != "off":
            level = _THINKING_LEVEL_MAP.get(thinking)
            if level is not None:
                thinking_config = types.ThinkingConfig(include_thoughts=True, thinking_level=level)
        config = types.GenerateContentConfig(
            system_instruction=system,
            max_output_tokens=max_tokens,
            tools=[types.Tool(function_declarations=_function_declarations(tools))],
            thinking_config=thinking_config,
        )
        try:
            response = self._client.models.generate_content(
                model=self._model_id,
                contents=_to_google_contents(messages),
                config=config,
            )
        except _TRANSPORT_ERRORS as exc:
            raise transient_or_billing("Google", exc, _retry_after(exc)) from exc
        except genai_errors.APIError as exc:
            if _is_transient(exc):
                raise transient_or_billing("Google", exc, _retry_after(exc)) from exc
            # A bad Gemini key is a 400 API_KEY_INVALID, not a 401/403, so the text is matched too.
            text = str(exc).lower()
            if isinstance(exc, genai_errors.ClientError) and (
                exc.code in (401, 403)
                or "api key not valid" in text
                or "api_key_invalid" in text
            ):
                raise auth_error("Google", exc) from exc
            # Any other API error becomes a ProviderError.
            raise api_error("Google", exc) from exc

        text_parts: list[str] = []
        thinking_parts: list[str] = []
        thinking_blocks: list[dict[str, object]] = []
        tool_calls: list[ToolCallRequest] = []
        candidates = response.candidates or []
        parts = candidates[0].content.parts if candidates and candidates[0].content else None
        for part in parts or []:
            if part.thought:
                # A thought part's text is a summary, not part of the reply.
                if part.text:
                    thinking_parts.append(part.text)
                thinking_blocks.append(_thought_part_to_dict(part))
            elif part.text:
                text_parts.append(part.text)
            if part.function_call is not None:
                call = part.function_call
                tool_calls.append(
                    ToolCallRequest(
                        id=call.id or "",
                        name=call.name or "",
                        arguments=dict(call.args or {}),
                        # Required back on the next turn.
                        provider_signature=(
                            base64.b64encode(part.thought_signature).decode("ascii")
                            if part.thought_signature
                            else None
                        ),
                    )
                )

        usage = response.usage_metadata
        finish_reason = candidates[0].finish_reason if candidates else None

        return Completion(
            text="".join(text_parts),
            tool_calls=tuple(tool_calls),
            usage=_usage(usage),
            stop_reason=finish_reason.name if finish_reason is not None else "unknown",
            thinking_text="\n".join(thinking_parts),
            thinking_blocks=tuple(thinking_blocks),
        )
