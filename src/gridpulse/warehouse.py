"""Landing zone -> BigQuery raw tables (full refresh via load jobs).

The BigQuery sandbox has no DML and no streaming, but load jobs are free and
allowed. So every raw table is rebuilt from the complete landing zone on each
run with ``WRITE_TRUNCATE``. The landing zone (the ``landing`` git branch) is
the system of record; the warehouse is a disposable projection, which also
makes the sandbox's 60-day table expiry harmless.
"""

from __future__ import annotations

import io
import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from gridpulse.landing import decode_ndjson_gz
from gridpulse.storage import Storage
from gridpulse.weather import HOURLY_VARIABLES

Field = tuple[str, str, str]  # (name, type, mode)

_INGEST: tuple[Field, ...] = (
    ("ingested_at", "TIMESTAMP", "REQUIRED"),
    ("run_id", "STRING", "REQUIRED"),
)


_WEATHER: tuple[Field, ...] = (
    ("time_utc", "TIMESTAMP", "REQUIRED"),
    ("region", "STRING", "REQUIRED"),
    ("point_key", "STRING", "REQUIRED"),
    ("grid_lat", "FLOAT64", "NULLABLE"),
    ("grid_lon", "FLOAT64", "NULLABLE"),
    *((v, "FLOAT64", "NULLABLE") for v in HOURLY_VARIABLES),
    *_INGEST,
)


@dataclass(frozen=True)
class RawTable:
    name: str
    prefix: str
    schema: tuple[Field, ...]


RAW_TABLES: tuple[RawTable, ...] = (
    RawTable(
        "raw_eia930",
        "source=eia930/",
        (
            ("period_utc", "TIMESTAMP", "REQUIRED"),
            ("respondent", "STRING", "REQUIRED"),
            ("respondent_name", "STRING", "NULLABLE"),
            ("type", "STRING", "REQUIRED"),
            ("type_name", "STRING", "NULLABLE"),
            ("value_mwh", "FLOAT64", "NULLABLE"),
            ("value_units", "STRING", "NULLABLE"),
            *_INGEST,
        ),
    ),
    RawTable("raw_weather_point", "source=open_meteo_hf/", _WEATHER),
    RawTable("raw_weather_point_pd1", "source=open_meteo_pd1/", _WEATHER),
    RawTable(
        "raw_eia930_revisions",
        "source=eia930_revisions/",
        (
            ("detected_at", "TIMESTAMP", "REQUIRED"),
            ("run_id", "STRING", "REQUIRED"),
            ("respondent", "STRING", "REQUIRED"),
            ("type", "STRING", "REQUIRED"),
            ("period_utc", "TIMESTAMP", "REQUIRED"),
            ("kind", "STRING", "REQUIRED"),
            ("old_value_mwh", "FLOAT64", "NULLABLE"),
            ("new_value_mwh", "FLOAT64", "NULLABLE"),
        ),
    ),
)

MANIFEST_TABLE = RawTable(
    "raw_ingest_runs",
    "_manifests/",
    (
        ("run_id", "STRING", "REQUIRED"),
        ("started_at", "TIMESTAMP", "REQUIRED"),
        ("finished_at", "TIMESTAMP", "REQUIRED"),
        ("git_sha", "STRING", "NULLABLE"),
        ("github_run_url", "STRING", "NULLABLE"),
        ("manifest_json", "STRING", "REQUIRED"),
    ),
)


class Loader(Protocol):
    def ensure_dataset(self, dataset: str) -> None: ...
    def replace_table(
        self, dataset: str, table: str, schema: Sequence[Field], ndjson: bytes
    ) -> int: ...


def _rows_for(storage: Storage, table: RawTable) -> Iterator[dict[str, Any]]:
    names = {f[0] for f in table.schema}
    for key in storage.list(table.prefix):
        if not key.endswith(".ndjson.gz"):
            continue
        data = storage.read(key)
        if data is None:
            continue
        for rec in decode_ndjson_gz(data):
            extra = set(rec) - names
            if extra:
                raise ValueError(f"{key}: fields not in {table.name} schema: {sorted(extra)}")
            yield rec


def _manifest_rows(storage: Storage) -> Iterator[dict[str, Any]]:
    for key in storage.list(MANIFEST_TABLE.prefix):
        if not key.endswith(".json"):
            continue
        data = storage.read(key)
        if data is None:
            continue
        m = json.loads(data)
        yield {
            "run_id": m["run_id"],
            "started_at": m["started_at"],
            "finished_at": m["finished_at"],
            "git_sha": m.get("git_sha"),
            "github_run_url": m.get("github_run_url"),
            "manifest_json": json.dumps(m, sort_keys=True),
        }


def _ndjson(rows: Iterator[dict[str, Any]]) -> tuple[bytes, int]:
    lines = [json.dumps(r, sort_keys=True, separators=(",", ":")) for r in rows]
    return ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8"), len(lines)


@dataclass(frozen=True)
class TableLoad:
    table: str
    rows_sent: int
    rows_loaded: int


def load_all(storage: Storage, loader: Loader, dataset: str) -> list[TableLoad]:
    loader.ensure_dataset(dataset)
    results: list[TableLoad] = []
    for table in RAW_TABLES:
        body, sent = _ndjson(_rows_for(storage, table))
        loaded = loader.replace_table(dataset, table.name, table.schema, body)
        results.append(TableLoad(table.name, sent, loaded))
    body, sent = _ndjson(_manifest_rows(storage))
    loaded = loader.replace_table(dataset, MANIFEST_TABLE.name, MANIFEST_TABLE.schema, body)
    results.append(TableLoad(MANIFEST_TABLE.name, sent, loaded))
    for r in results:
        if r.rows_loaded != r.rows_sent:
            raise RuntimeError(
                f"{r.table}: sent {r.rows_sent} rows, BigQuery loaded {r.rows_loaded}"
            )
    return results


class BigQueryLoader:  # pragma: no cover - exercised only against real BigQuery in CI
    """Sandbox-safe loader: load jobs and DDL only, never DML or streaming."""

    def __init__(self, project: str, location: str = "US") -> None:
        from google.cloud import bigquery  # noqa: PLC0415 - optional [warehouse] extra

        self._bq = bigquery
        self._client = bigquery.Client(project=project, location=location)
        self._project = project
        self._location = location

    def ensure_dataset(self, dataset: str) -> None:
        ds = self._bq.Dataset(f"{self._project}.{dataset}")
        ds.location = self._location
        self._client.create_dataset(ds, exists_ok=True)

    def replace_table(
        self, dataset: str, table: str, schema: Sequence[Field], ndjson: bytes
    ) -> int:
        bq = self._bq
        table_id = f"{self._project}.{dataset}.{table}"
        fields = [bq.SchemaField(n, t, mode=m) for n, t, m in schema]
        if not ndjson:
            self._client.delete_table(table_id, not_found_ok=True)
            self._client.create_table(bq.Table(table_id, schema=fields))
            return 0
        config = bq.LoadJobConfig(
            source_format=bq.SourceFormat.NEWLINE_DELIMITED_JSON,
            write_disposition=bq.WriteDisposition.WRITE_TRUNCATE,
            schema=fields,
            ignore_unknown_values=False,
            max_bad_records=0,
        )
        job = self._client.load_table_from_file(io.BytesIO(ndjson), table_id, job_config=config)
        job.result()
        return int(job.output_rows or 0)
