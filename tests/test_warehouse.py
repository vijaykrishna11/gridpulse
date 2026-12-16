from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import pytest

from conftest import FakeEia, FakeOpenMeteo, eia_rows
from gridpulse import cli
from gridpulse.eia import EiaClient
from gridpulse.ingest import (
    build_manifest,
    ingest_eia,
    ingest_weather,
    write_manifest,
    write_revisions,
)
from gridpulse.landing import eia_partition_key, encode_ndjson_gz
from gridpulse.regions import load_registry, select_regions
from gridpulse.seeds import render_seeds
from gridpulse.storage import MemoryStorage
from gridpulse.warehouse import MANIFEST_TABLE, RAW_TABLES, Field, load_all
from gridpulse.weather import OpenMeteoClient

REGIONS = select_regions(load_registry(), "ERCO")
DAY = date(2026, 12, 1)


class FakeLoader:
    def __init__(self, drop: int = 0) -> None:
        self.datasets: list[str] = []
        self.tables: dict[str, tuple[Sequence[Field], list[dict[str, object]]]] = {}
        self.drop = drop

    def ensure_dataset(self, dataset: str) -> None:
        self.datasets.append(dataset)

    def replace_table(
        self, dataset: str, table: str, schema: Sequence[Field], ndjson: bytes
    ) -> int:
        rows = [json.loads(line) for line in ndjson.decode().splitlines()]
        names = {f[0] for f in schema}
        for r in rows:  # behave like BigQuery with ignore_unknown_values=False
            assert set(r) <= names, set(r) - names
            for name, _, mode in schema:
                if mode == "REQUIRED":
                    assert r.get(name) is not None, (table, name)
        self.tables[table] = (schema, rows)
        return max(len(rows) - self.drop, 0)


def _landing(restate: bool = False) -> MemoryStorage:
    store = MemoryStorage()
    data = eia_rows(["ERCO"], ["D", "DF"], DAY)
    s, _ = ingest_eia(
        EiaClient(FakeEia(data), "test-key"),
        store,
        REGIONS,
        ["D", "DF"],
        DAY,
        DAY,
        run_id="r1",
        ingested_at="2026-12-02T00:00:00Z",
    )
    ws = ingest_weather(
        OpenMeteoClient(FakeOpenMeteo()),
        store,
        REGIONS,
        DAY,
        DAY,
        run_id="r1",
        ingested_at="2026-12-02T00:00:00Z",
    )
    write_manifest(
        store,
        build_manifest(
            run_id="r1",
            started_at="2026-12-02T00:00:00Z",
            params={"start": "x", "end": "y", "regions": []},
            sources={"eia930": s, "open_meteo_hf": ws},
            revisions_object=None,
        ),
    )
    if restate:
        data[0]["value"] = "1"
        _, revs = ingest_eia(
            EiaClient(FakeEia(data), "test-key"),
            store,
            REGIONS,
            ["D", "DF"],
            DAY,
            DAY,
            run_id="r2",
            ingested_at="2026-12-03T00:00:00Z",
        )
        write_revisions(store, revs, run_id="r2", day="2026-12-03")
    return store


def test_load_all_full_refresh_every_table() -> None:
    loader = FakeLoader()
    results = {r.table: r.rows_loaded for r in load_all(_landing(restate=True), loader, "ds")}
    assert loader.datasets == ["ds"]
    assert results == {
        "raw_eia930": 48,
        "raw_weather_point": 72,
        "raw_weather_point_pd1": 0,
        "raw_eia930_revisions": 1,
        "raw_ingest_runs": 1,
    }


def test_empty_tables_still_replaced() -> None:
    loader = FakeLoader()
    load_all(_landing(), loader, "ds")
    assert loader.tables["raw_eia930_revisions"][1] == []


def test_row_count_mismatch_fails_loudly() -> None:
    with pytest.raises(RuntimeError, match="BigQuery loaded"):
        load_all(_landing(), FakeLoader(drop=1), "ds")


def test_unknown_fields_rejected() -> None:
    store = MemoryStorage()
    store.write(eia_partition_key("D", "ERCO", "2026-12-01"), encode_ndjson_gz([{"surprise": 1}]))
    with pytest.raises(ValueError, match="surprise"):
        load_all(store, FakeLoader(), "ds")


def test_table_names_unique() -> None:
    names = [t.name for t in (*RAW_TABLES, MANIFEST_TABLE)]
    assert len(names) == len(set(names))


def test_committed_seeds_match_registry() -> None:
    seeds = Path(__file__).resolve().parents[1] / "dbt" / "seeds"
    for name, text in render_seeds(load_registry()).items():
        assert (seeds / name).read_text(encoding="utf-8") == text, f"{name} stale"


def test_export_seeds_check(tmp_path: Path) -> None:
    assert cli.main(["export-seeds", "--out", str(tmp_path), "--check"]) == 1
    assert cli.main(["export-seeds", "--out", str(tmp_path)]) == 0
    assert cli.main(["export-seeds", "--out", str(tmp_path), "--check"]) == 0


def test_load_bq_requires_project(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GCP_PROJECT_ID", raising=False)
    assert cli.main(["load-bq"]) == 2
