"""The show_chart tool: the model asks for a chart, the backend builds it.

The model never sends numbers or Vega-Lite. It sends a ``ChartRequest``: the same
filters it would pass to get_hiv_data, plus which dimension goes on which channel.
The backend then

1. validates the request (one country, source and indicator; sensible chart shape),
2. fetches the rows itself from the hivtools API,
3. refuses charts that would overplot or add up rows (see ``_check_rows``),
4. compiles a Vega-Lite spec, taking axis formats from ``meta.unit`` and the
   caption from ``meta.source.label``, so demo data is always labelled as such, and
5. returns a short summary to the model, so its commentary matches the chart.
"""

import json
import re
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .events import Chart, ChatEvent
from .hivtools import HivtoolsClient, HivtoolsError

MAX_CHART_ROWS = 1000
SUMMARY_ALL_POINTS_UP_TO = 12

# Every dimension column in the hivtools dataset, and the label column that travels
# with each (mirrors app/schema.py in hivtools-mcp).
DIMENSIONS = ("country", "source", "area_level", "area_id", "sex", "age_group", "risk_group", "calendar_quarter", "indicator")
LABEL_COLUMNS = {
    "area_level": "area_level_label",
    "area_id": "area_name",
    "age_group": "age_group_label",
    "risk_group": "risk_group_label",
    "calendar_quarter": "quarter_label",
    "indicator": "indicator_label",
}
SEX_LABELS = {"both": "Both sexes", "female": "Female", "male": "Male"}

Dimension = Literal["area_id", "area_level", "sex", "age_group", "risk_group", "calendar_quarter"]
DIMENSION_TITLES = {
    "area_id": "Area",
    "area_level": "Area level",
    "sex": "Sex",
    "age_group": "Age group",
    "risk_group": "Risk group",
    "calendar_quarter": "Period",
}


def _as_list(value: Any) -> Any:
    """Models often send one value where a list is expected; accept both."""
    return [value] if isinstance(value, (str, int)) else value


class DataQuery(BaseModel):
    """The rows to plot: the same parameters as get_hiv_data, restricted to one series."""

    model_config = ConfigDict(extra="forbid")

    country: str = Field(description="ISO3 country code, e.g. 'MWI'.")
    source: Literal["naomi", "spectrum", "shipp"] = Field(
        description="Exactly one source. Never mix sources in one chart."
    )
    indicator: str = Field(description="Exactly one indicator ID, as returned by search_hiv_metadata.")
    area_level: list[int] | None = Field(None, description="Area level(s), e.g. [1] for every region.")
    area_id: list[str] | None = Field(None, description="Area ID(s) from search_hiv_metadata.")
    sex: list[Literal["both", "female", "male"]] | None = None
    age_group: list[str] | None = Field(None, description="Age group ID(s), e.g. ['Y015_999'].")
    age_partition: str | None = Field(
        None, description="An age partition name, for a breakdown by age. Do not combine with age_group."
    )
    risk_group: list[str] | None = None
    calendar_quarter: list[str] | None = Field(None, description="Quarter ID(s), e.g. ['CY2024Q3'].")

    @field_validator("area_level", "area_id", "sex", "age_group", "risk_group", "calendar_quarter", mode="before")
    @classmethod
    def _accept_single_values(cls, value: Any) -> Any:
        return _as_list(value)


class ChartRequest(BaseModel):
    """Arguments of the show_chart tool."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(max_length=120, description="Short chart title in plain language.")
    query: DataQuery
    chart_type: Literal["bar", "dot", "line"] = Field(
        description="'bar' for comparing counts across categories; 'dot' for comparing rates or "
        "proportions with their intervals; 'line' for change over time (x must be calendar_quarter)."
    )
    x: Dimension = Field(description="The dimension along the category axis (or the time axis for 'line').")
    color: Dimension | None = Field(None, description="Optional second dimension, shown as coloured series.")
    facet: Dimension | None = Field(None, description="Optional third dimension, shown as small multiples.")
    sort: Literal["data", "descending", "ascending"] = Field(
        "data", description="Category order: 'data' keeps the dataset's natural order (e.g. geography)."
    )
    show_interval: bool = Field(True, description="Draw the lower-upper uncertainty interval where there is one.")

    @model_validator(mode="after")
    def _check_encodings(self) -> "ChartRequest":
        encoded = [d for d in (self.x, self.color, self.facet) if d]
        if len(set(encoded)) != len(encoded):
            raise ValueError("x, color and facet must each be a different dimension")
        if self.chart_type == "line" and self.x != "calendar_quarter":
            raise ValueError("a line chart needs x='calendar_quarter'; use 'bar' or 'dot' for categories")
        return self

    @property
    def encoded(self) -> list[str]:
        return [d for d in (self.x, self.color, self.facet) if d]


class ChartError(Exception):
    """The chart cannot be drawn. The message goes back to the model so it can fix the request."""


@dataclass
class ChartOutcome:
    events: list[ChatEvent]
    for_model: dict[str, Any]


def tool_definition() -> dict[str, Any]:
    """The show_chart function tool as Foundry (or any OpenAI-style API) expects it."""
    return {
        "name": "show_chart",
        "description": (
            "Show the user a chart of HIV estimates. Call it after get_hiv_data has confirmed the rows "
            "exist. Pass the same filters as get_hiv_data in `query`; the server fetches the rows and "
            "draws them, so never pass the values yourself. Every dimension that varies across the rows "
            "must be on x, color or facet: pin the others to one value. Returns a summary of what was drawn."
        ),
        "parameters": _inline_refs(ChartRequest.model_json_schema()),
    }


async def run_show_chart(arguments: str, client: HivtoolsClient) -> ChartOutcome:
    """Handle one show_chart call: never raises, errors become a tool result the model can act on."""
    try:
        request = ChartRequest.model_validate_json(arguments)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'request'}: {e['msg']}" for e in exc.errors())
        return ChartOutcome([], {"error": f"Invalid show_chart arguments: {problems}"})
    try:
        chart, summary = await build_chart(request, client)
    except (ChartError, HivtoolsError) as exc:
        return ChartOutcome([], {"error": str(exc)})
    return ChartOutcome([chart], summary)


async def build_chart(request: ChartRequest, client: HivtoolsClient) -> tuple[Chart, dict[str, Any]]:
    result = await client.get_data(request.query.model_dump(exclude_none=True), limit=MAX_CHART_ROWS)
    if result.total == 0:
        raise ChartError("The query matched no rows, so there is nothing to draw. " + (result.diagnostic or ""))
    if result.total > len(result.rows):
        raise ChartError(
            f"The query matched {result.total} rows, more than one chart can show ({MAX_CHART_ROWS}). "
            "Narrow it, e.g. to one area_level, quarter or sex."
        )
    meta = result.meta
    rows = [_with_constants(row, meta, request.encoded) for row in result.rows]
    _check_rows(rows, request)

    unit = (meta.get("indicator") or {}).get("unit")
    points = [_point(row, request) for row in rows]
    chart_id = uuid.uuid4().hex[:12]
    spec, columns = _vega_lite(request, points, meta, unit)
    chart = Chart(id=chart_id, title=request.title, spec=spec, columns=columns, request=request.model_dump(exclude_none=True))
    return chart, _summary(chart_id, points, meta, unit)


def _with_constants(row: dict[str, Any], meta: dict[str, Any], encoded: list[str]) -> dict[str, Any]:
    """Put back any encoded dimension the API hoisted into ``meta`` because it was constant."""
    row = dict(row)
    for dimension in encoded:
        if dimension in row or dimension not in meta:
            continue
        value = meta[dimension]
        if isinstance(value, dict):
            row[dimension] = value.get("id")
            if dimension in LABEL_COLUMNS and value.get("label") is not None:
                row[LABEL_COLUMNS[dimension]] = value["label"]
        else:
            row[dimension] = value
    return row


def _check_rows(rows: list[dict[str, Any]], request: ChartRequest) -> None:
    """Refuse charts that would silently overplot or add up rows.

    The API returns only the dimensions that vary. Any that the chart does not encode
    would put several rows at the same position, which Vega-Lite stacks or draws on top
    of each other. Since age groups, sexes and area levels contain totals as well as
    parts, that is the double counting the HIV tools instructions warn about.
    """
    varying = [d for d in DIMENSIONS if d in rows[0] and d not in request.encoded]
    if varying:
        names = ", ".join(varying)
        raise ChartError(
            f"The rows also differ by {names}, which this chart does not show, so values would be drawn "
            f"on top of each other or added together. Pin {names} to a single value in the query, or "
            "show it as color or facet."
        )
    keys = {tuple(_label(row, d) for d in request.encoded) for row in rows}
    if len(keys) != len(rows):
        raise ChartError("Some rows share the same labels on x, color and facet, so they cannot be told apart.")


def _label(row: dict[str, Any], dimension: str) -> str:
    if dimension == "sex":
        return SEX_LABELS.get(row["sex"], str(row["sex"]))
    label = row.get(LABEL_COLUMNS.get(dimension, ""))
    return str(label if label is not None else row.get(dimension))


def _point(row: dict[str, Any], request: ChartRequest) -> dict[str, Any]:
    point = {channel: _label(row, getattr(request, channel)) for channel in ("x", "color", "facet") if getattr(request, channel)}
    if request.x == "calendar_quarter":
        point["t"] = _quarter_midpoint(row["calendar_quarter"])
    return point | {"mean": row.get("mean"), "lower": row.get("lower"), "upper": row.get("upper")}


def _quarter_midpoint(quarter: str) -> str | None:
    match = re.fullmatch(r"CY(\d{4})Q([1-4])", quarter)
    if not match:
        return None
    year, q = int(match[1]), int(match[2])
    return f"{year}-{q * 3 - 1:02d}-15"


# --- Vega-Lite ---------------------------------------------------------------------------


@dataclass
class _Unit:
    scale: float  # multiply values by this before drawing
    axis_format: str
    tooltip_format: str
    suffix: str  # appended to the value axis title


def _unit(unit: str | None) -> _Unit:
    if unit == "proportion":
        # "~%": as many decimals as the tick values need, trailing zeros trimmed, so ticks at
        # 6%, 6.5%, 7% read as that rather than all rounding to 6% or 7%.
        return _Unit(1, "~%", ".1%", "")
    if unit == "count":
        return _Unit(1, ",.0f", ",.0f", "")
    if unit == "rate_per_person_year":
        return _Unit(1000, "~g", ".2f", " (per 1,000 person-years)")
    return _Unit(1, "~g", "~g", "")


def _vega_lite(
    request: ChartRequest, points: list[dict[str, Any]], meta: dict[str, Any], unit_name: str | None
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    unit = _unit(unit_name)
    if unit_name == "count" and max((abs(p["mean"] or 0) for p in points), default=0) >= 100_000:
        unit.axis_format = "~s"  # 200k rather than 200,000 once numbers get long
    values = [
        p | {k: (p[k] * unit.scale if p[k] is not None else None) for k in ("mean", "lower", "upper")} for p in points
    ]
    has_interval = request.show_interval and any(p["lower"] is not None for p in points)
    indicator = meta.get("indicator") or {}
    value_title = f"{indicator.get('label') or request.query.indicator}{unit.suffix}"

    tooltip = _columns(request, unit, has_interval)
    color_order = _unique(p["color"] for p in points) if request.color else None
    color = {"field": "color", "type": "nominal", "title": DIMENSION_TITLES[request.color], "sort": color_order} if request.color else None

    if request.chart_type == "line":
        layers, height = _line_layers(request, points, value_title, unit, color, tooltip, has_interval), 300
    else:
        layers = _category_layers(request, points, value_title, unit, color, tooltip, has_interval)
        groups = len(_unique(p["x"] for p in points)) * (len(color_order) if color_order else 1)
        height = max(120, 20 * groups)

    spec: dict[str, Any] = {
        "$schema": "https://vega.github.io/schema/vega-lite/v6.json",
        "title": {"text": request.title, "subtitle": _subtitle(meta, request), "anchor": "start"},
        "data": {"values": values},
    }
    if request.facet:
        return spec | {
            "facet": {"field": "facet", "type": "nominal", "title": DIMENSION_TITLES[request.facet], "sort": _unique(p["facet"] for p in points)},
            "columns": 3,
            "spec": {"width": 240, "height": min(height, 400), "layer": layers},
        }, tooltip
    return spec | {"width": "container", "height": height, "layer": layers}, tooltip


def _columns(request: ChartRequest, unit: _Unit, has_interval: bool) -> list[dict[str, str]]:
    """The fields a reader needs, with titles and formats: the tooltip and the table view."""
    columns = [{"field": c, "title": DIMENSION_TITLES[getattr(request, c)]} for c in ("x", "color", "facet") if getattr(request, c)]
    columns.append({"field": "mean", "title": "Estimate", "format": unit.tooltip_format})
    if has_interval:
        columns += [
            {"field": "lower", "title": "Lower", "format": unit.tooltip_format},
            {"field": "upper", "title": "Upper", "format": unit.tooltip_format},
        ]
    return columns


def _category_layers(request, points, value_title, unit, color, tooltip, has_interval) -> list[dict[str, Any]]:
    category = {
        "field": "x",
        "type": "nominal",
        "title": DIMENSION_TITLES[request.x],
        "sort": _category_order(points, request.sort),
        "axis": {"labelLimit": 200},
    }
    value = {"field": "mean", "type": "quantitative", "title": value_title, "axis": {"format": unit.axis_format}, "stack": None}
    if request.chart_type == "dot":
        value["scale"] = {"zero": False}  # bars need a zero baseline; dots compare positions
    encoding: dict[str, Any] = {"y": category, "x": value, "tooltip": tooltip}
    if color:
        encoding |= {"color": color, "yOffset": {"field": "color", "sort": color["sort"]}}
    mark = {"type": "bar", "cornerRadiusEnd": 4} if request.chart_type == "bar" else {"type": "point", "filled": True, "size": 80}
    layers = [{"mark": mark, "encoding": encoding}]
    if has_interval:
        rule = {"y": category, "x": {"field": "lower", "type": "quantitative"}, "x2": {"field": "upper"}, "tooltip": tooltip}
        if color:
            rule["yOffset"] = encoding["yOffset"]
            if request.chart_type == "dot":
                rule["color"] = color
        # Bar intervals take the theme's rule colour (config.rule.color, set by the front end).
        rule_mark = {"type": "rule", "strokeWidth": 1.5}
        # Bars go under their interval; dots go on top of theirs.
        layers = layers + [{"mark": rule_mark, "encoding": rule}] if request.chart_type == "bar" else [{"mark": rule_mark, "encoding": rule}, *layers]
    return layers


def _line_layers(request, points, value_title, unit, color, tooltip, has_interval) -> list[dict[str, Any]]:
    if all(p.get("t") for p in points):
        years = {p["t"][:4] for p in points}
        x = {"field": "t", "type": "temporal", "title": "Period", "axis": {"format": "%Y" if len(years) > 3 else "%b %Y"}}
    else:
        x = {"field": "x", "type": "ordinal", "title": "Period", "sort": _unique(p["x"] for p in points)}
    y = {"field": "mean", "type": "quantitative", "title": value_title, "axis": {"format": unit.axis_format}, "scale": {"zero": False}}
    encoding: dict[str, Any] = {"x": x, "y": y, "tooltip": tooltip}
    if color:
        encoding["color"] = color
    layers = []
    if has_interval:
        band = {"x": x, "y": {"field": "lower", "type": "quantitative"}, "y2": {"field": "upper"}}
        if color:
            # The legend takes its symbols from this first layer: make them solid, not faint bands.
            band["color"] = color | {"legend": {"symbolType": "circle", "symbolOpacity": 1}}
        layers.append({"mark": {"type": "area", "opacity": 0.2}, "encoding": band})
    layers.append({"mark": {"type": "line", "strokeWidth": 2, "point": {"size": 70, "filled": True}}, "encoding": encoding})
    return layers


def _category_order(points: list[dict[str, Any]], sort: str) -> list[str]:
    order = _unique(p["x"] for p in points)
    if sort == "data":
        return order
    peak = {x: max((p["mean"] or 0) for p in points if p["x"] == x) for x in order}
    return sorted(order, key=peak.__getitem__, reverse=sort == "descending")


def _subtitle(meta: dict[str, Any], request: ChartRequest) -> list[str]:
    """What the chart holds constant, then how the source must be described."""
    context = []
    for dimension in ("country", "area_level", "area_id", "sex", "age_group", "risk_group", "calendar_quarter"):
        if dimension in request.encoded or dimension not in meta:
            continue
        value = meta[dimension]
        if dimension == "sex":
            context.append(SEX_LABELS.get(value, str(value)))
        elif dimension == "risk_group" and isinstance(value, dict) and value.get("id") == "all":
            continue
        elif dimension == "age_group" and isinstance(value, dict):
            context.append(f"Age {value.get('label') or value.get('id')}")
        elif dimension == "area_level" and "area_id" in meta:
            continue  # the area's name says more than its level
        elif isinstance(value, dict):
            context.append(str(value.get("label") or value.get("id")))
    source = meta.get("source") or {}
    source_line = source.get("label") or f"Source: {source.get('id', request.query.source)}"
    context = _unique(context)  # at national level the country and the area share a label
    return [" · ".join(context), source_line] if context else [source_line]


def _summary(chart_id: str, points: list[dict[str, Any]], meta: dict[str, Any], unit: str | None) -> dict[str, Any]:
    """What the model gets back: enough to describe the chart without re-listing it."""

    def describe(p: dict[str, Any]) -> dict[str, Any]:
        label = " / ".join(str(p[c]) for c in ("x", "color", "facet") if c in p)
        return {"label": label, "mean": p["mean"], "lower": p["lower"], "upper": p["upper"]}

    summary: dict[str, Any] = {
        "chart_id": chart_id,
        "shown_to_user": True,
        "rows": len(points),
        "unit": unit,
        "source_label": (meta.get("source") or {}).get("label"),
    }
    ranked = sorted((p for p in points if p["mean"] is not None), key=lambda p: p["mean"], reverse=True)
    summary["highest"] = [describe(p) for p in ranked[:3]]
    summary["lowest"] = [describe(p) for p in ranked[-3:][::-1]]
    if len(points) <= SUMMARY_ALL_POINTS_UP_TO:
        summary["points"] = [describe(p) for p in points]
    summary["note"] = (
        "The user can now see this chart, so refer to it rather than listing every value. "
        "Values are in the unit above, as returned by get_hiv_data."
    )
    return summary


def _unique(values) -> list[Any]:
    return list(dict.fromkeys(values))


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Pydantic puts nested models in ``$defs``; some tool APIs want them inline."""
    defs = schema.pop("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].split("/")[-1]])
            # Drop pydantic's auto-generated "title" annotations, not a property named title.
            return {k: resolve(v) for k, v in node.items() if not (k == "title" and isinstance(v, str))}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)


def dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), default=str)
