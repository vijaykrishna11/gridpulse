from __future__ import annotations

import json
from datetime import date

import pytest

from conftest import FakeEia, FakeOpenMeteo, eia_rows
from gridpulse.eia import EiaClient
from gridpulse.ingest import (
    build_manifest,
    ingest_eia,
    ingest_weather,
    manifest_markdown,
    new_run_id,
    write_manifest,
    write_revisions,
)
from gridpulse.landing import decode_ndjson_gz
from gridpulse.regions import load_registry, select_regions
from gridpulse.storage import MemoryStorage
from gridpulse.weather import OpenMeteoClient

REGIONS = select_regions(load_registry(), "ERCO,CISO")
D1, D2 = date(2026, 12, 9), date(2026, 12, 10)


def _data(base: float = 1000.0) -> list[dict[str, object]]:
    return eia_rows(["ERCO", "CISO"], ["D", "DF"], D1, base) + eia_rows(
        ["ERCO", "CISO"], ["D", "DF"], D2, base
    )


def test_eia_ingest_partitions_and_coverage() -> None:
    store = MemoryStorage()
    summary, revs = ingest_eia(
        EiaClient(FakeEia(_data()), "test-key"),
        store,
        REGIONS,
        ["D", "DF"],
        D1,
        D2,
        run_id="r1",
        ingested_at="t1",
    )
    assert summary.rows == 192 and summary.extra["expected_rows"] == 192
    assert summary.partitions == {"created": 8}
    assert revs == []
    assert summary.extra["rows_by_type_respondent"]["DF"]["ERCO"] == 48
    key = "source=eia930/type=D/respondent=ERCO/date=2026-12-10/data.ndjson.gz"
    rows = decode_ndjson_gz(store.objects[key])
    assert len(rows) == 24 and rows[0]["value_mwh"] == 1000.0


def test_eia_replay_is_idempotent() -> None:
    store = MemoryStorage()
    client = EiaClient(FakeEia(_data()), "test-key")
    ingest_eia(client, store, REGIONS, ["D", "DF"], D1, D2, run_id="r1", ingested_at="t1")
    snapshot = dict(store.objects)
    summary, revs = ingest_eia(
        client, store, REGIONS, ["D", "DF"], D1, D2, run_id="r2", ingested_at="t2"
    )
    assert summary.partitions == {"unchanged": 8} and revs == []
    assert store.objects == snapshot


def test_eia_restatement_is_tracked() -> None:
    store = MemoryStorage()
    ingest_eia(
        EiaClient(FakeEia(_data()), "test-key"),
        store,
        REGIONS,
        ["D", "DF"],
        D1,
        D2,
        run_id="r1",
        ingested_at="t1",
    )
    restated = _data()
    for r in restated:
        if (
            r["respondent"] == "ERCO"
            and r["type"] == "D"
            and str(r["period"]).startswith("2026-12-09T0")
        ):
            r["value"] = "999999"
    summary, revs = ingest_eia(
        EiaClient(FakeEia(restated), "test-key"),
        store,
        REGIONS,
        ["D", "DF"],
        D1,
        D2,
        run_id="r2",
        ingested_at="t2",
    )
    assert summary.partitions == {"revised": 1, "unchanged": 7}
    assert summary.revisions == {"changed": 10}
    assert {r["new_value_mwh"] for r in revs} == {999999.0}
    key = write_revisions(store, revs, run_id="r2", day="2026-12-16")
    assert key is not None and len(decode_ndjson_gz(store.objects[key])) == 10


def test_eia_duplicate_rows_dropped() -> None:
    data = _data()
    store = MemoryStorage()
    summary, _ = ingest_eia(
        EiaClient(FakeEia(data + data[:3]), "test-key"),
        store,
        REGIONS,
        ["D", "DF"],
        D1,
        D2,
        run_id="r1",
        ingested_at="t1",
    )
    assert summary.extra["duplicates_dropped"] == 3 and summary.rows == 192


def test_weather_ingest_and_replay() -> None:
    store = MemoryStorage()
    client = OpenMeteoClient(FakeOpenMeteo())
    s1 = ingest_weather(client, store, REGIONS, D1, D2, run_id="r1", ingested_at="t1")
    points = sum(len(r.points) for r in REGIONS)
    assert s1.partitions == {"created": 2 * points} and s1.rows == 48 * points
    s2 = ingest_weather(client, store, REGIONS, D1, D2, run_id="r2", ingested_at="t2")
    assert s2.partitions == {"unchanged": 2 * points}


def test_manifest_and_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/gridpulse")
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    assert new_run_id() == "gh-42-2"
    store = MemoryStorage()
    summary, _ = ingest_eia(
        EiaClient(FakeEia(_data()), "test-key"),
        store,
        REGIONS,
        ["D", "DF"],
        D1,
        D2,
        run_id="gh-42-2",
        ingested_at="t1",
    )
    m = build_manifest(
        run_id="gh-42-2",
        started_at="2026-12-16T00:00:00Z",
        params={"start": "2026-12-09", "end": "2026-12-10", "regions": ["ERCO"]},
        sources={"eia930": summary},
        revisions_object=None,
    )
    assert m["github_run_url"] == "https://github.com/o/gridpulse/actions/runs/42"
    key = write_manifest(store, m)
    assert key == "_manifests/date=2026-12-16/run=gh-42-2.json"
    assert json.loads(store.objects[key])["sources"]["eia930"]["rows"] == 192
    md = manifest_markdown(m)
    assert "| eia930 | 192 |" in md and "expected rows: 192" in md


def test_local_run_id_without_github(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    assert new_run_id().startswith("local-")
