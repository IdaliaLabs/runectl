"""view_image: dispatch, adapter wire shapes, trace storage, replay and compaction."""

from __future__ import annotations

import base64
from pathlib import Path

from runectl.loop.context import ContextBuilder
from runectl.providers.anthropic import _to_anthropic_messages
from runectl.providers.base import Message
from runectl.providers.google import _to_google_contents
from runectl.providers.openai import _to_responses_input
from runectl.providers.replay import request_hash
from runectl.sandbox.base import ExecResult
from runectl.sandbox.replay import ReplaySandbox, exec_results_from_trace
from runectl.sandbox.stub import ok
from runectl.tools.dispatch import ToolDispatcher, image_exec_output
from runectl.tools.results import ImagePart
from runectl.trace.events import ToolResultEvent
from runectl.trace.reader import TraceReader
from runectl.trace.writer import TraceWriter

# Base64 text that the writer's key redaction would match if stored as it is.
IMAGE = ImagePart(media_type="image/png", data="AIza" + "A" * 20_000)


class OneResult(ReplaySandbox):
    def __init__(self, result: ExecResult) -> None:
        super().__init__([result])


def _dispatch(arguments: dict[str, str], **kwargs: bool):  # type: ignore[no-untyped-def]
    sandbox = OneResult(ok(image_exec_output("loaded PNG image 4x4", IMAGE) + "\n"))
    return ToolDispatcher(sandbox, **kwargs).dispatch("view_image", arguments)


def test_result_carries_the_image_and_a_short_text() -> None:
    result = _dispatch({"path": "a b'.png", "region": "0, 0, 2, 2"})
    assert result.ok
    assert result.stdout == "loaded PNG image 4x4"
    assert result.image == IMAGE


def test_bad_path_region_and_blind_model_are_blocked() -> None:
    for arguments in ({"path": "/etc/x.png"}, {"path": "../x.png"}, {"path": "x.png", "region": "1;id"}):
        assert _dispatch(arguments).kind == "blocked"
    assert "cannot see images" in _dispatch({"path": "x.png"}, supports_images=False).stderr


def test_adapters_send_the_image_with_the_tool_result() -> None:
    messages = [Message(role="tool", tool_call_id="c", tool_name="view_image", content="t", images=(IMAGE,))]
    anthropic_blocks = _to_anthropic_messages(messages)[0]["content"][0]["content"]
    assert anthropic_blocks[1]["source"]["data"] == IMAGE.data
    assert _to_responses_input(messages)[0]["output"][1]["image_url"] == IMAGE.data_uri
    response = _to_google_contents(messages)[0].parts[0].function_response  # type: ignore[index]
    assert response is not None and response.parts is not None
    blob = response.parts[0].inline_data
    assert blob is not None and blob.data == base64.b64decode(IMAGE.data)


def test_trace_spills_the_image_and_replay_rebuilds_it(tmp_path: Path) -> None:
    trace, artifacts = tmp_path / "trace.jsonl", tmp_path / "artifacts"
    with TraceWriter(trace, "r", artifacts) as writer:
        event = writer.emit(
            ToolResultEvent(
                step=1, tool="view_image", ok=True, kind="output", stdout="loaded PNG image 4x4",
                stderr="", exit_code=0, duration_s=0.1, truncated=False, image=IMAGE,
            )
        )
    assert trace.stat().st_size < 1_000
    event.payload()  # valid without the artifacts directory, as in live rendering
    [read] = list(TraceReader(trace, artifacts))
    payload = read.payload()
    assert isinstance(payload, ToolResultEvent) and payload.image == IMAGE
    replayed = ReplaySandbox(exec_results_from_trace(trace, artifacts))
    result = ToolDispatcher(replayed).dispatch("view_image", {"path": "x.png"})
    assert result.image == IMAGE and result.stdout == "loaded PNG image 4x4"


def test_hash_covers_images_and_compaction_drops_them() -> None:
    plain = Message(role="tool", tool_call_id="c", content="t")
    seen = plain.model_copy(update={"images": (IMAGE,)})
    assert request_hash("s", [plain], (), 1) != request_hash("s", [seen], (), 1)

    rendered: list[str] = []
    context = ContextBuilder(max_chars=10, llm_summarize=lambda text: rendered.append(text) or "sum")
    head = Message(role="user", content="challenge")
    out = context.maybe_compact([head, seen, Message(role="user", content="x" * 50)])
    assert "viewed 1 image" in rendered[0] and IMAGE.data not in rendered[0]
    assert not any(m.images for m in out)
