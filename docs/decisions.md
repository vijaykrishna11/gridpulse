# Design decisions

**D1. $0, no card.** Every component runs on a tier that needs no payment method:
BigQuery sandbox, GitHub Actions on a public repo, Streamlit Community Cloud, Vercel
Hobby, GitHub Pages. Hugging Face Spaces, Cloudflare R2, Snowflake, AWS, Azure and
billing-enabled GCP are ruled out.

**D2. Landing zone on a git branch.** GCS needs billing, and sandbox tables expire
after 60 days, so the warehouse cannot be the system of record. Gzipped NDJSON lives on
the orphan `landing` branch of this repo: durable, free, diffable, and every change is
attributable to an Actions run. The warehouse is a disposable projection rebuilt from it.

**D3. Overwrite, never append.** One logical partition is one object key. Replays
overwrite; identical payloads are skipped byte-for-byte. This gives idempotency without
MERGE, which the sandbox does not allow (no DML).

**D4. Full-refresh dbt only.** No incremental models (MERGE is DML). Staging dedups with
`QUALIFY ROW_NUMBER() OVER (PARTITION BY respondent, type, period_utc ORDER BY
ingested_at DESC) = 1` as a guard.

**D5. Forecast weather, not observed weather.** See the leakage note in data-contracts.

**D6. Contract-first ingest.** Undocumented route -> live self-checks gate every run.

**D7. Clients depend on a tiny `HttpClient` protocol.** All tests use fakes and a socket
guard that fails any test that tries to open a connection.

**D8. Raw load = one load job per table per run.** The loader concatenates every landed
partition for a table and uploads it as one uncompressed NDJSON load job with an explicit
schema, `ignore_unknown_values=False` and `max_bad_records=0`, so schema drift fails the
run instead of being silently dropped. Rows sent must equal rows loaded or the run fails.

**D9. One registry, two consumers.** `regions.json` feeds the Python ingest and, via
`gridpulse export-seeds`, the dbt seeds. CI fails if the committed seeds drift.

**D10. Cost guard.** The dbt profile sets `maximum_bytes_billed` to 1 GB per query, so a
runaway query errors out instead of consuming the sandbox's 1 TiB monthly allowance.

**D11. Non-positive demand is missing, not data.** A balancing authority's load cannot be
zero. The first BigQuery build found 60 PSCO hours reported as 0 MWh; `fct_demand_hourly`
keeps the raw figure in `demand_reported_mwh`, sets `demand_mwh` to null and marks
`demand_status = 'nonpositive'`. A warn test reports the count on every build.

**D12. Every 3 hours, over a 3-day window.** EIA-930 is hourly data, but each ingest
commits to the `landing` branch, so hourly runs would grow git history fastest for little
gain. Every 3 hours over today and the two days before catches late hours and
restatements. `--ahead-days 1` also pulls EIA's next-day forecast and next-day weather.

**D13. Freshness is a gate.** `dbt source freshness` fails the warehouse run when the
newest raw row is over 36 hours old (warns after 12). `warn_region_demand_lag` lists any
single region more than 24 hours behind, which the table-wide check would hide.

**D14. Day-ahead weather, verified.** The historical-forecast endpoint stitches the first
hours of successive model runs, so its lead time is shorter than a day-ahead forecast.
Training on it would flatter the model against EIA. The forecaster instead uses Open-Meteo
previous-runs `*_previous_day1` values (`d1_*` columns), checked live by
`gridpulse verify-weather-route` before every ingest: all 8 variables, 24 of 24 hours, and
history back to 2025-12-16 at the first check.

**D15. Fair benchmark.** Demand lags start at 48 hours (EIA's forecast is issued the day
before, so a 24-hour lag would use later data). Per-region scales come from the training
window only. GridPulse, EIA and weekly persistence are scored on the identical set of
hours, and coverage per region is published so EIA gaps stay visible.

**D16. MLflow file store, opted in.** MLflow 3 refuses the file store unless
`MLFLOW_ALLOW_FILE_STORE=true`. The brief asks for a file store, and plain files sit next
to the data in git, so the forecaster sets the opt-out and strips logged artifact copies
(the outputs are stored once under `_forecast/`). A sqlite backend is the migration path.

**D17. One public snapshot serves everything.** The page, the API and the dashboard read
the same JSON, written once a day by `forecast.yml`. No serving surface holds a credential,
and all three show the same numbers with the same run link.

**D18. Backfill in chunks of at most three months.** A one-year ingest in one job ran
past the 60-minute timeout, almost all of it waiting on Open-Meteo. Three-month chunks
finish in under 10 minutes each and every chunk commits on its own, so a failure loses
at most one chunk. Chunks run one after another because the `landing-zone` concurrency
group keeps only one pending run.
