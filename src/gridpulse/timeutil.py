"""UTC-only time helpers. Everything stored by GridPulse is UTC."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

EIA_PERIOD_FMT = "%Y-%m-%dT%H"


def parse_day(value: str) -> date:
    return date.fromisoformat(value)


def iter_days(start: date, end: date) -> Iterator[date]:
    if end < start:
        raise ValueError(f"end {end} is before start {start}")
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def parse_eia_period(value: str) -> datetime:
    """EIA hourly (UTC) periods look like ``2026-12-10T05``. Reject anything else."""
    return datetime.strptime(value, EIA_PERIOD_FMT).replace(tzinfo=UTC)


def parse_open_meteo_time(value: str) -> datetime:
    """Open-Meteo with ``timezone=UTC`` returns ``2026-12-10T05:00``."""
    return datetime.strptime(value, "%Y-%m-%dT%H:%M").replace(tzinfo=UTC)


def to_iso_z(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("naive datetime")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utcnow() -> datetime:
    return datetime.now(UTC)


def chunk_days(start: date, end: date, size: int) -> Iterator[tuple[date, date]]:
    """Split an inclusive day range into inclusive chunks of at most ``size`` days."""
    if size < 1:
        raise ValueError("size must be >= 1")
    cur = start
    while cur <= end:
        stop = min(cur + timedelta(days=size - 1), end)
        yield cur, stop
        cur = stop + timedelta(days=1)
