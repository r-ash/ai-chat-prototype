"""The events /chat streams to the browser, one Server-Sent Event each.

This is our own small protocol, read by web/src/adapter.ts. Keeping it ours (rather
than mirroring Foundry's event stream) means the front end never changes if the agent
behind it does: the demo agent, a Foundry agent and a Pydantic AI loop all emit these.
"""

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Literal


@dataclass
class ChatEvent:
    event: str = field(init=False)

    def sse(self) -> str:
        data = {k: v for k, v in asdict(self).items() if k != "event"}
        return f"event: {self.event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


@dataclass
class Conversation(ChatEvent):
    """Sent once per turn. The browser sends this id back with its next message."""

    id: str
    event: str = field(default="conversation", init=False)


@dataclass
class TextDelta(ChatEvent):
    delta: str
    event: str = field(default="text", init=False)


@dataclass
class ToolStatus(ChatEvent):
    """A tool call starting or finishing, shown as a small status line in the chat."""

    id: str
    name: str
    status: Literal["running", "done", "error"]
    label: str
    detail: str | None = None
    event: str = field(default="tool", init=False)


@dataclass
class Chart(ChatEvent):
    id: str
    title: str
    spec: dict[str, Any]  # a complete Vega-Lite spec, data included
    columns: list[dict[str, str]]  # field, title and d3 format of each column, for the table view
    request: dict[str, Any]  # the validated show_chart arguments, so a chart can be saved and re-run
    event: str = field(default="chart", init=False)


@dataclass
class Error(ChatEvent):
    message: str
    event: str = field(default="error", init=False)


@dataclass
class Done(ChatEvent):
    event: str = field(default="done", init=False)


TOOL_LABELS = {
    "search_hiv_metadata": "Searching HIV metadata",
    "get_hiv_data": "Fetching HIV estimates",
    "show_chart": "Drawing chart",
    "mcp_list_tools": "Connecting to HIV tools",
}
