"""The /chat pipeline, offline: a fake hivtools API (Malawi demo data) and a fake Foundry stream."""

import json
from types import SimpleNamespace as NS

import httpx
import pytest
from fastapi.testclient import TestClient

from app.chat.agents import DemoAgent, FoundryAgent
from app.chat.charts import run_show_chart, tool_definition
from app.chat.hivtools import HivtoolsClient
from app.chat.routes import get_agent
from app.main import app

SOURCE_LABEL = "Malawi - Demo - Naomi subnational estimates - DEMONSTRATION data, not official estimates"
REGIONS = {
    "meta": {
        "country": {"id": "MWI", "label": "Malawi - Demo"},
        "source": {"id": "naomi", "label": SOURCE_LABEL},
        "area_level": {"id": 1, "label": "Region"},
        "sex": "both",
        "age_group": {"id": "Y015_999", "label": "15+"},
        "risk_group": {"id": "all", "label": "All"},
        "calendar_quarter": {"id": "CY2024Q3", "label": "September 2024"},
        "indicator": {"id": "untreated_plhiv_num", "label": "PLHIV not on ART", "unit": "count", "basis": "residents"},
    },
    "total": 3,
    "data": [
        {"area_id": "MWI_1_1_demo", "area_name": "Northern", "mean": 7952.52, "lower": 6479.46, "upper": 9695.68},
        {"area_id": "MWI_1_2_demo", "area_name": "Central", "mean": 23081.1, "lower": 19224.5, "upper": 27848.4},
        {"area_id": "MWI_1_3_demo", "area_name": "Southern", "mean": 41766.6, "lower": 35629.4, "upper": 49106.4},
    ],
}
REGIONS_BY_SEX = {
    **REGIONS,
    "total": 2,
    "data": [
        {"area_id": "MWI_1_1_demo", "area_name": "Northern", "sex": "female", "mean": 1.0, "lower": 0.5, "upper": 1.5},
        {"area_id": "MWI_1_1_demo", "area_name": "Northern", "sex": "male", "mean": 2.0, "lower": 1.5, "upper": 2.5},
    ],
}
EMPTY = {"meta": {}, "total": 0, "data": [], "diagnostic": "Unknown indicator 'nope'."}

CHART_ARGS = {
    "title": "Treatment gap by region",
    "query": {"country": "MWI", "source": "naomi", "indicator": "untreated_plhiv_num", "area_level": 1,
              "sex": "both", "age_group": "Y015_999", "calendar_quarter": "CY2024Q3"},
    "chart_type": "bar",
    "x": "area_id",
    "sort": "descending",
}


def fake_hivtools(seen: list[httpx.Request] | None = None) -> HivtoolsClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        params = request.url.params
        if params.get("indicator") == "nope":
            return httpx.Response(200, json=EMPTY)
        if "," in params.get("sex", ""):
            return httpx.Response(200, json=REGIONS_BY_SEX)
        return httpx.Response(200, json=REGIONS)

    return HivtoolsClient("http://hivtools.test", "secret", transport=httpx.MockTransport(handler))


# --- show_chart ------------------------------------------------------------------------------


async def test_chart_is_built_from_fetched_rows_not_model_values():
    seen: list[httpx.Request] = []
    outcome = await run_show_chart(json.dumps(CHART_ARGS), fake_hivtools(seen))

    assert seen[0].headers["Authorization"] == "Bearer secret"
    assert seen[0].url.params["indicator"] == "untreated_plhiv_num"
    [chart] = outcome.events
    spec = chart.spec
    assert [v["x"] for v in spec["data"]["values"]] == ["Northern", "Central", "Southern"]
    bar = spec["layer"][0]["encoding"]
    assert bar["y"]["sort"] == ["Southern", "Central", "Northern"]  # descending by value
    assert bar["x"]["stack"] is None  # never add rows together
    assert spec["title"]["subtitle"][-1] == SOURCE_LABEL  # demo data labelled on the chart itself
    assert outcome.for_model["points"][0] == {"label": "Northern", "mean": 7952.52, "lower": 6479.46, "upper": 9695.68}


async def test_unshown_varying_dimension_is_refused():
    args = {**CHART_ARGS, "query": {**CHART_ARGS["query"], "sex": ["female", "male"]}}
    outcome = await run_show_chart(json.dumps(args), fake_hivtools())
    assert outcome.events == []
    assert "differ by sex" in outcome.for_model["error"]

    shown = await run_show_chart(json.dumps({**args, "color": "sex"}), fake_hivtools())
    assert shown.events and shown.events[0].spec["layer"][0]["encoding"]["color"]["sort"] == ["Female", "Male"]


async def test_empty_result_passes_on_the_diagnostic():
    args = {**CHART_ARGS, "query": {**CHART_ARGS["query"], "indicator": "nope"}}
    outcome = await run_show_chart(json.dumps(args), fake_hivtools())
    assert "Unknown indicator 'nope'" in outcome.for_model["error"]


async def test_invalid_arguments_become_a_tool_error():
    outcome = await run_show_chart(json.dumps({**CHART_ARGS, "chart_type": "line"}), fake_hivtools())
    assert "line chart needs x='calendar_quarter'" in outcome.for_model["error"]
    outcome = await run_show_chart("not json", fake_hivtools())
    assert outcome.for_model["error"].startswith("Invalid show_chart arguments")


def test_tool_schema_is_self_contained():
    definition = tool_definition()
    text = json.dumps(definition)
    assert "$ref" not in text and "$defs" not in text
    assert {"title", "query", "chart_type", "x"} <= set(definition["parameters"]["required"])


# --- Foundry agent loop ----------------------------------------------------------------------


class FakeStream:
    def __init__(self, events):
        self._events = events

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        for event in self._events:
            yield event


class FakeOpenAI:
    """Plays back one scripted stream per responses.create call, recording the calls."""

    def __init__(self, rounds):
        self._rounds = list(rounds)
        self.calls: list[dict] = []
        self.conversations = NS(create=self._create_conversation)
        self.responses = NS(create=self._create_response)

    async def _create_conversation(self):
        return NS(id="conv_1")

    async def _create_response(self, **kwargs):
        self.calls.append(kwargs)
        return FakeStream(self._rounds.pop(0))


def mcp_call(item_id, name, args):
    item = NS(type="mcp_call", id=item_id, name=name, arguments=json.dumps(args), error=None)
    return [NS(type="response.output_item.added", item=item), NS(type="response.output_item.done", item=item)]


async def test_foundry_agent_runs_show_chart_and_continues_the_conversation():
    function_call = NS(type="function_call", call_id="call_1", name="show_chart", arguments=json.dumps(CHART_ARGS))
    client = FakeOpenAI([
        [*mcp_call("mcp_1", "search_hiv_metadata", {"q": "treatment gap"}),
         *mcp_call("mcp_2", "get_hiv_data", {"indicator": "untreated_plhiv_num"}),
         NS(type="response.output_item.added", item=NS(type="function_call", call_id="call_1", name="show_chart", arguments="")),
         NS(type="response.output_item.done", item=function_call)],
        [NS(type="response.output_text.delta", delta="Southern has "), NS(type="response.output_text.delta", delta="the largest gap.")],
    ])
    agent = FoundryAgent(client, fake_hivtools(), agent_name="hiv-estimates")

    events = [e async for e in agent.stream_turn("Where is the treatment gap largest?", None)]

    kinds = [e.event for e in events]
    assert kinds == ["conversation", "tool", "tool", "tool", "tool", "tool", "tool", "chart", "tool", "text", "text"]
    assert events[1].detail == "q=treatment gap"
    # show_chart shows as running as soon as the model starts the call, not once it is complete
    assert (events[5].id, events[5].name, events[5].status) == ("call_1", "show_chart", "running")
    first, second = client.calls
    assert first["extra_body"] == {"agent_reference": {"type": "agent_reference", "name": "hiv-estimates"}}
    assert first["input"] == "Where is the treatment gap largest?"
    assert second["conversation"] == "conv_1"
    [output] = second["input"]
    assert output["type"] == "function_call_output" and output["call_id"] == "call_1"
    assert json.loads(output["output"])["shown_to_user"] is True


async def test_foundry_agent_stops_runaway_tool_loops():
    def chart_round(i):
        call = NS(type="function_call", call_id=f"call_{i}", name="show_chart", arguments=json.dumps(CHART_ARGS))
        return [NS(type="response.output_item.done", item=call)]

    client = FakeOpenAI([chart_round(i) for i in range(10)])
    agent = FoundryAgent(client, fake_hivtools(), agent_name="a", max_tool_rounds=2)
    events = [e async for e in agent.stream_turn("hi", "conv_9")]

    assert len(client.calls) == 3
    last_output = json.loads(client.calls[-1]["input"][0]["output"])
    assert "limit" in last_output["error"]  # every call still got an output
    assert events[-1].event == "error"


# --- /chat endpoint --------------------------------------------------------------------------


def parse_sse(body: str) -> list[tuple[str, dict]]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


@pytest.fixture
def client():
    app.dependency_overrides[get_agent] = lambda: DemoAgent(fake_hivtools(), delay=0)
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_chat_streams_demo_turn_as_sse(client):
    response = client.post("/chat", json={"message": "Show me the treatment gap"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    kinds = [kind for kind, _ in events]
    assert kinds[0] == "conversation" and kinds[-1] == "done"
    assert "chart" in kinds and "error" not in kinds
    chart = next(data for kind, data in events if kind == "chart")
    assert chart["spec"]["data"]["values"]


def test_chat_rejects_empty_message(client):
    assert client.post("/chat", json={"message": ""}).status_code == 422
