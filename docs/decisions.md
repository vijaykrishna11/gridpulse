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
