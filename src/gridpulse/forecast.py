"""Day-ahead demand forecaster and the benchmark against EIA's own forecast.

Leakage rules, in the order they bite:

* Weather features are the ``d1_*`` columns: Open-Meteo previous-runs values
  that a model run issued about a day before the hour. Never the archive.
* Demand lags start at 48 hours. EIA publishes its day-ahead forecast the day
  before; a 24-hour lag for late hours of the target day would be data from
  after that point, so the shortest lag used is 48 hours.
* Per-region scale (median demand) is computed on the training window only.

Scoring rule: GridPulse, EIA and the persistence baseline are scored on exactly
the same hours, those where valid actual demand and a positive EIA forecast both
exist. Coverage (scored hours / holdout hours) is reported per region so a gap
in EIA's data (seen live for PSCO) is visible instead of silently shrinking the
sample.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from gridpulse.weather import HOURLY_VARIABLES

LAGS_H = (48, 72, 168)
WEATHER_FEATURES = tuple(f"d1_{v}" for v in HOURLY_VARIABLES)
CALENDAR_FEATURES = ("hour_of_day", "day_of_week", "month", "is_holiday")
REGION_FEATURE = "region_idx"
FEATURES = (
    REGION_FEATURE,
    *CALENDAR_FEATURES,
    *(f"lag_{h}" for h in LAGS_H),
    *WEATHER_FEATURES,
)
REQUIRED_COLUMNS = (
    "region_code",
    "hour_utc",
    "hour_local",
    "demand_mwh",
    "eia_forecast_mwh",
    *WEATHER_FEATURES,
)
DEFAULT_PARAMS: dict[str, Any] = {
    "max_iter": 600,
    "learning_rate": 0.05,
    "max_leaf_nodes": 63,
    "min_samples_leaf": 40,
    "l2_regularization": 1.0,
    "early_stopping": True,
    "validation_fraction": 0.1,
    "n_iter_no_change": 30,
    "random_state": 0,
}


class ForecastDataError(ValueError):
    """The input frame cannot support a fair train/benchmark split."""


# --------------------------------------------------------------------------- calendar


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(d: date) -> date:
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def us_federal_holidays(years: Iterable[int]) -> set[date]:
    """US federal holidays (observed dates), enough to mark the big load dips."""
    out: set[date] = set()
    for y in years:
        out |= {
            _observed(date(y, 1, 1)),
            _nth_weekday(y, 1, 0, 3),  # MLK
            _nth_weekday(y, 2, 0, 3),  # Presidents
            _last_weekday(y, 5, 0),  # Memorial
            _observed(date(y, 6, 19)),
            _observed(date(y, 7, 4)),
            _nth_weekday(y, 9, 0, 1),  # Labor
            _nth_weekday(y, 10, 0, 2),  # Columbus / Indigenous Peoples
            _observed(date(y, 11, 11)),
            _nth_weekday(y, 11, 3, 4),  # Thanksgiving
            _observed(date(y, 12, 25)),
        }
    return out


# --------------------------------------------------------------------------- features


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """Complete each region's hourly index and add calendar and lag features.

    Lags are taken on a gap-free hourly index, so ``lag_48`` is always the value
    48 clock hours earlier, or NaN where that hour is missing or invalid.
    """
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ForecastDataError(f"input frame lacks columns {missing}")
    frame = df.copy()
    frame["hour_utc"] = pd.to_datetime(frame["hour_utc"], utc=True)
    frame["hour_local"] = pd.to_datetime(frame["hour_local"])
    parts: list[pd.DataFrame] = []
    for region, group in frame.groupby("region_code", sort=True):
        dedup = group.drop_duplicates("hour_utc").set_index("hour_utc").sort_index()
        full = pd.date_range(dedup.index.min(), dedup.index.max(), freq="h")
        g = dedup.reindex(full)
        g.index.name = "hour_utc"
        g["region_code"] = region
        for h in LAGS_H:
            g[f"lag_{h}"] = g["demand_mwh"].shift(h)
        parts.append(g.reset_index())
    out = pd.concat(parts, ignore_index=True)
    # Calendar fields come from local time; reindexed gap rows have none and are
    # dropped below because they carry neither demand nor an EIA forecast.
    out = out[out["hour_local"].notna()].copy()
    local = out["hour_local"]
    holidays = us_federal_holidays(range(local.dt.year.min(), local.dt.year.max() + 1))
    out["hour_of_day"] = local.dt.hour
    out["day_of_week"] = local.dt.day_of_week
    out["month"] = local.dt.month
    out["is_holiday"] = local.dt.date.isin(holidays).astype(int)
    codes = sorted(out["region_code"].unique())
    out[REGION_FEATURE] = out["region_code"].map({c: i for i, c in enumerate(codes)})
    return out.reset_index(drop=True)


def region_scales(train: pd.DataFrame) -> dict[str, float]:
    med = train.dropna(subset=["demand_mwh"]).groupby("region_code")["demand_mwh"].median()
    return {str(k): float(v) for k, v in med.items() if v > 0}


def design_matrix(frame: pd.DataFrame, scales: dict[str, float]) -> pd.DataFrame:
    x = frame.loc[:, list(FEATURES)].astype(float).copy()
    scale = frame["region_code"].map(scales).astype(float)
    for h in LAGS_H:
        x[f"lag_{h}"] = x[f"lag_{h}"] / scale
    return x


# --------------------------------------------------------------------------- model


@dataclass
class Split:
    train: pd.DataFrame
    test: pd.DataFrame
    holdout_start: pd.Timestamp
    holdout_end: pd.Timestamp


def split_holdout(frame: pd.DataFrame, holdout_days: int) -> Split:
    """Last ``holdout_days`` full UTC days with actual demand form the test set."""
    actual = frame.dropna(subset=["demand_mwh"])
    if actual.empty:
        raise ForecastDataError("no valid demand rows")
    last_day = actual["hour_utc"].max().floor("D")
    if actual["hour_utc"].max() < last_day + pd.Timedelta(hours=23):
        last_day -= pd.Timedelta(days=1)  # ignore a partial final day
    end = last_day + pd.Timedelta(days=1)
    start = end - pd.Timedelta(days=holdout_days)
    train = frame[(frame["hour_utc"] < start) & frame["demand_mwh"].notna()]
    test = frame[(frame["hour_utc"] >= start) & (frame["hour_utc"] < end)]
    if len(train) < 24 * 30:
        raise ForecastDataError(f"only {len(train)} training rows before {start}")
    return Split(train, test, start, end)


def fit(
    train: pd.DataFrame, scales: dict[str, float], params: dict[str, Any] | None = None
) -> HistGradientBoostingRegressor:
    rows = train[train["region_code"].isin(scales)]
    x = design_matrix(rows, scales)
    y = rows["demand_mwh"] / rows["region_code"].map(scales)
    categorical = [c == REGION_FEATURE for c in FEATURES]
    model = HistGradientBoostingRegressor(
        **{**DEFAULT_PARAMS, **(params or {})}, categorical_features=categorical
    )
    model.fit(x, y)
    return model


def predict(
    model: HistGradientBoostingRegressor, frame: pd.DataFrame, scales: dict[str, float]
) -> pd.Series:
    known = frame["region_code"].isin(scales)
    out = pd.Series(np.nan, index=frame.index, dtype=float)
    if known.any():
        rows = frame[known]
        pred = model.predict(design_matrix(rows, scales))
        out[known] = pred * rows["region_code"].map(scales).to_numpy()
    return out


# --------------------------------------------------------------------------- scoring


@dataclass
class Score:
    hours_in_holdout: int
    hours_scored: int
    gridpulse_mape: float
    eia_mape: float
    persistence_mape: float
    gridpulse_mae_mwh: float
    eia_mae_mwh: float
    gridpulse_bias_mwh: float
    eia_bias_mwh: float
    gridpulse_beats_eia_hour_share: float

    @property
    def coverage(self) -> float:
        return self.hours_scored / self.hours_in_holdout if self.hours_in_holdout else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {**self.__dict__, "coverage": self.coverage}


@dataclass
class Benchmark:
    overall: Score
    by_region: dict[str, Score] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall": self.overall.to_dict(),
            "by_region": {k: v.to_dict() for k, v in sorted(self.by_region.items())},
        }


def _nan_safe(x: float) -> float:
    return float("nan") if x is None or math.isnan(x) else float(x)


def _score(g: pd.DataFrame, hours_in_holdout: int) -> Score:
    s = g[scoring_mask(g)]
    actual = s["demand_mwh"]

    def mape(pred: pd.Series) -> float:
        ok = pred.notna()
        return _nan_safe(float(((pred[ok] - actual[ok]).abs() / actual[ok]).mean() * 100))

    gp_err = s["gridpulse_mwh"] - actual
    eia_err = s["eia_forecast_mwh"] - actual
    return Score(
        hours_in_holdout=hours_in_holdout,
        hours_scored=len(s),
        gridpulse_mape=mape(s["gridpulse_mwh"]),
        eia_mape=mape(s["eia_forecast_mwh"]),
        persistence_mape=mape(s["lag_168"]),
        gridpulse_mae_mwh=_nan_safe(float(gp_err.abs().mean())),
        eia_mae_mwh=_nan_safe(float(eia_err.abs().mean())),
        gridpulse_bias_mwh=_nan_safe(float(gp_err.mean())),
        eia_bias_mwh=_nan_safe(float(eia_err.mean())),
        gridpulse_beats_eia_hour_share=_nan_safe(
            float((gp_err.abs() < eia_err.abs()).mean()) if len(s) else float("nan")
        ),
    )


def scoring_mask(frame: pd.DataFrame) -> pd.Series:
    """Hours every forecaster is scored on: valid demand, positive EIA forecast,
    a GridPulse prediction and a persistence value."""
    return (
        (frame["demand_mwh"] > 0)
        & (frame["eia_forecast_mwh"] > 0)
        & frame["gridpulse_mwh"].notna()
        & frame["lag_168"].notna()
    )


def benchmark(test: pd.DataFrame, regions: Iterable[str]) -> Benchmark:
    """``test`` must carry ``gridpulse_mwh``. ``regions`` sets the denominators."""
    regions = list(regions)
    days = test["hour_utc"].dt.floor("D").nunique()
    per_region_hours = int(days * 24)
    by_region = {
        r: _score(test[test["region_code"] == r], per_region_hours) for r in sorted(regions)
    }
    overall = _score(test, per_region_hours * len(regions))
    return Benchmark(overall, by_region)
