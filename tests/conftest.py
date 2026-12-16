"""Offline fakes. No test in this suite touches the network."""

from __future__ import annotations

import socket
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from gridpulse.http import Params
from gridpulse.weather import HOURLY_VARIABLES


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    def guard(*_: Any, **__: Any) -> None:
        raise RuntimeError("network access attempted in tests")

    monkeypatch.setattr(socket.socket, "connect", guard)
    yield


def eia_rows(
    respondents: list[str], types: list[str], day: date, base: float = 1000.0
) -> list[dict[str, Any]]:
    rows = []
    for h in range(24):
        period = (datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(hours=h)).strftime(
            "%Y-%m-%dT%H"
        )
        for r in respondents:
            for t in types:
                rows.append(
                    {
                        "period": period,
                        "respondent": r,
                        "respondent-name": f"{r} name",
                        "type": t,
                        "type-name": "Demand" if t == "D" else "Day-ahead demand forecast",
                        "value": str(int(base + h)) if t == "D" else int(base + h + 5),
                        "value-units": "megawatthours",
                    }
                )
    return rows


class FakeEia:
    """Serves the EIA v2 shapes GridPulse depends on, with real offset paging."""

    def __init__(self, data: list[dict[str, Any]]) -> None:
        self.data = data
        self.calls: list[tuple[str, dict[str, list[str]]]] = []
        self.metadata: dict[str, Any] = {
            "id": "region-data",
            "name": "Hourly Demand, Demand Forecast, Generation, and Interchange",
            "frequency": [{"id": "hourly"}, {"id": "local-hourly"}],
            "facets": [{"id": "respondent"}, {"id": "type"}],
            "data": {"value": {"units": "megawatthours"}},
        }
        self.types = [
            {"id": "D", "name": "Demand"},
            {"id": "DF", "name": "Day-ahead demand forecast"},
            {"id": "NG", "name": "Net generation"},
            {"id": "TI", "name": "Total interchange"},
        ]
        self.respondents = [{"id": c, "name": f"{c} name"} for c in ("ERCO", "CISO", "PJM")]

    def get_json(self, url: str, params: Params) -> Any:
        p: dict[str, list[str]] = {}
        for k, v in params:
            p.setdefault(k, []).append(str(v))
        self.calls.append((url, p))
        assert p.get("api_key") == ["test-key"]
        if url.endswith("/region-data/"):
            return {"apiVersion": "2.1.x", "response": self.metadata}
        if url.endswith("/facet/type/"):
            return {"response": {"facets": self.types}}
        if url.endswith("/facet/respondent/"):
            return {"response": {"facets": self.respondents}}
        if url.endswith("/region-data/data/"):
            rs = set(p.get("facets[respondent][]", []))
            ts = set(p.get("facets[type][]", []))
            start, end = p["start"][0], p["end"][0]
            rows = [
                r
                for r in self.data
                if r["respondent"] in rs and r["type"] in ts and start <= r["period"] <= end
            ]
            rows.sort(key=lambda r: (r["period"], r["respondent"], r["type"]))
            off, length = int(p["offset"][0]), int(p["length"][0])
            return {
                "apiVersion": "2.1.x",
                "response": {"total": str(len(rows)), "data": rows[off : off + length]},
            }
        raise AssertionError(f"unexpected url {url}")


def open_meteo_payload(
    start: date, end: date, lat: float, lon: float, suffix: str = ""
) -> dict[str, Any]:
    times = []
    day = start
    while day <= end:
        for h in range(24):
            times.append(f"{day.isoformat()}T{h:02d}:00")
        day += timedelta(days=1)
    hourly: dict[str, Any] = {"time": times}
    for i, var in enumerate(HOURLY_VARIABLES):
        hourly[f"{var}{suffix}"] = [float(i + j % 24) for j in range(len(times))]
    return {"latitude": round(lat, 2), "longitude": round(lon, 2), "hourly": hourly}


class FakeOpenMeteo:
    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []

    def get_json(self, url: str, params: Params) -> Any:
        assert "historical-forecast-api" in url or "previous-runs-api" in url
        p = {k: str(v) for k, v in params}
        p["url"] = url
        self.calls.append(p)
        return open_meteo_payload(
            date.fromisoformat(p["start_date"]),
            date.fromisoformat(p["end_date"]),
            float(p["latitude"]),
            float(p["longitude"]),
            "_previous_day1" if "previous-runs-api" in url else "",
        )
