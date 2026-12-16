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

## Findings from the first live ingest (2026-12-08 to 2026-12-14 UTC)

Source: manifest `_manifests/date=2026-12-16/run=gh-49692847747-1.json` on the
`landing` branch.

* EIA API v2 reported `apiVersion` 2.1.14.
* Demand (`D`): 168 of 168 hours for all 20 regions, no nulls.
* EIA day-ahead forecast (`DF`): 168 of 168 hours for 19 regions. **PSCO has 48 of 168**:
  nothing published from 2026-12-09T08:00Z to 2026-12-14T07:00Z (120 hours). This is a
  gap in EIA's data, not an ingest failure; the benchmark must score only hours where
  both GridPulse and EIA have a forecast, and report coverage per region.
