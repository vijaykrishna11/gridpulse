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
from gridpulse.regions import Region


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
