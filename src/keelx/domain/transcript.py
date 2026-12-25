"""The keelx transcript format, defined at the Harness port.

Every Harness adapter converts its own output into this format, so Dreams and
session totals never depend on a particular harness.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

FORMAT = "keelx-transcript/1"


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0


@dataclass(frozen=True)
class Message:
    role: Literal["assistant", "user"]
    text: str


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    # The skill this call used, if it loaded one: each adapter knows how its
    # harness loads skills.
    skill: str | None = None


@dataclass(frozen=True)
class ToolResult:
    tool_call_id: str
    content: str
    is_error: bool = False


Event = Message | ToolCall | ToolResult

_EVENT_TYPES: dict[str, type[Message] | type[ToolCall] | type[ToolResult]] = {
    "message": Message,
    "tool_call": ToolCall,
    "tool_result": ToolResult,
}


@dataclass(frozen=True)
class Transcript:
    """A session in order: its input message, then messages, tool calls and
    tool results, then the final reply and usage totals."""

    input: str
    events: tuple[Event, ...] = ()
    final_reply: str | None = None
    usage: Usage = field(default_factory=Usage)

    @property
    def turns(self) -> int:
        """Assistant turns: each run of assistant messages and tool calls
        that no tool result or user message interrupts."""
        turns = 0
        in_turn = False
        for event in self.events:
            assistant = isinstance(event, ToolCall) or (
                isinstance(event, Message) and event.role == "assistant"
            )
            if assistant and not in_turn:
                turns += 1
            in_turn = assistant
        return turns

    @property
    def tool_calls(self) -> int:
        return sum(isinstance(e, ToolCall) for e in self.events)

    @property
    def skills(self) -> tuple[str, ...]:
        """The skills used, each once, in the order first used."""
        used = (e.skill for e in self.events if isinstance(e, ToolCall) and e.skill)
        return tuple(dict.fromkeys(used))

    def to_json(self) -> dict[str, Any]:
        type_of = {cls: name for name, cls in _EVENT_TYPES.items()}
        return {
            "format": FORMAT,
            "input": self.input,
            "events": [{"type": type_of[type(e)], **asdict(e)} for e in self.events],
            "final_reply": self.final_reply,
            "usage": asdict(self.usage),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Transcript:
        if data.get("format") != FORMAT:
            raise ValueError(f"Not a {FORMAT} transcript: {data.get('format')!r}")
        events: list[Event] = []
        for raw in data["events"]:
            fields = {k: v for k, v in raw.items() if k != "type"}
            events.append(_EVENT_TYPES[raw["type"]](**fields))
        return cls(
            input=data["input"],
            events=tuple(events),
            final_reply=data["final_reply"],
            usage=Usage(**data["usage"]),
        )
