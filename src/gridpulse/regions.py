"""Balancing-authority registry.

The registry is a static, versioned file. Respondent codes are treated as
*claims* until ``gridpulse validate-regions`` confirms each one exists in the
live EIA-930 respondent facet.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from importlib import resources
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class RegistryError(ValueError):
    """Raised when the region registry is malformed."""


@dataclass(frozen=True)
class WeatherPoint:
    id: str
    lat: float
    lon: float
    weight: float

    def key(self, region_code: str) -> str:
        return f"{region_code}-{self.id}"


@dataclass(frozen=True)
class Region:
    code: str
    name: str
    timezone: str
    points: tuple[WeatherPoint, ...]


def _parse_point(raw: dict[str, Any], region_code: str) -> WeatherPoint:
    try:
        point = WeatherPoint(
            id=str(raw["id"]),
            lat=float(raw["lat"]),
            lon=float(raw["lon"]),
            weight=float(raw["weight"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise RegistryError(f"{region_code}: bad weather point {raw!r}") from exc
    if not -90 <= point.lat <= 90 or not -180 <= point.lon <= 180:
        raise RegistryError(f"{region_code}/{point.id}: coordinates out of range")
    if point.weight <= 0:
        raise RegistryError(f"{region_code}/{point.id}: weight must be positive")
    return point


def parse_registry(doc: dict[str, Any]) -> tuple[Region, ...]:
    """Parse and structurally validate a registry document (no network)."""
    raw_regions = doc.get("regions")
    if not isinstance(raw_regions, list) or not raw_regions:
        raise RegistryError("registry must contain a non-empty 'regions' list")
    regions: list[Region] = []
    seen_codes: set[str] = set()
    for raw in raw_regions:
        code = str(raw.get("code", "")).strip()
        if not code or code != code.upper() or not code.isalnum():
            raise RegistryError(f"invalid region code {code!r}")
        if code in seen_codes:
            raise RegistryError(f"duplicate region code {code}")
        seen_codes.add(code)
        tz = str(raw.get("timezone", ""))
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise RegistryError(f"{code}: unknown timezone {tz!r}") from exc
        points = tuple(_parse_point(p, code) for p in raw.get("points", []))
        if not points:
            raise RegistryError(f"{code}: needs at least one weather point")
        if len({p.id for p in points}) != len(points):
            raise RegistryError(f"{code}: duplicate weather point id")
        total = sum(p.weight for p in points)
        if not math.isclose(total, 1.0, abs_tol=1e-6):
            raise RegistryError(f"{code}: weather weights sum to {total}, expected 1.0")
        regions.append(Region(code=code, name=str(raw["name"]), timezone=tz, points=points))
    return tuple(regions)


def load_registry() -> tuple[Region, ...]:
    text = resources.files("gridpulse").joinpath("regions.json").read_text(encoding="utf-8")
    return parse_registry(json.loads(text))


def select_regions(regions: tuple[Region, ...], codes: str | None) -> tuple[Region, ...]:
    """Filter by a comma-separated list of codes; ``None`` or ``"all"`` keeps everything."""
    if codes is None or codes.strip().lower() == "all":
        return regions
    wanted = [c.strip().upper() for c in codes.split(",") if c.strip()]
    by_code = {r.code: r for r in regions}
    unknown = [c for c in wanted if c not in by_code]
    if unknown:
        raise RegistryError(f"unknown region codes: {', '.join(unknown)}")
    return tuple(by_code[c] for c in wanted)
