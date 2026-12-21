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

**D19. Dagster, run inside GitHub Actions, as the orchestrator.** The pipeline is a
graph of software-defined assets in `src/gridpulse/orchestration/`:
`source_contracts -> landing_zone -> raw.* -> dbt models -> forecast -> serving_snapshot`.
Dagster was picked over Airflow for three reasons:

* **$0 with nothing to keep running.** Airflow needs an always-on scheduler, a web
  server and a metadata database, which means a paid VM or a managed service such as
  Cloud Composer. Dagster jobs run in-process (`execute_in_process` on a throwaway
  instance) inside the GitHub Actions runners the pipeline already uses.
* **dbt fits in natively.** `dagster-dbt` turns every dbt model and seed into an asset
  and every dbt test into an asset check, so lineage runs from the EIA route check to
  the published snapshot in one graph.
* **Data, not tasks.** Assets say what exists (a landing partition, a mart, a snapshot)
  and what it was built from; Airflow tasks say what ran.

GitHub Actions stays the clock: the three scheduled workflows keep their triggers,
checkouts, keyless login and git commits, and each one's compute step is now one call,
`python -m gridpulse.orchestration run <ingest|warehouse|forecast>`. The `pipeline` job
runs the whole graph end to end for a local run. The Dagster schedules in the code
mirror the cron strings but are left stopped, so nothing runs twice. The source
freshness gate is a blocking asset check on `raw_eia930`: when raw data is stale, the
dbt build is skipped and the run fails, where before it rebuilt and then failed.

**D20. Terraform imports what Phase 0 made by hand, and CI only plans.** `terraform/`
has two roots. `warehouse/` holds the four BigQuery datasets; CI plans it on every
change with the pipeline's own keyless identity and fails unless the plan only
imports. `identity/` holds the APIs, the CI service account, its two roles and the
GitHub identity pool; CI only validates it, because the CI account can read datasets
but not IAM, and that is deliberate. There is no `terraform apply` in any workflow.
State is local and no storage bucket is managed, because a Cloud Storage bucket needs
billing (D1, D2); importing on every plan makes local state safe to throw away, and
`prevent_destroy` keeps a dataset from ever being planned for deletion. Tables stay
out of Terraform because load jobs and dbt replace them on every run.

**D21. Airflow runs the same pipeline on Kubernetes, beside Dagster, not instead of it.**
D19 still holds for production: an always-on Airflow costs money, so the scheduled
GitHub Actions keep running Dagster in-process. Airflow is the self-hosted path for a
machine that can stay on, and it runs on kind so it costs nothing. Choices:
`KubernetesPodOperator` for every step, so each step is a pod with the task image and
the scheduler only orchestrates; `LocalExecutor`, because with pod-per-step there is
nothing for Celery or Kubernetes workers to add; the official Helm chart with a plain
Postgres Deployment instead of its Bitnami subchart; the DAG baked into the Airflow
image instead of git-sync. The pods share one volume with a checkout of the public
`landing` branch and push nothing back, so Actions stays the only writer of the
landing zone and the published snapshot; BigQuery loads are full refreshes, so a run
on the cluster leaves the warehouse as valid as a scheduled run does. The cluster
keeps its own MLflow store, because the one on `landing` records artifact paths on the
GitHub runners. The DAG has no schedule unless `GRIDPULSE_AIRFLOW_SCHEDULE` is set, so
nothing runs twice by default. CI proves the path on a real kind cluster weekly and on
every change to `airflow/`, sharing the `warehouse` concurrency group so it never loads
BigQuery at the same time as a warehouse build.
