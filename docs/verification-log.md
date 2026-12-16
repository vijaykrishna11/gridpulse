# Verification log

Rule: no ingested row is trusted until `verify-eia-route` and `validate-regions`
have passed against the live API, and each pass is recorded here with a link to the
GitHub Actions run that produced it.

| date (UTC) | check | result | evidence |
|---|---|---|---|
| 2026-12-16 | offline contract tests (fakes only) | pass | CI `ci.yml` |
| _pending_ | `verify-eia-route` live | not run yet | needs `EIA_API_KEY` repo secret |
| _pending_ | `validate-regions` live | not run yet | needs `EIA_API_KEY` repo secret |

Nothing in this repo has touched the live EIA API yet. Every EIA assumption in
[data-contracts.md](data-contracts.md) is unverified until the first `ingest`
workflow run.
