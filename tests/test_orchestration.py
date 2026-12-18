"""Dagster definitions: graph shape and job wiring, with every gridpulse step stubbed.

No network and no BigQuery: ``run_gridpulse`` is replaced by a recorder, and dbt is
only parsed (``dbt parse`` needs no warehouse connection).
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

pytest.importorskip("dagster")
pytest.importorskip("dagster_dbt")

from gridpulse.orchestration import __main__ as runner

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def defs_module() -> Iterator[ModuleType]:
    os.environ.setdefault("GCP_PROJECT_ID", "ci-parse-only")
    os.environ["GRIDPULSE_DBT_DIR"] = str(ROOT / "dbt")
    runner.dbt_parse(ROOT / "dbt")
    import gridpulse.orchestration.definitions as d  # noqa: PLC0415 - needs the manifest

    yield d


@pytest.fixture
def calls(defs_module: ModuleType, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    seen: list[list[str]] = []

    def fake(argv: Sequence[str]) -> None:
        seen.append(list(argv))
        if argv[0] == "forecast":
            out = Path(argv[argv.index("--out-dir") + 1])
            out.mkdir(parents=True, exist_ok=True)
            overall = {"gridpulse_mape": 6.0, "eia_mape": 8.9, "persistence_mape": 9.4}
            (out / "metrics.json").write_text(json.dumps({"benchmark": {"overall": overall}}))

    monkeypatch.setattr(defs_module, "run_gridpulse", fake)
    return seen


def _parents(d: ModuleType) -> dict[str, set[str]]:
    graph = d.defs.resolve_asset_graph()
    return {
        k.to_user_string(): {p.to_user_string() for p in graph.get(k).parent_keys}
        for k in graph.get_all_asset_keys()
    }


def test_graph_lineage(defs_module: ModuleType) -> None:
    parents = _parents(defs_module)
    assert parents["landing_zone"] == {"source_contracts"}
    for raw in ("raw_eia930", "raw_weather_point", "raw_weather_point_pd1", "raw_ingest_runs"):
        assert parents[f"raw/{raw}"] == {"landing_zone"}
    assert "raw/raw_eia930" in parents["staging/stg_eia930"]
    assert parents["forecast"] == {"marts/fct_demand_hourly"}
    assert parents["serving_snapshot"] == {"forecast"}


def test_jobs_and_checks(defs_module: ModuleType) -> None:
    d = defs_module
    assert set(d.JOBS) == set(runner.JOB_NAMES)
    for job in d.JOBS.values():
        d.defs.resolve_job_def(job.name)
    checks = {c.to_user_string() for c in d.defs.resolve_asset_graph().asset_check_keys}
    assert "raw/raw_eia930:raw_freshness" in checks
    # dbt tests on models arrive as asset checks too.
    assert any(c.startswith("marts/fct_demand_hourly:") for c in checks)


def _run(d: ModuleType, job: str, tmp_path: Path, **window: Any) -> Any:
    args = runner.build_parser().parse_args(
        [
            "run",
            job,
            "--landing-root",
            str(tmp_path / "landing"),
            "--reports-dir",
            str(tmp_path / "reports"),
            "--site-dir",
            str(tmp_path / "site"),
            *[x for k, v in window.items() for x in (f"--{k.replace('_', '-')}", str(v))],
        ]
    )
    job_def = d.defs.resolve_job_def(d.JOBS[job].name)
    return job_def.execute_in_process(run_config=runner.run_config(args))


def test_ingest_job_range(defs_module: ModuleType, calls: list[list[str]], tmp_path: Path) -> None:
    result = _run(defs_module, "ingest", tmp_path, start="2026-12-01", end="2026-12-03")
    assert result.success
    commands = [c[0] for c in calls]
    assert commands[:3] == ["verify-eia-route", "validate-regions", "verify-weather-route"]
    ingest = calls[-1]
    assert ingest[0] == "ingest"
    assert ingest[ingest.index("--start") + 1] == "2026-12-01"
    assert ingest[ingest.index("--ahead-days") + 1] == "0"
    assert ingest[ingest.index("--landing-root") + 1] == str(tmp_path / "landing")


def test_ingest_job_rolling_window(
    defs_module: ModuleType, calls: list[list[str]], tmp_path: Path
) -> None:
    assert _run(defs_module, "ingest", tmp_path).success
    ingest = calls[-1]
    start, end = ingest[ingest.index("--start") + 1], ingest[ingest.index("--end") + 1]
    assert start < end
    assert ingest[ingest.index("--ahead-days") + 1] == "1"


def test_ingest_job_rejects_bad_window(
    defs_module: ModuleType, calls: list[list[str]], tmp_path: Path
) -> None:
    with pytest.raises(Exception, match=r"bad date|after end"):
        _run(defs_module, "ingest", tmp_path, start="2026-12-05", end="2026-12-01")
    assert calls == []


def test_forecast_job(defs_module: ModuleType, calls: list[list[str]], tmp_path: Path) -> None:
    result = _run(defs_module, "forecast", tmp_path, holdout_days=28)
    assert result.success
    assert [c[0] for c in calls] == ["forecast", "snapshot"]
    fc = calls[0]
    assert fc[fc.index("--holdout-days") + 1] == "28"
    assert fc[fc.index("--mlflow-uri") + 1].endswith("/landing/_mlflow/mlruns")
    meta = result.asset_materializations_for_node("forecast")[0].metadata
    assert meta["gridpulse_mape"].value == 6.0
