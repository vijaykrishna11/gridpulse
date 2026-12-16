# Data contracts

Every field below is an *assumption* until the live checks in
`gridpulse verify-eia-route` / `gridpulse validate-regions` pass. Results of those
checks are recorded in [verification-log.md](verification-log.md).

## EIA-930 hourly region data (EIA API v2)

| item | assumed value | checked by |
|---|---|---|
| route | `electricity/rto/region-data` | `route metadata` |
| frequency | `hourly` (UTC). `local-hourly` is not used | `frequency` |
| facets | `respondent`, `type` | `facet respondent`, `facet type` |
| data column | `value` | `data column` |
| type codes | `D` = demand, `DF` = day-ahead demand forecast | `type D`, `type DF` |
| period format | `YYYY-MM-DDTHH` (UTC hour beginning) | `sample rows parse` |
| units | `megawatthours` | `units` |
| page size | max 5000 rows/request, offset paging | paging tests |
| respondents | the 20 codes in `src/gridpulse/regions.json` | `validate-regions` |

**Landed record** (`source=eia930/type=<T>/respondent=<BA>/date=<UTC day>/data.ndjson.gz`)

| field | type | notes |
|---|---|---|
| `period_utc` | string, ISO-8601 `Z` | natural key with respondent+type |
| `respondent`, `respondent_name` | string | as published |
| `type`, `type_name` | string | `D` or `DF` |
| `value_mwh` | float or null | null kept, never imputed in landing |
| `value_units` | string | expected `megawatthours` |
| `ingested_at` | string, ISO-8601 `Z` | dedup ordering key downstream |
| `run_id` | string | `gh-<run_id>-<attempt>` in CI; links to the Actions run |

**Restatements.** EIA revises published values. A replay whose payload differs
from what is landed overwrites the partition and appends one record per changed,
added or removed hour to
`source=eia930_revisions/detected_date=<day>/run=<run_id>.ndjson.gz`
(`old_value_mwh`, `new_value_mwh`, `kind`). An identical payload is a byte-level
no-op (deterministic gzip, sorted rows/keys), so `git` on the `landing` branch
shows nothing to commit.

## Open-Meteo historical forecast

* Endpoint: `https://historical-forecast-api.open-meteo.com/v1/forecast`, `timezone=UTC`.
* Hourly variables: `temperature_2m, relative_humidity_2m, dew_point_2m,
  apparent_temperature, precipitation, cloud_cover, wind_speed_10m, shortwave_radiation`.
* One partition per weather point per UTC day:
  `source=open_meteo_hf/region=<BA>/point=<BA>-<city>/date=<day>/data.ndjson.gz`.
* Region weather = weighted mean of its points (weights in `regions.json`); the
  weighting happens in dbt, not at ingest, so it can be changed without re-ingesting.
* **Never** the reanalysis/archive endpoint: observed weather in a day-ahead model is
  target leakage and would void the EIA benchmark.
* **Known caveat, open for Phase 4:** this endpoint stitches the earliest hours of
  successive model runs, so its effective lead time is shorter than EIA's day-ahead
  horizon. The benchmark write-up must either state this or switch features to
  Open-Meteo's previous-runs `*_previous_day1` variables after that endpoint is verified.
* License: CC BY 4.0, attribution "Weather data by Open-Meteo.com". Non-commercial,
  < 10,000 calls/day. Any backfill up to 31 days is one call per weather point (38 points across 20 regions).

## Manifests

`_manifests/date=<day>/run=<run_id>.json` records, per source: rows, HTTP requests,
partitions by status (`created`/`unchanged`/`revised`), revisions by kind, expected vs
received EIA rows, nulls, dropped duplicates, EIA `apiVersion`, the git SHA and the
GitHub Actions run URL. README metrics are copied from manifests, never typed by hand.
