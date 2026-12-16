# GridPulse

[![ci](https://github.com/vijaykrishna11/gridpulse/actions/workflows/ci.yml/badge.svg)](https://github.com/vijaykrishna11/gridpulse/actions/workflows/ci.yml)

An hourly US electricity-demand pipeline that ends in an **externally anchored** ML
result: a day-ahead demand forecaster benchmarked against the U.S. Energy Information
Administration's own published day-ahead forecast for the same hours.

* **Source:** EIA-930 hourly demand (`D`) and EIA day-ahead demand forecast (`DF`) for
  20 balancing authorities, plus hourly *forecast* weather from Open-Meteo.
* **Cloud + data engineering:** idempotent ingest into a versioned landing zone,
  BigQuery load, dbt star schema, data-quality gates, revision tracking, scheduled on
  GitHub Actions.
* **ML:** gradient-boosted day-ahead forecaster tracked with MLflow, scored against EIA.
* **Serving:** FastAPI (Vercel Hobby), Streamlit dashboard, static GitHub Pages snapshot.
* **Cost:** $0. No component needs a payment method. See [decisions](docs/decisions.md).

## Architecture

```mermaid
flowchart LR
  EIA[EIA API v2<br/>EIA-930 D + DF] --> ING[gridpulse ingest<br/>retries, rate limit,<br/>contract checks]
  OM[Open-Meteo<br/>historical forecast] --> ING
  ING --> LZ[(landing branch<br/>gz NDJSON, Hive partitions<br/>+ revisions + manifests)]
  LZ --> BQ[(BigQuery sandbox<br/>raw, full refresh)]
  BQ --> DBT[dbt star schema<br/>tests + freshness]
  DBT --> ML[forecaster<br/>MLflow]
  ML --> BENCH[benchmark vs EIA DF]
  DBT --> API[FastAPI] & DASH[Streamlit] & PAGES[GitHub Pages]
```

## Status

| phase | scope | state |
|---|---|---|
| 0 | BigQuery sandbox, EIA key, Workload Identity Federation ([setup](docs/PHASE0_SETUP.md)) | **done** |
| 1 | ingest clients, landing zone, registry, CLI, offline tests, CI | **done**, verified live |
| 2 | BigQuery load + dbt star schema | **done**, first build green ([run 49694780320](https://github.com/vijaykrishna11/gridpulse/actions/runs/49694780320)) |
| 3 | schedule + quality gates + revision checks | not started |
| 4 | forecaster + EIA benchmark | not started |
| 5 | FastAPI + Streamlit + Pages | not started |
| 6 | results + cost accounting | not started |

## Results

Every number here is copied from a run manifest on the `landing` branch and links to
the GitHub Actions run that produced it. If it was not measured, it is not written here.

**First live ingest, 2026-12-08 to 2026-12-14 UTC, 20 regions**
([run 49692847747](https://github.com/vijaykrishna11/gridpulse/actions/runs/49692847747))

| measure | value |
|---|---:|
| EIA rows received / expected | 6,600 / 6,720 |
| EIA API requests | 2 |
| EIA null values | 0 |
| weather rows (38 points x 168 h) | 6,384 |
| Open-Meteo requests | 38 |
| partitions written (EIA + weather) | 276 + 266 |
| wall time of the ingest step | 2 min 4 s |

The 120 missing EIA rows are all PSCO day-ahead forecast hours that EIA did not publish
(2026-12-09T08Z to 2026-12-14T07Z); actual demand is complete for all 20 regions. See
the [verification log](docs/verification-log.md).

**Replay of the same range** ([run 49693331919](https://github.com/vijaykrishna11/gridpulse/actions/runs/49693331919)): 276 of 276 EIA and 266 of 266
weather partitions were `unchanged`, so no data file was rewritten. Idempotent
without MERGE.

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev,warehouse]"
pytest && mypy && ruff check src tests             # offline, no API key needed

export EIA_API_KEY=...                              # your own key, never committed
gridpulse verify-eia-route                          # live contract check
gridpulse validate-regions                          # registry vs EIA respondents
gridpulse ingest --start 2026-12-07 --end 2026-12-13 --landing-root landing
```

In CI the same steps run in [`ingest.yml`](.github/workflows/ingest.yml) (manual
dispatch), which commits the landing zone to the `landing` branch.

## Warehouse (BigQuery sandbox)

`gridpulse load-bq` rebuilds the raw dataset from the full landing zone with load jobs
(`WRITE_TRUNCATE`), then [`warehouse.yml`](.github/workflows/warehouse.yml) runs
`dbt build`. Every model is a full-refresh table: the sandbox has no DML, so no MERGE and
no incremental models.

| dataset | models |
|---|---|
| `gridpulse_raw` | `raw_eia930`, `raw_weather_point`, `raw_eia930_revisions`, `raw_ingest_runs` |
| `gridpulse_ref` | seeds `regions`, `weather_points` (generated from `regions.json`) |
| `gridpulse_staging` | `stg_eia930` (QUALIFY dedup), `stg_weather_point`, `stg_eia930_revisions`, `int_weather_region_hourly` |
| `gridpulse_marts` | `dim_region`, `dim_hour`, `fct_demand_hourly`, `fct_revisions`, `fct_ingest_runs` |

`fct_demand_hourly` (region x UTC hour) carries actual demand (with `demand_status`
`ok`, `nonpositive` or `missing`), EIA's day-ahead forecast,
region-local calendar fields and weight-averaged forecast weather. Quality gates: key
uniqueness, referential integrity, accepted values, positive demand, no future actuals,
seed weights summing to 1, plus warn-level checks for large restatements, demand
spikes and missing weather. Source freshness is reported now and becomes a gate in
Phase 3.

## Landing zone

```
source=eia930/type=D/respondent=ERCO/date=2026-12-10/data.ndjson.gz
source=open_meteo_hf/region=ERCO/point=ERCO-houston/date=2026-12-10/data.ndjson.gz
source=eia930_revisions/detected_date=2026-12-16/run=gh-123-1.ndjson.gz
_manifests/date=2026-12-16/run=gh-123-1.json
```

One partition = one key, overwritten on replay. Identical payloads are skipped, so a
replay is a byte-level no-op; changed payloads are written and every restated hour is
logged to the revisions ledger. Details: [data contracts](docs/data-contracts.md).

## Repo map

| path | what |
|---|---|
| `src/gridpulse/eia.py` | EIA v2 client, offset paging with total sort order |
| `src/gridpulse/weather.py` | Open-Meteo historical-forecast client |
| `src/gridpulse/landing.py` | partition keys, deterministic gz NDJSON, revision diff |
| `src/gridpulse/storage.py` | storage protocol, atomic local store, in-memory store |
| `src/gridpulse/verify.py` | live route and registry checks |
| `src/gridpulse/ingest.py` | orchestration + run manifests |
| `src/gridpulse/regions.json` | 20 balancing authorities, weighted weather points |
| `src/gridpulse/warehouse.py` | landing zone -> BigQuery raw tables (load jobs, explicit schemas) |
| `dbt/` | staging, intermediate and mart models, data tests |
| `docs/` | setup, contracts, decisions, verification log |

## Data and attribution

* Demand data: U.S. Energy Information Administration, Form EIA-930, via the EIA API v2.
* Weather data by [Open-Meteo.com](https://open-meteo.com/), licensed
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Non-commercial use.

## License

MIT
