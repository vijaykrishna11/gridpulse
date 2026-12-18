"""The GridPulse asset graph, jobs and (optional) schedules for Dagster.

Paths are resolved from the working directory, which is the repository checkout in
CI and on a laptop. Set ``GRIDPULSE_DBT_DIR`` to point at the dbt project elsewhere.
"""

import json
import os
import re
import shutil
from collections.abc import Iterator, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

from dagster import (
    AssetCheckExecutionContext,
    AssetCheckResult,
    AssetCheckSeverity,
    AssetExecutionContext,
    AssetKey,
    AssetSelection,
    AssetSpec,
    ConfigurableResource,
    Definitions,
    Failure,
    MaterializeResult,
    ScheduleDefinition,
    asset,
    asset_check,
    define_asset_job,
    multi_asset,
)
from dagster_dbt import DbtCliResource, DbtProject, dbt_assets, get_asset_key_for_model

from gridpulse import cli
from gridpulse.timeutil import parse_day, utcnow
from gridpulse.warehouse import MANIFEST_TABLE, RAW_TABLES

DBT_DIR = Path(os.environ.get("GRIDPULSE_DBT_DIR", "dbt")).resolve()
DBT_TARGET = "ci"
RAW_SOURCE = "raw"  # the dbt source name in dbt/models/staging/_sources.yml
RAW_KEYS = [AssetKey([RAW_SOURCE, t.name]) for t in (*RAW_TABLES, MANIFEST_TABLE)]
ALL_SOURCES = "eia,weather,weather_pd1"
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LIST = re.compile(r"^[A-Za-z0-9_]+(,[A-Za-z0-9_]+)*$")


def run_gridpulse(argv: Sequence[str]) -> None:
    """Run one ``gridpulse`` command in-process; a non-zero exit fails the step."""
    rc = cli.main(list(argv))
    if rc != 0:
        raise Failure(f"gridpulse {argv[0]} exited with {rc}")


class Workspace(ConfigurableResource):  # type: ignore[type-arg]
    """Where the run reads and writes, relative to the repository checkout."""

    landing_root: str = "landing"
    reports_dir: str = "reports"
    site_dir: str = "site"


class IngestWindow(ConfigurableResource):  # type: ignore[type-arg]
    """UTC day range to ingest. Empty start/end means the scheduled rolling window:
    the two days before today through today, with one day ahead."""

    start: str = ""
    end: str = ""
    sources: str = ALL_SOURCES
    regions: str = "all"
    ahead_days: int = -1

    def resolve(self) -> dict[str, Any]:
        if bool(self.start) != bool(self.end):
            raise Failure("give both start and end, or neither")
        if self.start:
            start, end = self.start, self.end
            ahead = 0 if self.ahead_days < 0 else self.ahead_days
        else:
            today = utcnow().date()
            start, end = (today - timedelta(days=2)).isoformat(), today.isoformat()
            ahead = 1 if self.ahead_days < 0 else self.ahead_days
        for day in (start, end):
            if not _DAY.match(day):
                raise Failure(f"bad date: {day!r}")
            parse_day(day)
        if start > end:
            raise Failure(f"start {start} is after end {end}")
        if not 0 <= ahead <= 2:
            raise Failure(f"ahead_days must be 0-2, got {ahead}")
        for name, value in (("sources", self.sources), ("regions", self.regions)):
            if not _LIST.match(value):
                raise Failure(f"bad {name}: {value!r}")
        return {
            "start": start,
            "end": end,
            "sources": self.sources,
            "regions": self.regions,
            "ahead_days": ahead,
        }


class ForecastSettings(ConfigurableResource):  # type: ignore[type-arg]
    holdout_days: int = 56
    # Empty: keep the MLflow file store next to the data on the landing branch.
    mlflow_uri: str = ""


# --------------------------------------------------------------------- ingest


@asset(
    group_name="ingest", description="EIA route, region registry and weather feeds checked live."
)
def source_contracts(
    context: AssetExecutionContext, workspace: Workspace, window: IngestWindow
) -> MaterializeResult[None]:
    reports = Path(workspace.reports_dir)
    w = window.resolve()
    run_gridpulse(["verify-eia-route", "--out", str(reports / "verify-eia-route.json")])
    run_gridpulse(["validate-regions", "--out", str(reports / "validate-regions.json")])
    feeds = [s for s in w["sources"].split(",") if s.startswith("weather")]
    if feeds:
        run_gridpulse(
            [
                "verify-weather-route",
                "--feeds",
                ",".join(feeds),
                "--history-days",
                "365",
                "--out",
                str(reports / "verify-weather-route.json"),
            ]
        )
    context.log.info("source contracts hold for %s", w["sources"])
    return MaterializeResult(metadata={"weather_feeds": ",".join(feeds) or "none"})


@asset(
    group_name="ingest",
    deps=[source_contracts],
    description="Raw EIA-930 and Open-Meteo partitions on the `landing` branch.",
)
def landing_zone(workspace: Workspace, window: IngestWindow) -> MaterializeResult[None]:
    w = window.resolve()
    run_gridpulse(
        [
            "ingest",
            "--start",
            w["start"],
            "--end",
            w["end"],
            "--sources",
            w["sources"],
            "--regions",
            w["regions"],
            "--ahead-days",
            str(w["ahead_days"]),
            "--landing-root",
            workspace.landing_root,
        ]
    )
    return MaterializeResult(metadata={k: str(v) for k, v in w.items()})


# ------------------------------------------------------------------ warehouse


@multi_asset(
    specs=[
        AssetSpec(
            key, group_name="warehouse", deps=[landing_zone], description="BigQuery raw table"
        )
        for key in RAW_KEYS
    ],
    name="raw_tables",
)
def raw_tables(workspace: Workspace) -> Iterator[MaterializeResult[None]]:
    out = Path(workspace.reports_dir) / "load-bq.json"
    run_gridpulse(["load-bq", "--landing-root", workspace.landing_root, "--out", str(out)])
    # load-bq writes a list of {"table", "rows_sent", "rows_loaded"}.
    rows: dict[str, int] = {}
    if out.exists():
        rows = {t["table"]: int(t["rows_loaded"]) for t in json.loads(out.read_text())}
    for key in RAW_KEYS:
        name = key.path[-1]
        meta = {"rows_loaded": rows[name]} if name in rows else {}
        yield MaterializeResult(asset_key=key, metadata=meta)


dbt_project = DbtProject(project_dir=DBT_DIR, profiles_dir=DBT_DIR, target=DBT_TARGET)


def _keep_dbt_artifacts(target_path: Path) -> None:
    """Copy the run's artifacts to dbt/target, where the workflows upload them."""
    dest = DBT_DIR / "target"
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("run_results.json", "sources.json", "manifest.json"):
        src = target_path / name
        if src.exists() and src.resolve() != (dest / name).resolve():
            shutil.copyfile(src, dest / name)


@dbt_assets(manifest=dbt_project.manifest_path, project=dbt_project)
def gridpulse_dbt(context: AssetExecutionContext, dbt: DbtCliResource) -> Iterator[Any]:
    """Seeds, staging, intermediate and marts, with every dbt test as an asset check."""
    invocation = dbt.cli(["build"], context=context)
    yield from invocation.stream()
    _keep_dbt_artifacts(invocation.target_path)


@asset_check(
    asset=AssetKey([RAW_SOURCE, "raw_eia930"]),
    blocking=True,
    description="dbt source freshness: fails when the newest raw hour is over 36 h old.",
)
def raw_freshness(context: AssetCheckExecutionContext, dbt: DbtCliResource) -> AssetCheckResult:
    invocation = dbt.cli(
        ["source", "freshness"], manifest=dbt_project.manifest_path, raise_on_error=False
    ).wait()
    _keep_dbt_artifacts(invocation.target_path)
    results = invocation.get_artifact("sources.json").get("results", [])
    status = {r["unique_id"].split(".")[-1]: r["status"] for r in results}
    passed = invocation.is_successful()
    context.log.info("freshness: %s", status)
    return AssetCheckResult(
        passed=passed,
        severity=AssetCheckSeverity.ERROR,
        metadata={name: str(s) for name, s in status.items()},
    )


# ------------------------------------------------------------------- forecast


@asset(
    group_name="forecast",
    deps=[get_asset_key_for_model([gridpulse_dbt], "fct_demand_hourly")],
    description="Gradient-boosting forecast, benchmarked against EIA's day-ahead forecast.",
)
def forecast(workspace: Workspace, settings: ForecastSettings) -> MaterializeResult[None]:
    out_dir = Path(workspace.reports_dir) / "forecast"
    mlflow_uri = settings.mlflow_uri or (
        f"file://{Path(workspace.landing_root).resolve()}/_mlflow/mlruns"
    )
    run_gridpulse(
        [
            "forecast",
            "--holdout-days",
            str(settings.holdout_days),
            "--out-dir",
            str(out_dir),
            "--mlflow-uri",
            mlflow_uri,
        ]
    )
    meta: dict[str, Any] = {}
    metrics = out_dir / "metrics.json"
    if metrics.exists():
        overall = json.loads(metrics.read_text())["benchmark"]["overall"]
        meta = {
            k: float(v)
            for k, v in overall.items()
            if k in {"gridpulse_mape", "eia_mape", "persistence_mape"} and v is not None
        }
    return MaterializeResult(metadata=meta)


@asset(
    group_name="forecast",
    deps=[forecast],
    description="snapshot.json read by the web page, the API and the dashboard.",
)
def serving_snapshot(workspace: Workspace) -> MaterializeResult[None]:
    out = Path(workspace.site_dir) / "data" / "snapshot.json"
    run_gridpulse(
        [
            "snapshot",
            "--forecast-dir",
            str(Path(workspace.reports_dir) / "forecast"),
            "--out",
            str(out),
        ]
    )
    return MaterializeResult(metadata={"path": str(out)})


# ----------------------------------------------------------------- jobs, defs

ingest_job = define_asset_job(
    "ingest_job", selection=AssetSelection.assets(source_contracts, landing_zone)
)
warehouse_job = define_asset_job(
    "warehouse_job",
    selection=AssetSelection.assets(*RAW_KEYS) | AssetSelection.assets(gridpulse_dbt),
)
forecast_job = define_asset_job(
    "forecast_job", selection=AssetSelection.assets(forecast, serving_snapshot)
)
pipeline_job = define_asset_job("pipeline_job", selection=AssetSelection.all())

JOBS = {
    "ingest": ingest_job,
    "warehouse": warehouse_job,
    "forecast": forecast_job,
    "pipeline": pipeline_job,
}

# Production runs are started by GitHub Actions on these same times (there is no
# always-on Dagster daemon in a $0 setup). The schedules are here so `dagster dev`
# on a laptop shows and can run the same cadence; they start switched off.
schedules = [
    ScheduleDefinition(name="ingest_every_3h", job=ingest_job, cron_schedule="23 */3 * * *"),
    ScheduleDefinition(name="forecast_daily", job=forecast_job, cron_schedule="40 16 * * *"),
]

defs = Definitions(
    assets=[source_contracts, landing_zone, raw_tables, gridpulse_dbt, forecast, serving_snapshot],
    asset_checks=[raw_freshness],
    jobs=list(JOBS.values()),
    schedules=schedules,
    resources={
        "workspace": Workspace(),
        "window": IngestWindow(),
        "settings": ForecastSettings(),
        "dbt": DbtCliResource(project_dir=dbt_project, target=DBT_TARGET),
    },
)
