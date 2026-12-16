from __future__ import annotations

from datetime import date

import pytest

from conftest import FakeOpenMeteo, open_meteo_payload
from gridpulse.regions import load_registry
from gridpulse.weather import (
    FEEDS,
    HOURLY_VARIABLES,
    PD1,
    OpenMeteoClient,
    WeatherContractError,
    parse_response,
)

REGION = next(r for r in load_registry() if r.code == "ERCO")
POINT = REGION.points[0]


def test_parse_response() -> None:
    rows = parse_response(
        open_meteo_payload(date(2026, 12, 1), date(2026, 12, 1), 29.76, -95.37), REGION, POINT
    )
    assert len(rows) == 24
    rec = rows[5].to_record()
    assert rec["time_utc"] == "2026-12-01T05:00:00Z"
    assert rec["point_key"] == "ERCO-houston" and rec["region"] == "ERCO"
    assert set(HOURLY_VARIABLES) <= rec.keys()


def test_parse_response_rejects_ragged_columns() -> None:
    payload = open_meteo_payload(date(2026, 12, 1), date(2026, 12, 1), 1, 1)
    payload["hourly"]["temperature_2m"].pop()
    with pytest.raises(WeatherContractError, match="temperature_2m"):
        parse_response(payload, REGION, POINT)


def test_parse_response_api_error() -> None:
    with pytest.raises(WeatherContractError, match="API error"):
        parse_response({"error": True, "reason": "bad"}, REGION, POINT)


def test_client_chunks_long_ranges_and_uses_forecast_endpoint() -> None:
    fake = FakeOpenMeteo()
    client = OpenMeteoClient(fake)
    rows = list(client.iter_point(REGION, POINT, date(2026, 1, 1), date(2026, 3, 1)))
    assert len(rows) == 60 * 24
    assert client.calls == 2
    assert fake.calls[0]["timezone"] == "UTC"
    assert fake.calls[0]["end_date"] == "2026-01-31"


def test_previous_day1_feed_requests_suffixed_names_and_stores_plain_ones() -> None:
    fake = FakeOpenMeteo()
    client = OpenMeteoClient(fake, PD1)
    rows = list(client.iter_point(REGION, POINT, date(2026, 12, 1), date(2026, 12, 1)))
    assert "previous-runs-api" in fake.calls[0]["url"]
    assert "temperature_2m_previous_day1" in fake.calls[0]["hourly"].split(",")
    assert set(HOURLY_VARIABLES) <= rows[0].to_record().keys()
    assert not any(k.endswith("_previous_day1") for k in rows[0].to_record())


def test_previous_day1_feed_rejects_unsuffixed_payload() -> None:
    payload = open_meteo_payload(date(2026, 12, 1), date(2026, 12, 1), 1, 1)
    with pytest.raises(WeatherContractError, match="_previous_day1"):
        parse_response(payload, REGION, POINT, PD1)


def test_feeds_have_distinct_sources() -> None:
    assert len({f.source for f in FEEDS.values()}) == len(FEEDS)
