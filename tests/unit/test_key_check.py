"""`runectl keys check` and `providers.key_check` — no network, no keyring."""

from __future__ import annotations

import httpx
import pytest
from typer.testing import CliRunner

from runectl.cli import keys_cmd
from runectl.errors import UsageError
from runectl.providers import key_check
from runectl.providers.key_check import KeyCheck, check_key

SECRET = "sk-test-SECRET-0123456789"
runner = CliRunner()


def _request() -> httpx.Request:
    return httpx.Request("GET", "https://example.invalid/v1/models")


def _response(status: int) -> httpx.Response:
    return httpx.Response(status, request=_request())


# --- anthropic / openai -----------------------------------------------------


def _sdk_cases(module_name: str) -> dict[str, BaseException | None]:
    sdk = __import__(module_name)
    return {
        "valid": None,
        "rejected": sdk.AuthenticationError(f"bad key {SECRET}", response=_response(401), body=None),
        "forbidden": sdk.PermissionDeniedError("nope", response=_response(403), body=None),
        "connection": sdk.APIConnectionError(request=_request()),
        "timeout": sdk.APITimeoutError(request=_request()),
        "server": sdk.InternalServerError("boom", response=_response(500), body=None),
    }


_EXPECTED = {
    "valid": ("valid", ""),
    "rejected": ("rejected", "authentication failed"),
    "forbidden": ("rejected", "authentication failed"),
    "connection": ("unreachable", "connection error"),
    "timeout": ("unreachable", "timeout"),
    "server": ("unreachable", "HTTP 500"),
}


@pytest.mark.parametrize("module_name", ["anthropic", "openai"])
@pytest.mark.parametrize("case", list(_EXPECTED))
def test_sdk_check_maps_outcomes(
    monkeypatch: pytest.MonkeyPatch, module_name: str, case: str
) -> None:
    sdk = __import__(module_name)
    error = _sdk_cases(module_name)[case]
    seen: dict[str, object] = {}

    class FakeModels:
        def list(self, **kwargs: object) -> list[object]:
            seen["list_kwargs"] = kwargs
            if error is not None:
                raise error
            return []

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            seen["init"] = kwargs
            self.models = FakeModels()

    monkeypatch.setattr(sdk, "Anthropic" if module_name == "anthropic" else "OpenAI", FakeClient)
    result = check_key(module_name, SECRET)  # type: ignore[arg-type]

    assert (result.kind, result.detail) == _EXPECTED[case]
    assert result.ok is (case == "valid")
    assert SECRET not in repr(result)
    init = seen["init"]
    assert isinstance(init, dict)
    assert init["max_retries"] == 0
    assert init["timeout"] == 10.0


# --- google -----------------------------------------------------------------


def _google_error(code: int, message: str) -> BaseException:
    from google.genai import errors

    payload = {"error": {"code": code, "message": message, "status": "X"}}
    cls = errors.ServerError if code >= 500 else errors.ClientError
    return cls(code, payload, None)


@pytest.mark.parametrize(
    ("error", "kind", "detail"),
    [
        (None, "valid", ""),
        (_google_error(400, f"API key not valid {SECRET}"), "rejected", "API key not valid"),
        (_google_error(403, "denied"), "rejected", "API key not valid"),
        (_google_error(503, "down"), "unreachable", "HTTP 503"),
        (httpx.ConnectError("refused"), "unreachable", "connection error"),
        (httpx.ReadTimeout("slow"), "unreachable", "timeout"),
    ],
)
def test_google_check_maps_outcomes(
    monkeypatch: pytest.MonkeyPatch, error: BaseException | None, kind: str, detail: str
) -> None:
    from google import genai

    seen: dict[str, object] = {}

    class FakeModels:
        def list(self, **kwargs: object) -> object:
            seen["list_kwargs"] = kwargs
            if error is not None:
                raise error
            return iter([])

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            seen["init"] = kwargs
            self.models = FakeModels()

    monkeypatch.setattr(genai, "Client", FakeClient)
    result = check_key("google", SECRET)

    assert (result.kind, result.detail) == (kind, detail)
    assert SECRET not in repr(result)
    init = seen["init"]
    assert isinstance(init, dict)
    assert init["http_options"].timeout == 10_000
    assert init["http_options"].retry_options.attempts == 1


def test_unexpected_exception_is_scrubbed(monkeypatch: pytest.MonkeyPatch) -> None:
    import anthropic

    class Boom:
        def __init__(self, **_: object) -> None:
            raise RuntimeError(SECRET)

    monkeypatch.setattr(anthropic, "Anthropic", Boom)
    result = check_key("anthropic", SECRET)
    assert result.kind == "unreachable"
    assert SECRET not in result.detail


# --- CLI --------------------------------------------------------------------


def _patch_cli(
    monkeypatch: pytest.MonkeyPatch, keys: dict[str, str], results: dict[str, str]
) -> None:
    def fake_resolve(provider: str, **_: object) -> str:
        if provider not in keys:
            raise UsageError("no API key found")
        return keys[provider]

    def fake_check(provider: str, api_key: str) -> KeyCheck:
        kind = results[provider]
        detail = {"valid": "", "rejected": "API key not valid", "unreachable": "timeout"}[kind]
        return KeyCheck(provider, kind == "valid", detail, kind)  # type: ignore[arg-type]

    monkeypatch.setattr(keys_cmd, "resolve_key", fake_resolve)
    monkeypatch.setattr(keys_cmd, "check_key", fake_check)


def _run(args: list[str]) -> tuple[int, str]:
    result = runner.invoke(keys_cmd.app, ["check", *args])
    return result.exit_code, result.output


def test_cli_all_valid_skips_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_cli(monkeypatch, {"openai": SECRET}, {"openai": "valid"})
    code, out = _run([])
    assert code == 0
    assert out.splitlines() == [
        "anthropic: not set",
        "openai: valid",
        "google: not set",
        "openrouter: not set",
    ]
    assert SECRET not in out


def test_cli_rejected_exits_6_even_with_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_cli(
        monkeypatch,
        {"openai": SECRET, "google": SECRET},
        {"openai": "unreachable", "google": "rejected"},
    )
    code, out = _run([])
    assert code == 6
    assert "openai: unreachable (timeout)" in out
    assert "google: rejected (API key not valid)" in out
    assert SECRET not in out


def test_cli_unreachable_exits_5(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_cli(monkeypatch, {"openai": SECRET}, {"openai": "unreachable"})
    code, out = _run(["openai"])
    assert code == 5
    assert out.strip() == "openai: unreachable (timeout)"


def test_cli_named_provider_without_key_exits_6(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_cli(monkeypatch, {}, {})
    code, out = _run(["anthropic"])
    assert code == 6
    assert out.strip() == "anthropic: not set"


def test_cli_unknown_provider_is_a_usage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_cli(monkeypatch, {}, {})
    code, _ = _run(["nope"])
    assert code != 0


def test_module_does_not_import_sdks_at_load() -> None:
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(key_check))
    top = {n.names[0].name.split(".")[0] for n in tree.body if isinstance(n, ast.Import)}
    top |= {n.module.split(".")[0] for n in tree.body if isinstance(n, ast.ImportFrom) and n.module}
    assert not top & {"anthropic", "openai", "google", "httpx", "httpx2"}
