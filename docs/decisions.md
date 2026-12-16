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
