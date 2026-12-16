from __future__ import annotations

from datetime import date

import pytest

from conftest import FakeEia, eia_rows
from gridpulse.eia import EiaClient, EiaContractError, parse_row


def test_parse_row_normalises() -> None:
    row = parse_row(
        {
            "period": "2026-12-10T05",
            "respondent": "ERCO",
            "respondent-name": "ERCOT",
            "type": "D",
            "type-name": "Demand",
            "value": "45123",
            "value-units": "megawatthours",
        }
    )
    assert row.period_utc == "2026-12-10T05:00:00Z"
    assert row.value_mwh == 45123.0
    assert row.key() == ("ERCO", "D", "2026-12-10T05:00:00Z")


def test_parse_row_null_value() -> None:
    row = parse_row({"period": "2026-12-10T05", "respondent": "X", "type": "D", "value": None})
    assert row.value_mwh is None


@pytest.mark.parametrize(
    "raw",
    [
        {"respondent": "X", "type": "D", "value": 1},
        {"period": "2026-12-10T05", "respondent": "X", "type": "D", "value": "n/a"},
        {"period": "2026-12-10", "respondent": "X", "type": "D", "value": 1},
    ],
)
def test_parse_row_rejects(raw: dict[str, object]) -> None:
    with pytest.raises(EiaContractError):
        parse_row(raw)


def test_paging_covers_all_rows_with_stable_sort() -> None:
    day = date(2026, 12, 10)
    fake = FakeEia(eia_rows(["ERCO", "CISO"], ["D", "DF"], day))
    client = EiaClient(fake, "test-key")
    rows = list(client.iter_region_data(["ERCO", "CISO"], ["D", "DF"], day, day, page_size=10))
    assert len(rows) == 96
    assert len({r.key() for r in rows}) == 96
    assert len(fake.calls) == 10  # ceil(96/10)
    _, params = fake.calls[0]
    assert params["frequency"] == ["hourly"]
    assert params["data[0]"] == ["value"]
    assert params["start"] == ["2026-12-10T00"] and params["end"] == ["2026-12-10T23"]
    assert params["sort[0][column]"] == ["period"]
    assert client.last_api_version == "2.1.x"


def test_empty_result_makes_one_call() -> None:
    fake = FakeEia([])
    rows = list(
        EiaClient(fake, "test-key").iter_region_data(
            ["ERCO"], ["D"], date(2026, 1, 1), date(2026, 1, 1)
        )
    )
    assert rows == [] and len(fake.calls) == 1


class ErrorHttp:
    def get_json(self, url: str, params: object) -> object:
        return {"error": "invalid api_key"}


def test_api_error_payload_raises() -> None:
    with pytest.raises(EiaContractError, match="API error"):
        EiaClient(ErrorHttp(), "k").route_metadata()


def test_empty_key_rejected() -> None:
    with pytest.raises(ValueError, match="EIA_API_KEY"):
        EiaClient(FakeEia([]), "")


def test_page_size_bounds() -> None:
    client = EiaClient(FakeEia([]), "test-key")
    with pytest.raises(ValueError):
        list(client.iter_region_data(["ERCO"], ["D"], date(2026, 1, 1), date(2026, 1, 1), 5001))
