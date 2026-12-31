"""The OpenAI-compatible provider against a local stub speaking Chat Completions JSON."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from runectl.errors import ProviderError
from runectl.providers.base import Message, ToolCallRequest, complete_with_retry
from runectl.providers.compat import CompatProvider
from runectl.providers.cost import CostLedger
from runectl.providers.keys import resolve_key
from runectl.providers.registry import UnknownModelError, resolve
from runectl.sandbox.stub import StubSandbox
from runectl.tools.dispatch import ToolDispatcher
from runectl.tools.results import ImagePart
from runectl.tools.schema import TOOLS


class Stub:
    requests: list[dict[str, Any]]
    replies: list[tuple[int, dict[str, Any]]]


def _reply(finish: str, message: dict[str, Any], usage: bool = True) -> tuple[int, dict[str, Any]]:
    body: dict[str, Any] = {
        "id": "x", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", **message}}],
    }
    if usage:
        body["usage"] = {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14}
    return 200, body


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> Iterator[Stub]:
    state = Stub()
    state.requests, state.replies = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            assert self.path == "/v1/chat/completions"
            state.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            status, body = state.replies.pop(0)
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("RUNECTL_LOCAL_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield state
    server.shutdown()
    server.server_close()


def _complete(messages: list[Message], tools: Any = TOOLS):  # type: ignore[no-untyped-def]
    provider = CompatProvider(model_id="local/llama3:8b", api_key="local")
    return provider.complete(system="sys", messages=messages, tools=tools, max_tokens=50)


def _call(name: str, arguments: str) -> dict[str, Any]:
    return {"id": "c1", "type": "function", "function": {"name": name, "arguments": arguments}}


def test_tool_call_round_trip(stub: Stub) -> None:
    calls = [_call("run_command", '{"command": "ls"}')]
    stub.replies = [_reply("tool_calls", {"content": None, "tool_calls": calls})]
    image = ImagePart(media_type="image/png", data="aGk=")
    earlier = ToolCallRequest(id="a", name="run_command", arguments={})
    history = [
        Message(role="user", content="go"),
        Message(role="assistant", tool_calls=(earlier,)),
        Message(role="tool", tool_call_id="a", content="out", images=(image,)),
    ]
    completion = _complete(history)
    expected = ToolCallRequest(id="c1", name="run_command", arguments={"command": "ls"})
    assert completion.tool_calls == (expected,)
    assert (completion.usage.input_tokens, completion.usage.output_tokens) == (11, 3)
    sent = stub.requests[0]
    assert sent["model"] == "llama3:8b" and sent["max_tokens"] == 50
    assert [m["role"] for m in sent["messages"]] == ["system", "user", "assistant", "tool", "user"]
    assert sent["messages"][-1]["content"][1]["image_url"]["url"] == "data:image/png;base64,aGk="


def test_malformed_arguments_are_rejected_by_dispatch(stub: Stub) -> None:
    stub.replies = [_reply("tool_calls", {"content": "", "tool_calls": [_call("run_command", "{oops")]})]
    [call] = _complete([Message(role="user", content="go")]).tool_calls
    result = ToolDispatcher(StubSandbox()).dispatch(call.name, call.arguments)
    assert result.kind == "blocked" and "not a valid JSON" in result.stderr


def test_missing_usage_cut_off_and_no_tools(stub: Stub) -> None:
    stub.replies = [_reply("length", {"content": "partial"}, usage=False)]
    completion = _complete([Message(role="user", content="go")], tools=())
    assert completion.stop_reason == "max_tokens" and completion.text == "partial"
    assert completion.usage.input_tokens == 0
    assert "tools" not in stub.requests[0]


def test_rejected_image_is_retried_without_it(stub: Stub) -> None:
    stub.replies = [(400, {"error": {"message": "no vision"}}), _reply("stop", {"content": "ok"})]
    image = ImagePart(media_type="image/png", data="aGk=")
    assert _complete([Message(role="tool", tool_call_id="a", content="t", images=(image,))]).text == "ok"
    assert "image_url" not in json.dumps(stub.requests[1])


def test_connection_refused_names_the_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RUNECTL_LOCAL_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with pytest.raises(ProviderError, match=r"could not connect to http://127.0.0.1:1/v1"):
        _complete([Message(role="user", content="go")])


def test_prefixed_models_resolve_without_a_row() -> None:
    local = resolve("local/llama3:8b")
    routed = resolve("openrouter/vendor/model")
    assert (local.provider, local.price_in) == ("local", 0.0)
    assert routed.provider == "openrouter"
    assert resolve_key("local")
    with pytest.raises(UnknownModelError):
        resolve("local/")


def test_the_price_in_a_reply_counts_against_the_cost_limit(stub: Stub) -> None:
    status, body = _reply("stop", {"content": "hi"})
    body["usage"]["cost"] = 0.25
    stub.replies = [(status, body)]
    ledger = CostLedger()
    complete_with_retry(
        CompatProvider(model_id="local/m", api_key="x"), resolve("openrouter/vendor/m"), ledger,
        system="s", messages=[Message(role="user", content="q")], tools=(), max_tokens=5,
    )
    assert ledger.total_usd == 0.25
