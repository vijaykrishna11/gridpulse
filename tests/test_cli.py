from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from conftest import FakeEia, FakeOpenMeteo, eia_rows
from gridpulse import cli


class Router:
    def __init__(self, eia: FakeEia, weather: FakeOpenMeteo) -> None:
        self.eia, self.weather = eia, weather

    def get_json(self, url: str, params: Any) -> Any:
        return (self.weather if "open-meteo" in url else self.eia).get_json(url, params)


@pytest.fixture
def router(monkeypatch: pytest.MonkeyPatch) -> Router:
    probe = datetime.now(UTC).date() - timedelta(days=3)
    r = Router(
        FakeEia(
            eia_rows(["ERCO"], ["D", "DF"], probe)
            + eia_rows(["ERCO"], ["D", "DF"], date(2026, 12, 1))
        ),
        FakeOpenMeteo(),
    )
    monkeypatch.setattr(cli, "RequestsHttpClient", lambda *a, **k: r)
    monkeypatch.setenv("EIA_API_KEY", "test-key")
    return r


def test_missing_key_exits_cleanly(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("EIA_API_KEY", raising=False)
    assert cli.main(["validate-regions"]) == 2
    assert "EIA_API_KEY is not set" in capsys.readouterr().err


def test_regions_lists_registry(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["regions"]) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == 20


def test_verify_writes_report_and_summary(
    router: Router, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    out = tmp_path / "reports" / "verify.json"
    assert cli.main(["verify-eia-route", "--out", str(out)]) == 0
    assert json.loads(out.read_text())["ok"] is True
    assert "verify-eia-route" in summary.read_text()


def test_validate_regions_fails_for_unlisted_codes(router: Router) -> None:
    assert cli.main(["validate-regions"]) == 1  # fake only lists ERCO, CISO, PJM


def test_ingest_end_to_end(router: Router, tmp_path: Path) -> None:
    root = tmp_path / "landing"
    args = [
        "ingest",
        "--start",
        "2026-12-01",
        "--end",
        "2026-12-01",
        "--regions",
        "ERCO",
        "--landing-root",
        str(root),
    ]
    assert cli.main(args) == 0
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
    assert "source=eia930/type=DF/respondent=ERCO/date=2026-12-01/data.ndjson.gz" in files
    assert sum(f.startswith("source=open_meteo_hf/") for f in files) == 3
    (manifest,) = [f for f in files if f.startswith("_manifests/")]
    m = json.loads((root / manifest).read_text())
    assert m["sources"]["eia930"]["rows"] == 48 and m["sources"]["eia930"]["requests"] == 1
    assert m["sources"]["open_meteo_hf"]["requests"] == 3
    before = {f: (root / f).read_bytes() for f in files if not f.startswith("_manifests/")}
    assert cli.main(args) == 0
    after = {f: (root / f).read_bytes() for f in before}
    assert before == after  # replay: byte-identical data partitions


def test_ingest_rejects_reversed_range(router: Router) -> None:
    with pytest.raises(SystemExit):
        cli.main(["ingest", "--start", "2026-12-02", "--end", "2026-12-01"])


def test_ingest_previous_day1_feed(router: Router, tmp_path: Path) -> None:
    root = tmp_path / "landing"
    args = ["ingest", "--start", "2026-12-01", "--end", "2026-12-01", "--regions", "ERCO"]
    args += ["--sources", "weather_pd1", "--landing-root", str(root)]
    assert cli.main(args) == 0
    files = [p.relative_to(root).as_posix() for p in root.rglob("*.gz")]
    assert sum(f.startswith("source=open_meteo_pd1/") for f in files) == 3
    assert not any(f.startswith(("source=open_meteo_hf/", "source=eia930/")) for f in files)


def test_verify_weather_route(router: Router, tmp_path: Path) -> None:
    out = tmp_path / "w.json"
    args = ["verify-weather-route", "--history-days", "365", "--out", str(out)]
    assert cli.main(args) == 0
    report = json.loads(out.read_text())
    assert report["ok"] is True
    assert report["facts"]["temperature_hours_that_differ_between_feeds"] == 0
    hist = [k for k in report["facts"] if "_history_" in k]
    assert len(hist) == 2
    calls = len(router.weather.calls)
    assert calls == 4  # recent + history, per feed


def test_verify_weather_route_flags_missing_variables(
    router: Router, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = router.weather.get_json

    def drop_wind(url: str, params: Any) -> Any:
        payload = real(url, params)
        if "previous-runs-api" in url:
            del payload["hourly"]["wind_speed_10m_previous_day1"]
        return payload

    monkeypatch.setattr(router.weather, "get_json", drop_wind)
    assert cli.main(["verify-weather-route", "--out", str(tmp_path / "w.json")]) == 1
    report = json.loads((tmp_path / "w.json").read_text())
    failed = [c["name"] for c in report["checks"] if not c["ok"]]
    assert failed == ["pd1 variables present"]


def test_verify_weather_route_rejects_unknown_feed(router: Router) -> None:
    with pytest.raises(SystemExit):
        cli.main(["verify-weather-route", "--feeds", "nope"])
