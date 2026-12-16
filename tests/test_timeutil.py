from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from gridpulse.timeutil import chunk_days, iter_days, parse_eia_period, to_iso_z


def test_parse_eia_period() -> None:
    assert parse_eia_period("2026-12-10T05") == datetime(2026, 12, 10, 5, tzinfo=UTC)
    with pytest.raises(ValueError):
        parse_eia_period("2026-12-10T05-06")  # local-hourly style is rejected


def test_iso_z_requires_aware() -> None:
    assert to_iso_z(datetime(2026, 1, 1, tzinfo=UTC)) == "2026-01-01T00:00:00Z"
    with pytest.raises(ValueError, match="naive"):
        to_iso_z(datetime(2026, 1, 1))  # noqa: DTZ001


def test_iter_and_chunk_days() -> None:
    assert len(list(iter_days(date(2026, 12, 1), date(2026, 12, 7)))) == 7
    chunks = list(chunk_days(date(2026, 1, 1), date(2026, 3, 5), 31))
    assert chunks[0] == (date(2026, 1, 1), date(2026, 1, 31))
    assert chunks[-1][1] == date(2026, 3, 5)
    assert sum((b - a).days + 1 for a, b in chunks) == 64
    with pytest.raises(ValueError):
        list(iter_days(date(2026, 1, 2), date(2026, 1, 1)))
