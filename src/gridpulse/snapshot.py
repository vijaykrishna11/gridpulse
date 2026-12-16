"""Build the static snapshot that every serving surface reads.

One JSON document, rebuilt by the daily forecast workflow, published to GitHub
Pages next to a static page. The FastAPI app and the Streamlit app fetch the
same file, so no surface needs cloud credentials and all of them show the same
numbers, each traceable to the Actions run that produced it.
"""

from __future__ import annotations

import csv
import json
import math
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from gridpulse.regions import Region

SNAPSHOT_VERSION = 1
RECENT_HOURS = 7 * 24


def _num(text: str) -> float | None:
    return float(text) if text not in ("", "nan", "NaN") else None


def read_series(path: Path) -> dict[str, list[dict[str, Any]]]:
    """CSV from ``forecast_job.write_outputs`` -> rows per region, sorted by hour."""
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            out[row["region_code"]].append(
                {
                    "hour_utc": row["hour_utc"],
                    "actual_mwh": _num(row["demand_mwh"]),
                    "eia_mwh": _num(row["eia_forecast_mwh"]),
                    "gridpulse_mwh": _num(row["gridpulse_mwh"]),
                }
            )
    for rows in out.values():
        rows.sort(key=lambda r: str(r["hour_utc"]))
    return dict(out)


def _clean(value: Any) -> Any:
    """JSON has no NaN; map it to null recursively."""
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def build(
    metrics: dict[str, Any],
    backtest: dict[str, list[dict[str, Any]]],
    live: dict[str, list[dict[str, Any]]],
    regions: Iterable[Region],
) -> dict[str, Any]:
    bench = metrics["benchmark"]
    region_docs = []
    for r in regions:
        region_docs.append(
            {
                "code": r.code,
                "name": r.name,
                "timezone": r.timezone,
                "benchmark": bench["by_region"].get(r.code),
                "recent": backtest.get(r.code, [])[-RECENT_HOURS:],
                "ahead": live.get(r.code, []),
            }
        )
    doc = {
        "version": SNAPSHOT_VERSION,
        "generated_at": metrics.get("generated_at"),
        "github_run_url": metrics.get("github_run_url"),
        "run_id": metrics.get("run_id"),
        "holdout_start_utc": metrics["holdout_start_utc"],
        "holdout_end_utc": metrics["holdout_end_utc"],
        "last_actual_hour_utc": metrics.get("last_actual_hour_utc"),
        "overall": bench["overall"],
        "regions": region_docs,
        "attribution": [
            "Demand and day-ahead forecast: U.S. EIA Form EIA-930 (public domain).",
            "Weather data by Open-Meteo.com, CC BY 4.0.",
        ],
    }
    cleaned: dict[str, Any] = _clean(doc)
    return cleaned


def write(forecast_dir: Path, out_path: Path, regions: Iterable[Region]) -> dict[str, Any]:
    metrics = json.loads((forecast_dir / "metrics.json").read_text(encoding="utf-8"))
    doc = build(
        metrics,
        read_series(forecast_dir / "backtest.csv"),
        read_series(forecast_dir / "live.csv"),
        regions,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    return doc
