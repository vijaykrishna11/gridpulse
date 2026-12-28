![GridPulse — Texas city at dusk, power lines glowing over the skyline (illustration)](docs/assets/hero-illustration.png)

# GridPulse

### The city breathes in electricity. We forecast the next breath.

[▶ Take the interactive night tour](docs/walkthrough.html) · [Live page](https://vijaykrishna11.github.io/gridpulse/) · [API](https://gridpulse-iota-liard.vercel.app)

![Animated night city — windows light up as demand rises and falls](docs/assets/scene.svg)

## Tonight, in plain words

Every evening, millions of people come home at roughly the same time. Lights, air conditioners, ovens, chargers — demand surges like a wave. Power companies must guess that wave **a day ahead, hour by hour**, because electricity can't be stockpiled in a warehouse.

GridPulse makes that guess for **20 US grid regions**, then does something most forecasters avoid: it **grades itself against the U.S. Energy Information Administration's own published forecast**, on the same hours, in public.

## The scoreboard (both halves)

| | MAPE — lower is better |
|---|---|
| **GridPulse** | **6.03%** |
| EIA forecast | 8.90% |
| Naive baseline | 9.42% |

And the half that keeps us honest: **EIA still wins 11 of 20 regions** (ERCOT included: 1.12% vs our 3.40%), and GridPulse tends to guess low by ~420 MWh/h. The headline is an average, not a win everywhere.

## How the wave is made

`EIA API + weather → contract-checked ingest → BigQuery/dbt star schema → gradient-boosted forecaster (MLflow) → FastAPI + Streamlit + GitHub Pages`

Every stage has quality gates; a bad hour of data fails loudly instead of silently poisoning tomorrow's guess.

## Try it

- Live: https://vijaykrishna11.github.io/gridpulse/
- API docs: https://gridpulse-iota-liard.vercel.app/docs
- Dashboard: https://vijay-gridpulse.streamlit.app

---
*Hero image is an illustration created for this project, not a screenshot. Numbers are from this repo's documented results.*

## In plain words

**What it does.** Power companies have to guess tomorrow's electricity use today, hour
by hour, so they can line up enough power plants. Guess too low and they pay for
expensive last-minute power; guess too high and they pay for plants they didn't need.
The U.S. Energy Information Administration (EIA), a government agency, publishes
those next-day guesses for every big US grid region, along with what actually happened.

GridPulse makes its own next-day guess for 20 of those regions and checks it against
EIA's published one, on the same hours, after the fact. It runs by itself on free
services: it collects the data, cleans and checks it, trains the model, scores it and
publishes the results.

**What the result means.** Over the 56 days from October 21 to December 15, 2026,
GridPulse's guesses were off by **6.03%** on average. The published EIA guesses were
off by **8.90%**, and simply copying the same hour from last week was off by 9.42%
([run 49712401608](https://github.com/vijaykrishna11/gridpulse/actions/runs/49712401608)).

That headline needs two honest caveats:

* **EIA's published forecast is still better in 11 of the 20 regions**, including Texas
  (ERCOT: 1.12% vs 3.40%). GridPulse wins overall because EIA's numbers are far off in a
  few regions, such as Duke Energy Florida and Colorado, not because it is better
  everywhere.
* **GridPulse tends to guess low** (by about 420 MWh an hour on average), which is the
  next thing to fix.

**Where to see it.** A public web page, a data API and a dashboard, below. They show the
latest daily run, so their numbers can differ slightly from the run quoted above.

**What runs it.** Each step (check the data sources, collect, load, build, forecast,
publish) is a block in [Dagster](https://dagster.io), an orchestrator that knows which
block feeds which, so a failed check stops everything after it. GitHub Actions starts
those jobs on a timer. The Google Cloud setup (the BigQuery datasets and the keyless
login) is written down as [Terraform](terraform/README.md) code, which CI checks
against the live project without changing anything.

**What it cost.** Nothing. No service in it has a payment card on file.

## Live

| what | address | for whom |
|---|---|---|
| web page | https://vijaykrishna11.github.io/gridpulse/ | anyone: headline numbers, a chart per region, the full table |
| data API | https://gridpulse-iota-liard.vercel.app ([docs](https://gridpulse-iota-liard.vercel.app/docs)) | developers: the same numbers as JSON |
| dashboard | https://vijay-gridpulse.streamlit.app | anyone: interactive view (may take a minute to wake up) |

**Web page** (GitHub Pages): the four boxes are the error of each method, and the chart
compares actual demand (black) with GridPulse (blue) and EIA's forecast (orange) for one
region, including the hours still ahead.

![GridPulse web page](docs/img/pages-site.png)

**Data API** (FastAPI on Vercel): five read-only addresses that return the same results
as data.

![GridPulse API docs](docs/img/api-docs.png)

## Architecture

```mermaid
flowchart LR
  EIA[EIA API v2<br/>EIA-930 D + DF] --> ING[gridpulse ingest<br/>retries, rate limit,<br/>contract checks]
  OM[Open-Meteo<br/>historical forecast +<br/>previous runs, day 1] --> ING
  ING --> LZ[(landing branch<br/>gz NDJSON, Hive partitions<br/>+ revisions + manifests)]
  LZ --> BQ[(BigQuery sandbox<br/>raw, full refresh)]
  BQ --> DBT[dbt star schema<br/>tests + freshness]
  DBT --> ML[forecaster<br/>MLflow file store]
  ML --> BENCH[benchmark vs EIA DF]
  BENCH --> SNAP[(snapshot.json)]
  SNAP --> API[FastAPI<br/>Vercel] & DASH[Streamlit] & PAGES[GitHub Pages]
```

Every box from the contract checks to `snapshot.json` is a Dagster asset; dbt models
and tests show up as assets and asset checks. To see the graph:

```bash
pip install -e ".[warehouse,orchestrate]"
python -m gridpulse.orchestration list               # jobs and asset lineage
dagster dev -m gridpulse.orchestration.definitions   # the same graph in Dagster's UI
```

## Status

| phase | scope | state |
|---|---|---|
| 0 | BigQuery sandbox, EIA key, Workload Identity Federation ([setup](docs/PHASE0_SETUP.md)) | **done** |
| 1 | ingest clients, landing zone, registry, CLI, offline tests, CI | **done**, verified live |
| 2 | BigQuery load + dbt star schema | **done**, first build green ([run 49694780320](https://github.com/vijaykrishna11/gridpulse/actions/runs/49694780320)) |
| 3 | schedule + quality gates + revision checks | **done**: freshness gate, day-ahead weather feed verified live; the 3-hourly schedule runs on its own ([run 49953945800](https://github.com/vijaykrishna11/gridpulse/actions/runs/49953945800)) |
| 4 | forecaster + EIA benchmark | **done**: 6.03% MAPE vs EIA's 8.90% over 56 days ([run 49712401608](https://github.com/vijaykrishna11/gridpulse/actions/runs/49712401608)) |
| 5 | FastAPI + Streamlit + Pages | **live**: page, API and dashboard (addresses above) |
| 6 | results + cost accounting | **done**, below; monthly totals added after a month of scheduled runs |
| 7 | Dagster orchestration + Terraform | **done**: the scheduled workflows run Dagster jobs, first live runs green: [ingest 50194258625](https://github.com/vijaykrishna11/gridpulse/actions/runs/50194258625), [warehouse 50195280728](https://github.com/vijaykrishna11/gridpulse/actions/runs/50195280728) (33 of 36 asset checks passed; the other 3 are warning-level), [forecast 50195750514](https://github.com/vijaykrishna11/gridpulse/actions/runs/50195750514). Terraform plan imports the 4 datasets and changes nothing ([run 50194237054](https://github.com/vijaykrishna11/gridpulse/actions/runs/50194237054)); nothing has been applied |
| 8 | Airflow DAG on Kubernetes (kind) | **done**: the whole pipeline as an Airflow 3.2 DAG, one pod per step, on a local kind cluster; first full run on kind in CI: all 9 tasks succeeded ([run 50901706991](https://github.com/vijaykrishna11/gridpulse/actions/runs/50901706991)) |

## Results

Every number here is copied from a run manifest on the `landing` branch and links to
the GitHub Actions run that produced it. If it was not measured, it is not written here.

**Day-ahead benchmark, 56-day holdout 2026-10-21 to 2026-12-15 UTC**
([run 49712401608](https://github.com/vijaykrishna11/gridpulse/actions/runs/49712401608),
`metrics.json` under `_forecast/date=2026-12-16/` on the `landing` branch)

| forecaster | MAPE % | MAE (MWh) |
|---|---:|---:|
| **GridPulse** (gradient boosting) | **6.03** | **740** |
| EIA's published day-ahead forecast | 8.90 | 873 |
| same hour last week | 9.42 | n/a |

26,453 of 26,880 region-hours were scored (98.4%): the hours where all three forecasts
and the actual exist. Trained on 152,141 region-hours from 2025-12-08. GridPulse is
closer to the actual than EIA on 53.2% of scored hours.

The pooled win is real but narrow, and the per-region table says where it comes from.
GridPulse beats EIA in **9 of 20 regions**, and those are the regions where EIA's
published forecast is badly biased (Duke Energy Florida, PSCO, Nevada Power, CAISO,
SPP). In large, well-forecast regions EIA is better: ERCOT 1.12% vs 3.40%, Southern
Company 1.21% vs 3.54%, Duke Carolinas 2.09% vs 4.22%. GridPulse also under-forecasts
on average (bias -420 MWh pooled, -1,553 MWh in ERCOT), which is the first thing to fix.

<details>
<summary>Per-region MAPE % (lower is better; bold marks the better of GridPulse and EIA)</summary>

| region | GridPulse | EIA day-ahead | last week | hours scored |
|---|---:|---:|---:|---:|
| FPC (Duke Energy Florida) | **4.49** | 23.79 | 13.95 | 1,318 of 1,344 |
| PSCO (Public Service Co. of Colorado) | **5.25** | 21.72 | 7.18 | 1,196 of 1,344 |
| NEVP (Nevada Power) | **4.53** | 15.89 | 4.78 | 1,310 of 1,344 |
| SRP (Salt River Project) | **28.76** | 36.65 | 33.77 | 1,344 of 1,344 |
| CISO (California ISO) | **3.62** | 9.52 | 5.25 | 1,319 of 1,344 |
| SWPP (Southwest Power Pool) | **2.03** | 7.38 | 4.34 | 1,320 of 1,344 |
| PACE (PacifiCorp East) | **4.23** | 7.07 | 6.02 | 1,344 of 1,344 |
| AZPS (Arizona Public Service) | **17.66** | 19.93 | 22.15 | 1,320 of 1,344 |
| LDWP (Los Angeles Dept. of Water & Power) | **12.08** | 12.99 | 10.75 | 1,343 of 1,344 |
| ISNE (ISO New England) | 3.26 | **3.21** | 6.21 | 1,344 of 1,344 |
| NYIS (New York ISO) | 2.77 | **2.58** | 4.51 | 1,298 of 1,344 |
| MISO (Midcontinent ISO) | 2.57 | **2.35** | 3.91 | 1,344 of 1,344 |
| PJM (PJM Interconnection) | 3.50 | **3.09** | 4.27 | 1,319 of 1,344 |
| BPAT (Bonneville Power Administration) | 2.78 | **1.58** | 6.60 | 1,344 of 1,344 |
| FPL (Florida Power & Light) | 4.37 | **3.09** | 12.93 | 1,321 of 1,344 |
| PACW (PacifiCorp West) | 3.50 | **2.00** | 8.58 | 1,344 of 1,344 |
| TVA (Tennessee Valley Authority) | 3.67 | **2.05** | 8.62 | 1,320 of 1,344 |
| DUK (Duke Energy Carolinas) | 4.22 | **2.09** | 9.30 | 1,318 of 1,344 |
| ERCO (ERCOT) | 3.40 | **1.12** | 6.65 | 1,344 of 1,344 |
| SOCO (Southern Company) | 3.54 | **1.21** | 8.25 | 1,343 of 1,344 |

SRP and AZPS are hard for every method, EIA included; their winter demand is small and
noisy relative to the median. PSCO has the lowest coverage (89.0%). Its gaps include the week of 2026-12-08, when EIA
reported zero demand and skipped day-ahead hours for it (see the
[verification log](docs/verification-log.md)).
</details>

**One-year backfill, 2025-12-08 to 2026-12-16 UTC**

A single one-year ingest hit the 60-minute job limit
([run 49696350417](https://github.com/vijaykrishna11/gridpulse/actions/runs/49696350417),
cancelled, nothing committed), so the year went in as one-month and three-month chunks:

| range | run | EIA rows / expected | weather rows (hf + pd1) | job time |
|---|---|---:|---:|---:|
| 2025-12-08 to 2026-01-07 | [49705139897](https://github.com/vijaykrishna11/gridpulse/actions/runs/49705139897) | 29,688 / 29,760 | 28,272 + 28,272 | 1 min 43 s |
| 2026-01-08 to 2026-04-07 | [49705759544](https://github.com/vijaykrishna11/gridpulse/actions/runs/49705759544) | 86,111 / 86,400 | 82,080 + 82,080 | 7 min 50 s |
| 2026-04-08 to 2026-07-07 | [49707158583](https://github.com/vijaykrishna11/gridpulse/actions/runs/49707158583) | 86,838 / 87,360 | 82,992 + 82,992 | 9 min 40 s |
| 2026-07-08 to 2026-10-07 | [49708901723](https://github.com/vijaykrishna11/gridpulse/actions/runs/49708901723) | 87,522 / 88,320 | 83,904 + 83,904 | 6 min 10 s |
| 2026-10-08 to 2026-12-07 | [49710140312](https://github.com/vijaykrishna11/gridpulse/actions/runs/49710140312) | 58,336 / 58,560 | 55,632 + 55,632 | 3 min 26 s |
| 2026-12-14 to 2026-12-16, plus 1 day ahead | [49711104293](https://github.com/vijaykrishna11/gridpulse/actions/runs/49711104293) | 2,119 / 3,840 | 2,736 + 3,648 | 5 min 49 s |

Expected EIA rows count both types for every hour in the window, so the last row's gap
is mostly tomorrow's actual demand, which cannot exist yet. The previous-runs feed
returned the full next day (3,648 = 4 days x 38 points x 24 h), which confirms it
accepts a future end date. Most request time was Open-Meteo: 988 calls over those six
runs, and some read timeouts were retried by the client.

**BigQuery build on the full year**
([run 49711919707](https://github.com/vijaykrishna11/gridpulse/actions/runs/49711919707))

| measure | value |
|---|---:|
| raw rows loaded (EIA, weather hf, weather pd1) | 356,262 / 341,088 / 342,000 |
| `fct_demand_hourly` rows | 179.2k |
| dbt build: 2 seeds, 9 models, 38 tests | PASS 47, WARN 2, ERROR 0 in 22.45 s |
| warnings | 88 non-positive reported demand hours (nulled), 194 demand spikes |
| source freshness gate | pass on both sources |
| bytes processed by the 9 models | 208.8 MiB |

**Cost accounting, all measured on 2026-12-16 unless marked**

| item | measured | free-tier limit |
|---|---:|---:|
| money spent | $0, no payment method on any account | none needed |
| BigQuery bytes, one full build (models only) | 208.8 MiB ([49711919707](https://github.com/vijaykrishna11/gridpulse/actions/runs/49711919707)) | 1 TiB a month |
| BigQuery bytes, forecaster query | 17.4 MiB ([49712401608](https://github.com/vijaykrishna11/gridpulse/actions/runs/49712401608)) | |
| projected a month at 8 builds + 1 forecast a day (arithmetic, not measured) | about 49 GiB | 1 TiB a month |
| BigQuery storage | 1.04M raw rows plus marts; size not yet measured | 10 GiB |
| Actions time, one scheduled-size cycle (ingest + build + forecast) | 5 min 49 s + 3 min 5 s + 1 min 50 s | free on public repos |
| Actions time, whole first day (37 runs incl. backfill and CI) | 138 min | free on public repos |
| Open-Meteo calls, backfill day | 988 in the six runs above | under 10,000 a day |

The projection is the one figure here that is not a measurement: 8 x 30 x 208.8 MiB
plus 30 x 17.4 MiB. It grows with the data, since every build is a full refresh, and it
will be replaced with the measured monthly total once a month of scheduled runs exists.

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
spikes, missing weather and any single region lagging more than 24 hours. Source
freshness is a gate: the run fails when the newest raw row is over 36 hours old.

## Schedule

GitHub Actions is the clock; each scheduled workflow runs one Dagster job.

| workflow | when | Dagster job | does |
|---|---|---|---|
| [`ingest`](.github/workflows/ingest.yml) | every 3 hours at :23 | `ingest` | live contract checks (EIA route, registry, both weather feeds), then ingest today and the two days before, plus tomorrow's EIA forecast and day-ahead weather |
| [`warehouse`](.github/workflows/warehouse.yml) | after each successful ingest | `warehouse` | raw load jobs, `dbt build`, freshness gate |
| [`forecast`](.github/workflows/forecast.yml) | daily 16:40 UTC | `forecast` | train, benchmark against EIA, forecast ahead, publish the snapshot |
| [`keepalive`](.github/workflows/keepalive.yml) | monthly | none | re-enables the schedules (GitHub pauses them after 60 idle days) |
| [`terraform`](.github/workflows/terraform.yml) | on changes to `terraform/` | none | `fmt`, `validate`, and a read-only `plan` that must only import; never applies |
| [`airflow-kind`](.github/workflows/airflow-kind.yml) | weekly, and on changes to `airflow/` | none (Airflow) | builds a kind cluster on the runner, installs Airflow with Helm, runs the DAG end to end |

## Airflow on Kubernetes (kind)

The same pipeline also runs as an Apache Airflow DAG on a local Kubernetes cluster,
for a self-hosted setup: `sync_landing -> source_contracts -> ingest -> load_bq ->
raw_freshness -> dbt_build -> forecast -> snapshot`, each step its own pod running the
same `gridpulse` and `dbt` commands as the Dagster assets. Airflow 3.2 is installed with
the official Helm chart on [kind](https://kind.sigs.k8s.io/) (Kubernetes in Docker),
free on a laptop. CI builds the cluster and runs the DAG end to end
([run 50901706991](https://github.com/vijaykrishna11/gridpulse/actions/runs/50901706991): all 9 tasks succeeded, the DAG run took about 4 minutes).

```bash
python scripts/airflow_kind.py up        # kind cluster, images, postgres, Airflow via Helm
python scripts/airflow_kind.py secrets   # EIA key, GCP project, gcloud credentials
python scripts/airflow_kind.py run       # trigger the DAG and wait
python scripts/airflow_kind.py ui        # Airflow UI on http://localhost:8080
```

Windows steps (Docker Desktop, winget) and design notes: [docs/AIRFLOW_KIND.md](docs/AIRFLOW_KIND.md).

## Forecaster

`gridpulse forecast` trains scikit-learn's `HistGradientBoostingRegressor` on
`fct_demand_hourly`, one model across all 20 regions with the region as a categorical
feature and demand scaled by each region's training-window median.

* **Features:** region, local hour, day of week, month, US federal holiday, demand 48,
  72 and 168 hours earlier, and eight day-ahead weather variables (`d1_*`).
* **No leakage:** weather comes from Open-Meteo previous runs (`*_previous_day1`, issued
  about a day ahead), never observations; the shortest demand lag is 48 hours.
* **Benchmark:** the last 56 full days are held out. GridPulse, EIA's day-ahead forecast
  and a same-hour-last-week baseline are scored on the identical hours, those with valid
  demand and a positive EIA forecast. Coverage per region is reported alongside.
* **Tracking:** each run logs to an MLflow file store kept on the `landing` branch.

## Serving

One public JSON snapshot feeds a static page (GitHub Pages), a FastAPI app
(`serving/vercel`, Vercel Hobby) and a Streamlit dashboard (`serving/streamlit`). None
holds a credential. Setup: [Phase 5 deploy](docs/PHASE5_DEPLOY.md).

| surface | address |
|---|---|
| static page | https://vijaykrishna11.github.io/gridpulse/ |
| API | https://gridpulse-iota-liard.vercel.app ([`/health`](https://gridpulse-iota-liard.vercel.app/health), [`/v1/benchmark`](https://gridpulse-iota-liard.vercel.app/v1/benchmark), [`/v1/regions`](https://gridpulse-iota-liard.vercel.app/v1/regions), [`/v1/regions/ERCO`](https://gridpulse-iota-liard.vercel.app/v1/regions/ERCO)) |
| dashboard | https://vijay-gridpulse.streamlit.app |

The API serves the snapshot from the latest forecast run and caches it for 5 minutes.

## Landing zone

```
source=eia930/type=D/respondent=ERCO/date=2026-12-10/data.ndjson.gz
source=open_meteo_hf/region=ERCO/point=ERCO-houston/date=2026-12-10/data.ndjson.gz
source=open_meteo_pd1/region=ERCO/point=ERCO-houston/date=2026-12-10/data.ndjson.gz
source=eia930_revisions/detected_date=2026-12-16/run=gh-123-1.ndjson.gz
_manifests/date=2026-12-16/run=gh-123-1.json
_verification/date=2026-12-16/run=gh-123-1/verify-eia-route.json
_forecast/date=2026-12-16/run=gh-456-1/{metrics.json, live.csv, backtest.csv.gz}
_mlflow/mlruns/...
_site/data/snapshot.json
```

One partition = one key, overwritten on replay. Identical payloads are skipped, so a
replay is a byte-level no-op; changed payloads are written and every restated hour is
logged to the revisions ledger. Details: [data contracts](docs/data-contracts.md).

## Repo map

| path | what |
|---|---|
| `src/gridpulse/eia.py` | EIA v2 client, offset paging with total sort order |
| `src/gridpulse/weather.py` | Open-Meteo client, two feeds: historical forecast and previous runs (day 1) |
| `src/gridpulse/landing.py` | partition keys, deterministic gz NDJSON, revision diff |
| `src/gridpulse/storage.py` | storage protocol, atomic local store, in-memory store |
| `src/gridpulse/verify.py` | live route and registry checks |
| `src/gridpulse/ingest.py` | one ingest run: fetch, write partitions, run manifests |
| `src/gridpulse/regions.json` | 20 balancing authorities, weighted weather points |
| `src/gridpulse/warehouse.py` | landing zone -> BigQuery raw tables (load jobs, explicit schemas) |
| `src/gridpulse/forecast.py` | features, model, identical-hours benchmark |
| `src/gridpulse/forecast_job.py` | fetch from BigQuery, two fits, outputs, MLflow |
| `src/gridpulse/snapshot.py` | the one JSON every serving surface reads |
| `src/gridpulse/orchestration/` | Dagster assets, jobs and the `run` entry point the workflows call |
| `dbt/` | staging, intermediate and mart models, data tests |
| `airflow/` | Airflow DAG, task and Airflow images, Helm values, kind config |
| `scripts/airflow_kind.py` | sets up and runs the kind cluster (Windows, macOS, Linux, CI) |
| `terraform/` | BigQuery datasets and the keyless CI identity, imported from what exists |
| `site/` | static GitHub Pages page |
| `serving/vercel`, `serving/streamlit` | FastAPI app, Streamlit dashboard |
| `docs/` | setup, contracts, decisions, verification log |

## Data and attribution

* Demand data: U.S. Energy Information Administration, Form EIA-930, via the EIA API v2.
* Weather data by [Open-Meteo.com](https://open-meteo.com/), licensed
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Non-commercial use.

## License

MIT

## Additional links (preserved from previous README)

- <https://github.com/vijaykrishna11/gridpulse/actions/workflows/ci.yml>
- <https://github.com/vijaykrishna11/gridpulse/actions/workflows/ci.yml/badge.svg>
