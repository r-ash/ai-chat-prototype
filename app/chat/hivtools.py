"""Reads chart data from the hivtools-mcp REST API (GET /data).

The agent reads data through MCP; the backend reads it over plain HTTP. Same server,
same filters, but this copy is the one drawn, so every plotted number is exactly what
the API returned and never something the model retyped.
"""

from dataclasses import dataclass
from typing import Any

import httpx

MEASURE_COLUMNS = "mean,lower,upper"


class HivtoolsError(Exception):
    """The API rejected the query. The message is written for the model to act on."""


@dataclass
class DataResult:
    meta: dict[str, Any]
    total: int
    rows: list[dict[str, Any]]
    diagnostic: str | None = None


class HivtoolsClient:
    """A connection per call: charts are rare, and it keeps the client free of lifecycle
    and event-loop concerns inside a streaming response. ``transport`` is for tests."""

    def __init__(self, base_url: str, token: str | None, transport: httpx.AsyncBaseTransport | None = None):
        self._base_url = base_url
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._transport = transport

    async def get_data(self, params: dict[str, Any], limit: int) -> DataResult:
        """One page of up to ``limit`` rows. Callers check ``total`` to see if it was all."""
        query = {key: _join(value) for key, value in params.items() if value is not None}
        query |= {"columns": MEASURE_COLUMNS, "limit": limit}
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url, headers=self._headers, timeout=30, transport=self._transport
            ) as http:
                response = await http.get("/data", params=query)
        except httpx.HTTPError as exc:
            raise HivtoolsError(f"could not reach the HIV data API: {exc}") from exc
        if response.status_code in (400, 422):
            raise HivtoolsError(f"the HIV data API rejected the query: {_detail(response)}")
        response.raise_for_status()
        body = response.json()
        return DataResult(
            meta=body.get("meta", {}),
            total=body.get("total", 0),
            rows=body.get("data", []),
            diagnostic=body.get("diagnostic"),
        )


def _join(value: Any) -> Any:
    return ",".join(str(v) for v in value) if isinstance(value, list) else value


def _detail(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail", response.text)
    except ValueError:
        return response.text
    return detail if isinstance(detail, str) else str(detail)
