# GridPulse landing zone

Written only by the `ingest` workflow on `main`. Gzipped NDJSON in Hive-style
partitions; one partition = one file, overwritten on replay. See
`docs/data-contracts.md` on the `main` branch.
