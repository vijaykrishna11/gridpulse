"""Run the forecaster end to end: fetch, backtest, benchmark, live forecast, log.

Two fits per run:

* the *benchmark* model trains only on hours before the holdout window and is
  scored against EIA's day-ahead forecast on the holdout;
* the *live* model trains on every valid hour and forecasts the hours that have
  no actual demand yet (tomorrow, where EIA's forecast and the day-ahead weather
  have already landed).

Outputs land in ``out_dir``: ``metrics.json``, ``backtest.csv``, ``live.csv``, and
an MLflow run in a local file store.
"""

from __future__ import annotations

import json
import logging
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from gridpulse import forecast as fc

log = logging.getLogger("gridpulse.forecast")

OUTPUT_COLUMNS = (
    "region_code",
    "hour_utc",
    "demand_mwh",
    "eia_forecast_mwh",
    "gridpulse_mwh",
)


def fct_query(project: str, dataset: str = "gridpulse_marts") -> str:
    cols = ", ".join(c for c in fc.REQUIRED_COLUMNS)
    return (
        f"select {cols} from `{project}.{dataset}.fct_demand_hourly` "  # noqa: S608 - identifiers from config, no user text
        "order by region_code, hour_utc"
    )


def read_csv(path: str) -> pd.DataFrame:
    return pd.read_csv(path)


def fetch_bigquery(project: str, location: str) -> pd.DataFrame:
    from google.cloud import bigquery  # noqa: PLC0415 - optional [warehouse] extra

    client = bigquery.Client(project=project, location=location)
    job_config = bigquery.QueryJobConfig(maximum_bytes_billed=1_000_000_000)
    job = client.query(fct_query(project), job_config=job_config)
    frame = job.result().to_dataframe()
    log.info("fetched %d rows, %s bytes processed", len(frame), job.total_bytes_processed)
    frame.attrs["bytes_processed"] = int(job.total_bytes_processed or 0)
    return frame


@dataclass
class JobResult:
    metrics: dict[str, Any]
    backtest: pd.DataFrame
    live: pd.DataFrame


def run(raw: pd.DataFrame, holdout_days: int, params: dict[str, Any] | None = None) -> JobResult:
    frame = fc.prepare(raw)
    regions = sorted(frame["region_code"].unique())
    split = fc.split_holdout(frame, holdout_days)

    scales = fc.region_scales(split.train)
    bench_model = fc.fit(split.train, scales, params)
    test = split.test.copy()
    test["gridpulse_mwh"] = fc.predict(bench_model, test, scales)
    bench = fc.benchmark(test, regions)

    all_actual = frame[frame["demand_mwh"].notna()]
    live_scales = fc.region_scales(all_actual)
    live_model = fc.fit(all_actual, live_scales, params)
    last_actual = all_actual["hour_utc"].max()
    future = frame[(frame["hour_utc"] > last_actual)].copy()
    future["gridpulse_mwh"] = fc.predict(live_model, future, live_scales)

    metrics: dict[str, Any] = {
        "benchmark": bench.to_dict(),
        "holdout_start_utc": split.holdout_start.isoformat(),
        "holdout_end_utc": split.holdout_end.isoformat(),
        "holdout_days": holdout_days,
        "train_rows": len(split.train),
        "train_start_utc": split.train["hour_utc"].min().isoformat(),
        "benchmark_model_iterations": int(bench_model.n_iter_),
        "live_model_train_rows": len(all_actual),
        "live_model_iterations": int(live_model.n_iter_),
        "last_actual_hour_utc": last_actual.isoformat(),
        "live_hours_forecast": int(future["gridpulse_mwh"].notna().sum()),
        "features": list(fc.FEATURES),
        "params": {**fc.DEFAULT_PARAMS, **(params or {})},
        "regions": regions,
    }
    return JobResult(
        metrics, test.loc[:, list(OUTPUT_COLUMNS)], future.loc[:, list(OUTPUT_COLUMNS)]
    )


def _csv(frame: pd.DataFrame, path: Path) -> None:
    out = frame.copy()
    out["hour_utc"] = out["hour_utc"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    out.sort_values(["region_code", "hour_utc"]).to_csv(
        path, index=False, float_format="%.1f", lineterminator="\n"
    )


def write_outputs(result: JobResult, out_dir: Path, extra: dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    metrics = {**result.metrics, **extra}
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=2, sort_keys=True) + "\n")
    _csv(result.backtest, out_dir / "backtest.csv")
    _csv(result.live, out_dir / "live.csv")


def log_mlflow(result: JobResult, out_dir: Path, tracking_uri: str, run_name: str) -> str:
    # MLflow 3 puts the file store in maintenance mode and refuses it unless this
    # opt-out is set. The brief asks for a file store (plain files that can sit
    # next to the data in git); a sqlite backend is the migration path.
    os.environ.setdefault("MLFLOW_ALLOW_FILE_STORE", "true")
    import mlflow  # noqa: PLC0415 - optional [forecast] extra

    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment("gridpulse-day-ahead")
    m = result.metrics
    with mlflow.start_run(run_name=run_name) as active:
        mlflow.log_params({f"hgb_{k}": v for k, v in m["params"].items()})
        mlflow.log_params(
            {
                "holdout_days": m["holdout_days"],
                "holdout_start_utc": m["holdout_start_utc"],
                "train_rows": m["train_rows"],
                "features": ",".join(m["features"]),
            }
        )
        overall = m["benchmark"]["overall"]
        mlflow.log_metrics(
            {k: v for k, v in overall.items() if isinstance(v, int | float) and not math.isnan(v)}
        )
        for region, score in m["benchmark"]["by_region"].items():
            for key in ("gridpulse_mape", "eia_mape", "coverage"):
                val = score[key]
                if not math.isnan(val):
                    mlflow.log_metric(f"{region}_{key}", val)
        for name in ("metrics.json", "backtest.csv", "live.csv"):
            mlflow.log_artifact(str(out_dir / name))
        return str(active.info.run_id)
