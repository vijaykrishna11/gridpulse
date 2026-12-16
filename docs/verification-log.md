# Verification log

Rule: no ingested row is trusted until `verify-eia-route` and `validate-regions`
have passed against the live API, and each pass is recorded here with a link to the
GitHub Actions run that produced it. From run 2 onward the JSON reports are also
committed next to the data on the `landing` branch under `_verification/`.

| date (UTC) | check | result | evidence |
|---|---|---|---|
| 2026-12-16 | offline contract tests (fakes only) | pass | CI `ci.yml` |
| 2026-12-16 | `verify-eia-route` live (route, `hourly` frequency, `respondent`/`type` facets, `value` column, `D`/`DF` codes, 24-hour ERCO sample, `megawatthours`) | pass | [run 49692847747](https://github.com/vijaykrishna11/gridpulse/actions/runs/49692847747) |
| 2026-12-16 | `validate-regions` live: all 20 registry codes present in EIA's respondent facet | pass | [run 49692847747](https://github.com/vijaykrishna11/gridpulse/actions/runs/49692847747) |
| 2026-12-16 | both checks again; reports committed to `landing/_verification/` (route offers `hourly`, `local-hourly`; type codes `D`, `DF`, `NG`, `TI`; EIA lists 83 respondents) | pass | [run 49693331919](https://github.com/vijaykrishna11/gridpulse/actions/runs/49693331919) |
| 2026-12-16 | replay idempotency: same 7-day range re-ingested | 276 of 276 EIA and 266 of 266 weather partitions `unchanged`; no data files rewritten | [run 49693331919](https://github.com/vijaykrishna11/gridpulse/actions/runs/49693331919) |

| 2026-12-16 | first `dbt build` on BigQuery | fail: `assert_demand_positive` found 60 PSCO hours reported as 0 MWh | [run 49694193361](https://github.com/vijaykrishna11/gridpulse/actions/runs/49694193361) |
| 2026-12-16 | `dbt build` after nulling non-positive demand | 45 pass, 2 warn (`warn_nonpositive_reported_demand` 60, `warn_demand_spikes` 1), 0 error; freshness pass | [run 49694780320](https://github.com/vijaykrishna11/gridpulse/actions/runs/49694780320) |

## Findings from the first live ingest (2026-12-08 to 2026-12-14 UTC)

Source: manifest `_manifests/date=2026-12-16/run=gh-49692847747-1.json` on the
`landing` branch.

* EIA API v2 reported `apiVersion` 2.1.14.
* Demand (`D`): 168 of 168 hours for all 20 regions, no nulls.
* EIA day-ahead forecast (`DF`): 168 of 168 hours for 19 regions. **PSCO has 48 of 168**:
  nothing published from 2026-12-09T08:00Z to 2026-12-14T07:00Z (120 hours). This is a
  gap in EIA's data, not an ingest failure; the benchmark must score only hours where
  both GridPulse and EIA have a forecast, and report coverage per region.
* PSCO actual demand (`D`): 60 hours reported as `0` MWh between 2026-12-08T20:00Z
  and 2026-12-13T07:00Z, overlapping the PSCO forecast gap. Demand cannot be zero for a
  balancing authority, so these are treated as missing (`demand_status = 'nonpositive'`).

## 2026-12-16: one-year backfill, full build, first benchmark

| run | what | result |
|---|---|---|
| [49696350417](https://github.com/vijaykrishna11/gridpulse/actions/runs/49696350417) | ingest 2025-12-08..2026-12-07 in one job | cancelled at the 60-minute limit, nothing committed; the warehouse run it triggered was skipped |
| [49705139897](https://github.com/vijaykrishna11/gridpulse/actions/runs/49705139897) to [49710140312](https://github.com/vijaykrishna11/gridpulse/actions/runs/49710140312) | same year as five chunks | all green; manifests under `_manifests/date=2026-12-16/` |
| [49711104293](https://github.com/vijaykrishna11/gridpulse/actions/runs/49711104293) | 2026-12-14..16 with `--ahead-days 1` | green; previous-runs weather returned the next day in full (3,648 rows) |
| [49711919707](https://github.com/vijaykrishna11/gridpulse/actions/runs/49711919707) | dbt build on the full year | PASS 47, WARN 2 (88 non-positive demand hours, 194 spikes), freshness gate passed |
| [49712401608](https://github.com/vijaykrishna11/gridpulse/actions/runs/49712401608) | forecaster + benchmark, 56-day holdout | GridPulse 6.03%, EIA 8.90%, last week 9.42% MAPE on 26,453 region-hours; EIA better in 11 of 20 regions |

Finding: EIA's own day-ahead forecast is strongly biased in a few regions over the
holdout (CAISO -2,464 MWh, Duke Energy Florida -1,371 MWh, SPP +2,251 MWh mean error),
which is where GridPulse's pooled advantage comes from.
