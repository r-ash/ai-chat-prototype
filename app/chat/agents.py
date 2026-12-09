"""The agents behind /chat. Each turns one user message into a stream of ``ChatEvent``s.

``FoundryAgent`` is the real one. Foundry Agent Service runs the agent loop: it calls the
model, runs the MCP tools itself (search_hiv_metadata, get_hiv_data) and stores the
conversation. The one tool it cannot run is ``show_chart``, a *function* tool: when the
model calls it, the response ends with a ``function_call`` item, we run it here, and send
the result back as a ``function_call_output`` to continue the same conversation.

``DemoAgent`` needs no AI at all. It plays a fixed script through the real chart code, so
the UI and the chart pipeline can be built and checked before the Foundry agent exists.
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any, Protocol

from openai import AsyncOpenAI

from .charts import ChartOutcome, dumps, run_show_chart
from .events import TOOL_LABELS, ChatEvent, Conversation, Error, TextDelta, ToolStatus
from .hivtools import HivtoolsClient


class ChatAgent(Protocol):
    def stream_turn(self, message: str, conversation_id: str | None) -> AsyncIterator[ChatEvent]: ...


async def run_function_tool(name: str, arguments: str, hivtools: HivtoolsClient) -> ChartOutcome:
    """Run a function tool the agent called. show_chart is the only one."""
    if name == "show_chart":
        return await run_show_chart(arguments, hivtools)
    return ChartOutcome([], {"error": f"Unknown tool {name!r}."})


class FoundryAgent:
    def __init__(
        self,
        client: AsyncOpenAI,
        hivtools: HivtoolsClient,
        agent_name: str,
        agent_version: str | None = None,
        max_tool_rounds: int = 6,
    ):
        self._client = client
        self._hivtools = hivtools
        self._agent_reference = {"type": "agent_reference", "name": agent_name}
        if agent_version:
            self._agent_reference["version"] = agent_version
        self._max_tool_rounds = max_tool_rounds

    async def stream_turn(self, message: str, conversation_id: str | None) -> AsyncIterator[ChatEvent]:
        if conversation_id is None:
            conversation_id = (await self._client.conversations.create()).id
        yield Conversation(conversation_id)

        turn_input: Any = message
        for round_number in range(self._max_tool_rounds + 1):
            calls: list[Any] = []
            stream = await self._client.responses.create(
                conversation=conversation_id,
                input=turn_input,
                stream=True,
                extra_body={"agent_reference": self._agent_reference},
            )
            async for event in stream:
                for chat_event in _translate(event, calls):
                    yield chat_event
            if not calls:
                return

            # Every function call must get an output, or the conversation is left waiting
            # on it. Past the limit the output tells the model to stop drawing and answer.
            over_limit = round_number >= self._max_tool_rounds - 1
            outputs = []
            for call in calls:
                label = TOOL_LABELS.get(call.name, call.name)
                yield ToolStatus(call.call_id, call.name, "running", label)
                if over_limit:
                    outcome = ChartOutcome([], {"error": "Chart limit for this message reached. Answer in text now."})
                else:
                    outcome = await run_function_tool(call.name, call.arguments, self._hivtools)
                for chat_event in outcome.events:
                    yield chat_event
                failed = outcome.for_model.get("error")
                yield ToolStatus(call.call_id, call.name, "error" if failed else "done", label, detail=failed)
                outputs.append({"type": "function_call_output", "call_id": call.call_id, "output": dumps(outcome.for_model)})
            turn_input = outputs
        yield Error("The agent kept calling tools without answering, so the turn was stopped.")


def _translate(event: Any, calls: list[Any]) -> list[ChatEvent]:
    """Map one Responses API stream event to chat events. Collects function calls in ``calls``."""
    kind = getattr(event, "type", "")
    if kind == "response.output_text.delta":
        return [TextDelta(event.delta)]
    if kind == "response.output_item.added":
        # Sent as soon as the model starts a tool call, before its arguments are written, so
        # the spinner shows while the model is still composing the call.
        item = event.item
        if item.type == "mcp_call":
            return [ToolStatus(item.id, item.name, "running", TOOL_LABELS.get(item.name, item.name), _brief(item.arguments))]
        if item.type == "function_call":
            return [ToolStatus(item.call_id, item.name, "running", TOOL_LABELS.get(item.name, item.name))]
        return []
    if kind == "response.output_item.done":
        item = event.item
        if item.type == "mcp_call":
            error = getattr(item, "error", None)
            status = "error" if error else "done"
            detail = str(error) if error else _brief(item.arguments)  # arguments are complete by now
            return [ToolStatus(item.id, item.name, status, TOOL_LABELS.get(item.name, item.name), detail)]
        if item.type == "mcp_list_tools" and getattr(item, "error", None):
            return [Error(f"The agent could not reach the HIV tools MCP server: {item.error}")]
        if item.type == "function_call":
            calls.append(item)
        if item.type == "mcp_approval_request":
            return [Error("The agent's MCP tool asks for approval before each call. Set require_approval to 'never' on the agent: both tools are read-only.")]
        return []
    if kind == "response.failed":
        error = getattr(event.response, "error", None)
        return [Error(f"The agent failed: {getattr(error, 'message', None) or 'no reason given'}")]
    if kind == "response.incomplete":
        details = getattr(event.response, "incomplete_details", None)
        return [Error(f"The answer was cut short ({getattr(details, 'reason', None) or 'unknown reason'}).")]
    if kind == "error":
        return [Error(getattr(event, "message", None) or "The agent reported an error.")]
    return []


def _brief(arguments: str | None, limit: int = 140) -> str | None:
    """A one-line summary of tool arguments, for the status line under the message."""
    if not arguments:
        return None
    try:
        parsed = json.loads(arguments)
    except ValueError:
        return arguments[:limit]
    if not isinstance(parsed, dict):
        return arguments[:limit]
    text = ", ".join(f"{k}={v}" for k, v in parsed.items() if v not in (None, [], ""))
    return text if len(text) <= limit else text[: limit - 1] + "…"


DEMO_CHART = {
    "title": "People living with HIV not on treatment, by district",
    "query": {
        "country": "MWI",
        "source": "naomi",
        "indicator": "untreated_plhiv_num",
        "area_level": 4,
        "sex": "both",
        "age_group": "Y015_999",
        "calendar_quarter": "CY2024Q3",
    },
    "chart_type": "bar",
    "x": "area_id",
    "sort": "descending",
}


class DemoAgent:
    """A scripted stand-in for the Foundry agent. It always draws the same chart."""

    def __init__(self, hivtools: HivtoolsClient, delay: float = 0.015):
        self._hivtools = hivtools
        self._delay = delay

    async def stream_turn(self, message: str, conversation_id: str | None) -> AsyncIterator[ChatEvent]:
        yield Conversation(conversation_id or f"demo-{uuid.uuid4().hex[:8]}")
        async for event in self._say(
            "This is the **offline demo agent**: no AI is involved, and it shows the same example "
            "whatever you ask. Set `CHAT_AGENT=foundry` to talk to the real agent.\n\n"
        ):
            yield event
        for tool, detail in (("search_hiv_metadata", "q=treatment gap"), ("get_hiv_data", "indicator=untreated_plhiv_num")):
            yield ToolStatus(f"demo-{tool}", tool, "running", TOOL_LABELS[tool], detail)
            await asyncio.sleep(self._delay * 20)
            yield ToolStatus(f"demo-{tool}", tool, "done", TOOL_LABELS[tool], detail)

        yield ToolStatus("demo-chart", "show_chart", "running", TOOL_LABELS["show_chart"])
        outcome = await run_show_chart(json.dumps(DEMO_CHART), self._hivtools)
        for event in outcome.events:
            yield event
        error = outcome.for_model.get("error")
        yield ToolStatus("demo-chart", "show_chart", "error" if error else "done", TOOL_LABELS["show_chart"], error)
        if error:
            async for event in self._say(f"The chart could not be drawn: {error}"):
                yield event
            return
        top = outcome.for_model["highest"][0]
        async for event in self._say(
            f"In this demonstration data the largest gap is in **{top['label']}**, about "
            f"{top['mean']:,.0f} people ({top['lower']:,.0f}–{top['upper']:,.0f}). "
            f"_{outcome.for_model['source_label']}._"
        ):
            yield event

    async def _say(self, text: str) -> AsyncIterator[ChatEvent]:
        for word in text.split(" "):
            yield TextDelta(word + " ")
            await asyncio.sleep(self._delay)
