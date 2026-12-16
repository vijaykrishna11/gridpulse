"""Open-Meteo *historical forecast* client.

Design constraint: weather features come from archived model forecasts, never
from the reanalysis/observation archive. Feeding observed temperature into a
day-ahead model is target leakage and would void the EIA benchmark.

Two feeds, same row shape:

* ``hf``: the historical-forecast endpoint. It stitches the *earliest hours* of
  successive model runs, so its lead time is shorter than a day-ahead forecast.
* ``pd1``: the previous-runs endpoint's ``<variable>_previous_day1`` columns,
  the value each model run issued about one day earlier forecast for that hour.
  That matches the lead time of EIA's day-ahead forecast, so the forecaster
  trains on it. Stored under the plain variable names so both feeds share a
  schema. ``gridpulse verify-weather-route`` checks it live before ingest.

Data (c) Open-Meteo.com, CC BY 4.0. Non-commercial use, < 10k calls/day.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from typing import Any

from gridpulse.http import HttpClient
from gridpulse.regions import Region, WeatherPoint
from gridpulse.timeutil import chunk_days, parse_open_meteo_time, to_iso_z

HISTORICAL_FORECAST_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
PREVIOUS_RUNS_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
HOURLY_VARIABLES = (
    "temperature_2m",
    "relative_humidity_2m",
    "dew_point_2m",
    "apparent_temperature",
    "precipitation",
    "cloud_cover",
    "wind_speed_10m",
    "shortwave_radiation",
)
MAX_DAYS_PER_CALL = 31


@dataclass(frozen=True)
class Feed:
    name: str  # short id used on the CLI and in reports
    source: str  # landing-zone source directory
    url: str
    suffix: str  # appended to each variable name in the request

    def request_name(self, var: str) -> str:
        return f"{var}{self.suffix}"


HF = Feed("hf", "open_meteo_hf", HISTORICAL_FORECAST_URL, "")
PD1 = Feed("pd1", "open_meteo_pd1", PREVIOUS_RUNS_URL, "_previous_day1")
FEEDS: dict[str, Feed] = {"weather": HF, "weather_pd1": PD1}


class WeatherContractError(RuntimeError):
    """The Open-Meteo response does not match the assumed contract."""


@dataclass(frozen=True)
class WeatherRow:
    time_utc: str
    region: str
    point_key: str
    grid_lat: float
    grid_lon: float
    values: dict[str, float | None]

    def to_record(self) -> dict[str, Any]:
        return {
            "time_utc": self.time_utc,
            "region": self.region,
            "point_key": self.point_key,
            "grid_lat": self.grid_lat,
            "grid_lon": self.grid_lon,
            **self.values,
        }


def parse_response(
    payload: Any, region: Region, point: WeatherPoint, feed: Feed = HF
) -> list[WeatherRow]:
    if not isinstance(payload, dict):
        raise WeatherContractError("payload is not a JSON object")
    if payload.get("error"):
        raise WeatherContractError(f"API error: {payload.get('reason')}")
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict) or not isinstance(hourly.get("time"), list):
        raise WeatherContractError("payload has no hourly.time array")
    times: list[Any] = hourly["time"]
    columns: dict[str, list[Any]] = {}
    for var in HOURLY_VARIABLES:
        name = feed.request_name(var)
        col = hourly.get(name)
        if not isinstance(col, list) or len(col) != len(times):
            raise WeatherContractError(f"hourly.{name} missing or wrong length")
        columns[var] = col
    try:
        grid_lat = float(payload["latitude"])
        grid_lon = float(payload["longitude"])
    except (KeyError, TypeError, ValueError) as exc:
        raise WeatherContractError("payload missing latitude/longitude") from exc
    rows: list[WeatherRow] = []
    for i, raw_time in enumerate(times):
        values = {var: (None if col[i] is None else float(col[i])) for var, col in columns.items()}
        rows.append(
            WeatherRow(
                time_utc=to_iso_z(parse_open_meteo_time(str(raw_time))),
                region=region.code,
                point_key=point.key(region.code),
                grid_lat=grid_lat,
                grid_lon=grid_lon,
                values=values,
            )
        )
    return rows


class OpenMeteoClient:
    def __init__(self, http: HttpClient, feed: Feed = HF) -> None:
        self._http = http
        self.feed = feed
        self.calls = 0

    def params(self, point: WeatherPoint, start: date, end: date) -> list[tuple[str, Any]]:
        return [
            ("latitude", point.lat),
            ("longitude", point.lon),
            ("start_date", start.isoformat()),
            ("end_date", end.isoformat()),
            ("hourly", ",".join(self.feed.request_name(v) for v in HOURLY_VARIABLES)),
            ("timezone", "UTC"),
            ("temperature_unit", "celsius"),
            ("wind_speed_unit", "kmh"),
        ]

    def fetch(self, point: WeatherPoint, start: date, end: date) -> Any:
        self.calls += 1
        return self._http.get_json(self.feed.url, self.params(point, start, end))

    def iter_point(
        self, region: Region, point: WeatherPoint, start: date, end: date
    ) -> Iterator[WeatherRow]:
        for chunk_start, chunk_end in chunk_days(start, end, MAX_DAYS_PER_CALL):
            payload = self.fetch(point, chunk_start, chunk_end)
            yield from parse_response(payload, region, point, self.feed)
