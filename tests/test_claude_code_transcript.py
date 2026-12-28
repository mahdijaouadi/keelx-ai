"""The Claude Code adapter's conversion of its stream-json output into the
keelx transcript format. A pure function: no `claude` process is started."""

from __future__ import annotations

import json

from keelx.adapters.outbound.claude_code_harness import parse_stream_json
from keelx.domain.transcript import Message, ToolCall, ToolResult, Usage

STREAM = [
    {"type": "system", "subtype": "init", "cwd": "/data/traders/swing"},
    {
        "type": "assistant",
        "message": {
            "content": [
                {"type": "text", "text": "Let me check my notes."},
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "Read",
                    "input": {"file_path": "notes.md"},
                },
            ]
        },
    },
    {"type": "rate_limit_event"},
    {
        "type": "user",
        "message": {
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_1",
                    "content": [{"type": "text", "text": "# Notes"}],
                },
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_2",
                    "content": "denied",
                    "is_error": True,
                },
            ]
        },
    },
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "pong"}]}},
    {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "pong",
        "usage": {
            "input_tokens": 6,
            "output_tokens": 255,
            "cache_creation_input_tokens": 8016,
            "cache_read_input_tokens": 43948,
        },
    },
]


def test_stream_json_becomes_a_keelx_transcript() -> None:
    stdout = "\n".join(json.dumps(e) for e in STREAM) + "\nnot json\n"

    transcript, result = parse_stream_json("Wake input", stdout)

    assert transcript.input == "Wake input"
    assert transcript.events == (
        Message("assistant", "Let me check my notes."),
        ToolCall("toolu_1", "Read", {"file_path": "notes.md"}),
        ToolResult("toolu_1", "# Notes"),
        ToolResult("toolu_2", "denied", is_error=True),
        Message("assistant", "pong"),
    )
    assert transcript.final_reply == "pong"
    assert transcript.usage == Usage(
        input_tokens=6, output_tokens=255, cache_write_tokens=8016, cache_read_tokens=43948
    )
    assert result is not None and result["subtype"] == "success"


def test_a_stream_cut_off_before_its_result_has_no_final_reply() -> None:
    stdout = json.dumps(STREAM[1])

    transcript, result = parse_stream_json("Wake input", stdout)

    assert result is None
    assert transcript.final_reply is None
    assert len(transcript.events) == 2


def test_a_skill_tool_call_names_the_skill_it_loaded() -> None:
    stdout = json.dumps(
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "Skill",
                        "input": {"skill": "breakout-scan"},
                    },
                    {
                        "type": "tool_use",
                        "id": "toolu_2",
                        "name": "Read",
                        "input": {"file_path": "SKILL.md"},
                    },
                ]
            },
        }
    )

    transcript, _ = parse_stream_json("Wake input", stdout)

    assert transcript.events == (
        ToolCall("toolu_1", "Skill", {"skill": "breakout-scan"}, skill="breakout-scan"),
        ToolCall("toolu_2", "Read", {"file_path": "SKILL.md"}),
    )
    assert transcript.skills == ("breakout-scan",)
