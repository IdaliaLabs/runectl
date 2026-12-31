"""Confirm a provider accepts an API key without spending anything.

Each check is one model-listing request: authenticated, free, and the cheapest
call every SDK offers. Timeout is 10 seconds and retries are disabled so a
failure reports promptly. The key is passed only to the SDK client; no message
built here includes it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from runectl.providers.registry import ProviderName

TIMEOUT_SECONDS = 10.0

CheckKind = Literal["valid", "rejected", "unreachable"]


@dataclass(frozen=True)
class KeyCheck:
    provider: ProviderName
    ok: bool
    detail: str
    kind: CheckKind


def _valid(provider: ProviderName) -> KeyCheck:
    return KeyCheck(provider, True, "", "valid")


def _rejected(provider: ProviderName, reason: str) -> KeyCheck:
    return KeyCheck(provider, False, reason, "rejected")


def _unreachable(provider: ProviderName, reason: str) -> KeyCheck:
    return KeyCheck(provider, False, reason, "unreachable")


def _scrub(text: str, api_key: str) -> str:
    return " ".join(text.replace(api_key, "***").split())[:120]


def _check_anthropic(api_key: str) -> KeyCheck:
    import anthropic

    client = anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT_SECONDS, max_retries=0)
    try:
        client.models.list(limit=1)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        return _rejected("anthropic", "authentication failed")
    except anthropic.APITimeoutError:
        return _unreachable("anthropic", "timeout")
    except anthropic.APIConnectionError:
        return _unreachable("anthropic", "connection error")
    except anthropic.APIStatusError as exc:
        return _unreachable("anthropic", f"HTTP {exc.status_code}")
    return _valid("anthropic")


def _check_openai(api_key: str, provider: ProviderName = "openai") -> KeyCheck:
    import openai

    from runectl.providers.compat import base_url

    client = openai.OpenAI(
        api_key=api_key,
        base_url=None if provider == "openai" else base_url(provider),
        timeout=TIMEOUT_SECONDS,
        max_retries=0,
    )
    try:
        if provider == "openrouter":
            client.get("/key", cast_to=object)  # its model list is public and proves nothing
        else:
            client.models.list()
    except (openai.AuthenticationError, openai.PermissionDeniedError):
        return _rejected(provider, "authentication failed")
    except openai.APITimeoutError:
        return _unreachable(provider, "timeout")
    except openai.APIConnectionError:
        return _unreachable(provider, "connection error")
    except openai.APIStatusError as exc:
        return _unreachable(provider, f"HTTP {exc.status_code}")
    return _valid(provider)


def _check_google(api_key: str) -> KeyCheck:
    import httpx
    import httpx2
    from google import genai
    from google.genai import errors as genai_errors
    from google.genai import types

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=int(TIMEOUT_SECONDS * 1000),
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )
    try:
        # The pager issues the first page request on creation; one item is enough.
        next(iter(client.models.list(config=types.ListModelsConfig(page_size=1))), None)
    except (httpx.TimeoutException, httpx2.TimeoutException):
        return _unreachable("google", "timeout")
    except (httpx.TransportError, httpx2.TransportError):
        return _unreachable("google", "connection error")
    except genai_errors.APIError as exc:
        text = str(exc).lower()
        if exc.code in (401, 403) or "api key not valid" in text or "api_key_invalid" in text:
            return _rejected("google", "API key not valid")
        return _unreachable("google", f"HTTP {exc.code}")
    return _valid("google")


def check_key(provider: ProviderName, api_key: str) -> KeyCheck:
    """Never raises for provider-side or network failures; the key never appears in the result."""
    try:
        if provider == "anthropic":
            return _check_anthropic(api_key)
        if provider != "google":
            return _check_openai(api_key, provider)
        return _check_google(api_key)
    except Exception as exc:  # noqa: BLE001 - last resort; message is scrubbed of the key
        return _unreachable(provider, _scrub(type(exc).__name__, api_key))
