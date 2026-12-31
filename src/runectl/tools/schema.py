"""The six tools, defined once; wire formats are derived per provider (D7).

Carried from the predecessor tool's proven minimal surface:
``run_command`` is the workhorse, ``run_gdb`` is batch-only so it can never
hang the loop, ``write_file`` + ``run_command`` is the
exploit-script pattern, ``search_flag`` and ``submit_flag`` close the loop.
``view_image`` exists because the shell cannot show the model a picture. Another
tool is added only if a category demonstrably can't be served by shell (D7).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict


class ToolSchema(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    description: str
    parameters: dict[str, Any]  # a JSON-schema object: {"type","properties","required"}


TOOLS: tuple[ToolSchema, ...] = (
    ToolSchema(
        name="run_command",
        description="Run a bash command in the sandbox at /ctf/. The workhorse tool.",
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Bash command to run"},
                "reasoning": {"type": "string", "description": "Why you're running this"},
                "long_running": {
                    "type": "boolean",
                    "description": (
                        "True for slow work (hashcat, sqlmap, factoring, angr, brute force): "
                        "raises the time limit from 30 seconds to 10 minutes"
                    ),
                },
            },
            "required": ["command"],
        },
    ),
    ToolSchema(
        name="run_gdb",
        description="Run GDB in batch mode on a binary. Never hangs — no interactive sessions.",
        parameters={
            "type": "object",
            "properties": {
                "binary_path": {"type": "string", "description": "Path like /ctf/vuln"},
                "gdb_commands": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "GDB commands to run in sequence, batch mode",
                },
            },
            "required": ["binary_path", "gdb_commands"],
        },
    ),
    ToolSchema(
        name="write_file",
        description=(
            "Write a file directly to /ctf/ in the sandbox. Use for exploit scripts, "
            "solvers, payloads, config files. Immediately available to run_command."
        ),
        parameters={
            "type": "object",
            "properties": {
                "filename": {
                    "type": "string",
                    "description": "Filename relative to /ctf/, e.g. exploit.py. No path traversal.",
                },
                "content": {"type": "string", "description": "Complete file content as a UTF-8 string"},
                "reasoning": {"type": "string", "description": "What this file does and why"},
            },
            "required": ["filename", "content"],
        },
    ),
    ToolSchema(
        name="view_image",
        description=(
            "Look at a picture file in /ctf/. Use it when the answer may be visible rather than "
            "in the bytes: screenshots, photos, QR codes, spectrograms, extracted stego layers, "
            "rendered pages or plots. Large images are downscaled, so pass region to read small "
            "details at full resolution."
        ),
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Image path relative to /ctf/, e.g. out/layer.png. No path traversal.",
                },
                "region": {
                    "type": "string",
                    "description": "Optional crop as x,y,w,h in pixels of the original image",
                },
            },
            "required": ["path"],
        },
    ),
    ToolSchema(
        name="search_flag",
        description="Recursively search /ctf/ for flag-shaped strings.",
        parameters={
            "type": "object",
            "properties": {
                "flag_pattern": {
                    "type": "string",
                    "description": "Regex or fixed prefix like picoCTF{",
                },
            },
            "required": ["flag_pattern"],
        },
    ),
    ToolSchema(
        name="submit_flag",
        description=(
            "Submit the flag once you can point to exactly where you observed it. "
            "Never guess — an unsupported guess is worse than no flag. The flag must "
            "appear in output some command produced, not in output you printed it into. "
            "When the flag is a value you compute inside a wrapper the challenge already "
            "states, print the computed value on its own and cite that observation — do "
            "not paste the wrapper and value into a command to make the whole string "
            "appear, which reads as you echoing your own answer."
        ),
        parameters={
            "type": "object",
            "properties": {
                "flag": {"type": "string", "description": "The flag value, exactly as observed"},
                "how_found": {"type": "string", "description": "How you found it"},
                "provenance": {
                    "type": "string",
                    "description": (
                        "The seq number from the [observation seq=N] header of the tool "
                        "result where this flag appeared, e.g. 42. It is re-read and "
                        "re-run to verify the flag; a flag you cannot cite is rejected."
                    ),
                },
            },
            "required": ["flag", "how_found", "provenance"],
        },
    ),
)


def to_openai(tools: Sequence[ToolSchema] = TOOLS) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            },
        }
        for tool in tools
    ]


def to_openai_responses(tools: Sequence[ToolSchema] = TOOLS) -> list[dict[str, Any]]:
    """Function tools for the Responses API — flat, unlike Chat Completions' nested
    `{"type":"function","function":{...}}`."""
    return [
        {
            "type": "function",
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        }
        for tool in tools
    ]


def to_anthropic(tools: Sequence[ToolSchema] = TOOLS) -> list[dict[str, Any]]:
    return [
        {"name": tool.name, "description": tool.description, "input_schema": tool.parameters}
        for tool in tools
    ]


def to_google(tools: Sequence[ToolSchema] = TOOLS) -> list[dict[str, Any]]:
    return [
        {"name": tool.name, "description": tool.description, "parameters": tool.parameters}
        for tool in tools
    ]
