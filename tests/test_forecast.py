from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from gridpulse import cli, forecast_job
from gridpulse import forecast as fc
from gridpulse.weather import HOURLY_VARIABLES

TZ = {"AAA": "America/New_York", "BBB": "America/Chicago", "CCC": "America/Los_Angeles"}
BASE = {"AAA": 20000.0, "BBB": 5000.0, "CCC": 1200.0}


def synthetic(days: int = 100, future_hours: int = 24, seed: int = 0) -> pd.DataFrame:
    """Demand driven by hour of day and temperature; EIA forecast = truth + 4% noise."""
    rng = np.random.default_rng(seed)
    hours = pd.date_range("2026-01-01", periods=days * 24 + future_hours, freq="h", tz="UTC")
    frames = []
    for region, base in BASE.items():
        local = hours.tz_convert(TZ[region]).tz_localize(None)
        temp = 10 + 12 * np.sin(2 * np.pi * (local.hour - 9) / 24) + rng.normal(0, 2, len(hours))
        demand = base * (1 + 0.15 * np.sin(2 * np.pi * (local.hour - 6) / 24) + 0.01 * temp)
        demand = demand * (1 + rng.normal(0, 0.01, len(hours)))
        eia = demand * (1 + rng.normal(0, 0.04, len(hours)))
        frame = pd.DataFrame(
            {
                "region_code": region,
                "hour_utc": hours,
                "hour_local": local,
                "demand_mwh": demand,
                "eia_forecast_mwh": eia,
            }
        )
        for v in HOURLY_VARIABLES:
            frame[f"d1_{v}"] = temp + rng.normal(0, 0.5, len(hours))
        if future_hours:
            frame.loc[frame.index[-future_hours:], "demand_mwh"] = np.nan
        frames.append(frame)
    return pd.concat(frames, ignore_index=True)


def test_holidays_known_dates() -> None:
    h = fc.us_federal_holidays([2026])
    assert date(2026, 11, 26) in h  # Thanksgiving
    assert date(2026, 5, 25) in h  # Memorial Day
    assert date(2026, 7, 3) in h  # July 4 is a Saturday, observed Friday
    assert date(2026, 1, 19) in h  # MLK
    assert date(2026, 7, 4) not in h


def test_prepare_lags_respect_gaps() -> None:
    raw = synthetic(days=10, future_hours=0)
    # drop a block of hours for one region: lags must point at clock hours, not rows
    raw = raw[~((raw["region_code"] == "AAA") & (raw["hour_utc"].dt.day == 3))]
    frame = fc.prepare(raw)
    aaa = frame[frame["region_code"] == "AAA"].set_index("hour_utc")
    t = pd.Timestamp("2026-01-05T00:00Z")
    assert np.isnan(aaa.loc[t, "lag_48"])  # 48 h earlier is Jan 3, dropped
    assert aaa.loc[t, "lag_72"] == pytest.approx(aaa.loc[t - pd.Timedelta(hours=72), "demand_mwh"])
    assert set(fc.FEATURES) <= set(frame.columns)


def test_prepare_rejects_missing_columns() -> None:
    with pytest.raises(fc.ForecastDataError, match="d1_temperature_2m"):
        fc.prepare(synthetic(days=5).drop(columns=["d1_temperature_2m"]))


def test_split_skips_partial_last_day_and_future() -> None:
    frame = fc.prepare(synthetic(days=60, future_hours=30))
    split = fc.split_holdout(frame, holdout_days=7)
    assert split.holdout_end == pd.Timestamp("2026-03-02T00:00Z")
    assert split.holdout_start == pd.Timestamp("2026-02-23T00:00Z")
    assert split.train["hour_utc"].max() < split.holdout_start
    assert split.train["demand_mwh"].notna().all()


def test_split_needs_history() -> None:
    with pytest.raises(fc.ForecastDataError, match="training rows"):
        fc.split_holdout(fc.prepare(synthetic(days=8, future_hours=0)), holdout_days=7)


def test_scoring_uses_identical_hours() -> None:
    test = pd.DataFrame(
        {
            "region_code": ["AAA"] * 4,
            "hour_utc": pd.date_range("2026-01-01", periods=4, freq="h", tz="UTC"),
            "demand_mwh": [100.0, 100.0, np.nan, 100.0],
            "eia_forecast_mwh": [110.0, np.nan, 100.0, 0.0],
            "gridpulse_mwh": [105.0, 50.0, 100.0, 100.0],
            "lag_168": [100.0, 100.0, 100.0, 100.0],
        }
    )
    score = fc.benchmark(test, ["AAA"]).overall
    assert score.hours_scored == 1  # only the first hour has demand and a positive EIA value
    assert score.gridpulse_mape == pytest.approx(5.0)
    assert score.eia_mape == pytest.approx(10.0)
    assert score.gridpulse_beats_eia_hour_share == pytest.approx(1.0)
    assert score.hours_in_holdout == 24 and score.coverage == pytest.approx(1 / 24)


def test_job_beats_noisy_eia_on_synthetic_data() -> None:
    result = forecast_job.run(synthetic(), holdout_days=14, params={"max_iter": 200})
    o = result.metrics["benchmark"]["overall"]
    assert o["hours_scored"] == 14 * 24 * 3
    assert o["coverage"] == pytest.approx(1.0)
    assert o["gridpulse_mape"] < o["eia_mape"]  # EIA here is truth + 4% noise
    assert len(result.live) == 24 * 3
    assert result.live["gridpulse_mwh"].notna().all()
    assert result.live["demand_mwh"].isna().all()
    assert set(result.metrics["benchmark"]["by_region"]) == set(BASE)


def test_cli_forecast_from_csv_with_mlflow(tmp_path: Path) -> None:
    src = tmp_path / "fct.csv"
    synthetic(days=60).to_csv(src, index=False)
    out = tmp_path / "out"
    args = ["forecast", "--input", str(src), "--holdout-days", "7", "--out-dir", str(out)]
    args += ["--mlflow-uri", (tmp_path / "mlruns").as_uri()]
    assert cli.main(args) == 0
    metrics = json.loads((out / "metrics.json").read_text())
    assert metrics["holdout_days"] == 7
    assert metrics["benchmark"]["overall"]["hours_scored"] == 7 * 24 * 3
    assert (out / "backtest.csv").read_text().startswith("region_code,hour_utc,")
    assert len((out / "live.csv").read_text().splitlines()) == 1 + 24 * 3
    assert any((tmp_path / "mlruns").rglob("meta.yaml"))
