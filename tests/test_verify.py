from __future__ import annotations

from datetime import date, timedelta

from conftest import FakeEia, eia_rows
from gridpulse.eia import EiaClient
from gridpulse.regions import load_registry, select_regions
from gridpulse.verify import validate_regions, verify_eia_route

TODAY = date(2026, 12, 16)
PROBE_DAY = TODAY - timedelta(days=3)


def _fake() -> FakeEia:
    return FakeEia(eia_rows(["ERCO"], ["D", "DF"], PROBE_DAY))


def test_verify_passes_on_expected_contract() -> None:
    report = verify_eia_route(EiaClient(_fake(), "test-key"), "ERCO", TODAY)
    failed = [c for c in report.checks if not c.ok]
    assert report.ok, failed
    assert report.facts["type_codes"]["DF"] == "Day-ahead demand forecast"
    assert "PASS" in report.to_markdown()


def test_verify_fails_when_df_missing() -> None:
    fake = _fake()
    fake.types = [t for t in fake.types if t["id"] != "DF"]
    report = verify_eia_route(EiaClient(fake, "test-key"), "ERCO", TODAY)
    assert not report.ok
    assert any(c.name == "type DF" and not c.ok for c in report.checks)


def test_verify_fails_when_frequency_renamed() -> None:
    fake = _fake()
    fake.metadata["frequency"] = [{"id": "local-hourly"}]
    assert not verify_eia_route(EiaClient(fake, "test-key"), "ERCO", TODAY).ok


def test_verify_fails_on_short_sample() -> None:
    fake = FakeEia(eia_rows(["ERCO"], ["D", "DF"], PROBE_DAY)[:30])
    report = verify_eia_route(EiaClient(fake, "test-key"), "ERCO", TODAY)
    assert not report.ok


def test_validate_regions_flags_unknown_codes() -> None:
    regions = select_regions(load_registry(), "ERCO,CISO,MISO")
    report = validate_regions(EiaClient(_fake(), "test-key"), regions)
    status = {c.name: c.ok for c in report.checks}
    assert status["region ERCO"] and status["region CISO"] and not status["region MISO"]
    assert not report.ok
