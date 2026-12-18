"""Dagster orchestration for GridPulse (optional ``[orchestrate]`` extra).

The pipeline is a graph of software-defined assets:

    source_contracts -> landing_zone -> raw.* -> dbt models -> forecast -> serving_snapshot

Each asset calls the same ``gridpulse`` commands the project already tests, so the
orchestrator adds ordering, lineage and run metadata without a second
implementation of any step. GitHub Actions stays the clock: the workflows check out
the repo and the ``landing`` branch, authenticate to BigQuery, then run
``python -m gridpulse.orchestration run <job>``.

Import :mod:`gridpulse.orchestration.definitions` only after ``dbt parse`` has
written ``dbt/target/manifest.json``; the runner does that first.
"""
