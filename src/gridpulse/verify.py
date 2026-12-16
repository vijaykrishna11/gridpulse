"""Live contract checks. Run these before trusting any ingested row.

EIA's public API docs do not document the EIA-930 route, its facets or its type
codes, so every assumption in :mod:`gridpulse.eia` is checked here against the
route's own self-describing metadata and a small sample pull.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from gridpulse.eia import (
    DATA_COLUMN,
    EXPECTED_TYPES,
    EXPECTED_UNITS,
    FREQUENCY,
    EiaClient,
    EiaContractError,
)
from gridpulse.http import HttpError
from gridpulse.regions import Region, WeatherPoint
from gridpulse.weather import HOURLY_VARIABLES, OpenMeteoClient


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


@dataclass
class Report:
    command: str
    checks: list[Check] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.checks) and all(c.ok for c in self.checks)

    def add(self, name: str, ok: bool, detail: str) -> None:
        self.checks.append(Check(name, ok, detail))

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "ok": self.ok,
            "checks": [c.__dict__ for c in self.checks],
            "facts": self.facts,
        }

    def to_markdown(self) -> str:
        head = "PASS" if self.ok else "FAIL"
        lines = [f"## `{self.command}`: {head}", "", "| check | result | detail |", "|---|---|---|"]
        for c in self.checks:
            detail = c.detail.replace("|", "\\|")
            lines.append(f"| {c.name} | {'ok' if c.ok else 'FAIL'} | {detail} |")
        return "\n".join(lines) + "\n"


def _ids(items: Any) -> list[str]:
    if not isinstance(items, list):
        return []
    return [str(i.get("id")) for i in items if isinstance(i, dict) and "id" in i]


def verify_eia_route(client: EiaClient, probe_respondent: str, today: date) -> Report:
    report = Report("verify-eia-route")
    try:
        meta = client.route_metadata()
    except EiaContractError as exc:
        report.add("route metadata", False, str(exc))
        return report
    report.add("route metadata", True, f"id={meta.get('id')!r} name={meta.get('name')!r}")

    freqs = _ids(meta.get("frequency"))
    report.facts["frequencies"] = freqs
    report.add("frequency", FREQUENCY in freqs, f"want {FREQUENCY!r}, route offers {freqs}")

    facets = _ids(meta.get("facets"))
    report.facts["facets"] = facets
    for needed in ("respondent", "type"):
        report.add(f"facet {needed}", needed in facets, f"route facets: {facets}")

    data_cols = list(meta.get("data", {}).keys()) if isinstance(meta.get("data"), dict) else []
    report.facts["data_columns"] = data_cols
    report.add("data column", DATA_COLUMN in data_cols, f"route data columns: {data_cols}")

    try:
        type_facet = client.facet_values("type")
    except EiaContractError as exc:
        report.add("type facet values", False, str(exc))
        return report
    types = {str(t.get("id")): str(t.get("name", "")) for t in type_facet}
    report.facts["type_codes"] = types
    for code in EXPECTED_TYPES:
        report.add(f"type {code}", code in types, f"name={types.get(code)!r}")

    probe_day = today - timedelta(days=3)
    try:
        rows = list(
            client.iter_region_data([probe_respondent], list(EXPECTED_TYPES), probe_day, probe_day)
        )
    except EiaContractError as exc:
        report.add("sample rows parse", False, str(exc))
        return report
    by_type = {t: [r for r in rows if r.type == t] for t in EXPECTED_TYPES}
    report.add(
        "sample rows parse",
        bool(rows),
        f"{probe_respondent} {probe_day}: {len(rows)} rows "
        + ", ".join(f"{t}={len(v)}" for t, v in by_type.items()),
    )
    for t, v in by_type.items():
        report.add(f"sample {t} hours", len(v) == 24, f"{len(v)} of 24 hourly rows")
    units = sorted({r.value_units for r in rows})
    report.facts["sample_units"] = units
    report.add("units", units == [EXPECTED_UNITS], f"want [{EXPECTED_UNITS!r}], got {units}")
    numeric = [r for r in rows if r.value_mwh is not None]
    report.add(
        "values numeric and positive",
        bool(numeric) and all(r.value_mwh is not None and r.value_mwh > 0 for r in numeric),
        f"{len(numeric)} non-null of {len(rows)}",
    )
    return report


def validate_regions(client: EiaClient, regions: tuple[Region, ...]) -> Report:
    report = Report("validate-regions")
    try:
        facet = client.facet_values("respondent")
    except EiaContractError as exc:
        report.add("respondent facet", False, str(exc))
        return report
    live = {str(f.get("id")): str(f.get("name", "")) for f in facet}
    report.facts["live_respondent_count"] = len(live)
    report.add("respondent facet", bool(live), f"{len(live)} respondents listed")
    for r in regions:
        found = r.code in live
        report.add(
            f"region {r.code}",
            found,
            f"registry={r.name!r} eia={live.get(r.code)!r}" if found else "not in live facet",
        )
    return report


def _weather_probe(
    report: Report, client: OpenMeteoClient, point: WeatherPoint, day: date, label: str
) -> tuple[dict[str, int], dict[str, Any]] | None:
    """Fetch one day for one point; return non-null counts per variable and the hourly block."""
    feed = client.feed
    try:
        payload = client.fetch(point, day, day)
    except HttpError as exc:
        report.add(f"{feed.name} {label} request", False, str(exc))
        return None
    hourly = payload.get("hourly") if isinstance(payload, dict) else None
    if not isinstance(hourly, dict) or not isinstance(hourly.get("time"), list):
        reason = payload.get("reason") if isinstance(payload, dict) else None
        report.add(f"{feed.name} {label} response", False, f"no hourly.time array ({reason})")
        return None
    counts: dict[str, int] = {}
    for var in HOURLY_VARIABLES:
        col = hourly.get(feed.request_name(var))
        counts[var] = sum(v is not None for v in col) if isinstance(col, list) else -1
    return counts, hourly


def verify_weather_route(
    clients: dict[str, OpenMeteoClient],
    point: WeatherPoint,
    today: date,
    history_days: int = 0,
) -> Report:
    """Check each Open-Meteo feed returns every variable for a recent day.

    Optionally also records how much of a day ``history_days`` ago is filled, which
    tells a backfill how far back a feed reaches. That figure is a fact, not a check.
    """
    report = Report("verify-weather-route")
    probe_day = today - timedelta(days=3)
    report.facts["probe_point"] = [point.lat, point.lon]
    report.facts["probe_day"] = probe_day.isoformat()
    temps: dict[str, list[Any]] = {}
    for name, client in clients.items():
        probed = _weather_probe(report, client, point, probe_day, "recent")
        if probed is None:
            continue
        counts, hourly = probed
        report.facts[f"{name}_non_null_hours"] = counts
        missing = [v for v, n in counts.items() if n < 0]
        report.add(
            f"{client.feed.name} variables present",
            not missing,
            f"requested {len(counts)} variables, missing {missing or 'none'}",
        )
        sparse = [v for v, n in counts.items() if 0 <= n < 24]
        report.add(
            f"{client.feed.name} 24 of 24 hours filled",
            not sparse,
            f"variables with gaps: {sparse or 'none'}",
        )
        temps[name] = list(hourly.get(client.feed.request_name("temperature_2m")) or [])
        if history_days > 0:
            old_day = today - timedelta(days=history_days)
            old = _weather_probe(report, client, point, old_day, "history")
            report.facts[f"{name}_history_{old_day.isoformat()}_non_null_hours"] = (
                old[0] if old else None
            )
    if len(temps) == 2:
        a, b = temps.values()
        differ = sum(
            1 for x, y in zip(a, b, strict=False) if x is not None and y is not None and x != y
        )
        report.facts["temperature_hours_that_differ_between_feeds"] = differ
    return report
