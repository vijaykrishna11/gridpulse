"""Landing zone: gzipped NDJSON in Hive-style partitions.

Layout (one logical partition == one object key, overwritten on replay)::

    source=eia930/type=D/respondent=ERCO/date=2026-12-10/data.ndjson.gz
    source=open_meteo_hf/region=ERCO/point=ERCO-houston/date=2026-12-10/data.ndjson.gz
    source=eia930_revisions/detected_date=2026-12-16/run=<run_id>.ndjson.gz
    _manifests/date=2026-12-16/run=<run_id>.json

Each partition is serialised deterministically (sorted keys, sorted rows,
gzip mtime=0). A replay that sees the same *payload* leaves the object
untouched, so re-running a day is a byte-level no-op. A replay that sees a
different payload overwrites the object and records every changed value in the
revisions ledger: EIA restates published values, and that ledger is the
evidence.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from gridpulse.storage import Storage

INGEST_FIELDS = ("ingested_at", "run_id")
DATA_FILE = "data.ndjson.gz"


def eia_partition_key(type_code: str, respondent: str, day: str) -> str:
    return f"source=eia930/type={type_code}/respondent={respondent}/date={day}/{DATA_FILE}"


def weather_partition_key(
    region: str, point_key: str, day: str, source: str = "open_meteo_hf"
) -> str:
    return f"source={source}/region={region}/point={point_key}/date={day}/{DATA_FILE}"


def revisions_key(detected_day: str, run_id: str) -> str:
    return f"source=eia930_revisions/detected_date={detected_day}/run={run_id}.ndjson.gz"


def manifest_key(day: str, run_id: str) -> str:
    return f"_manifests/date={day}/run={run_id}.json"


def encode_ndjson_gz(records: Iterable[Mapping[str, Any]]) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, compresslevel=9) as gz:
        for rec in records:
            line = json.dumps(rec, sort_keys=True, separators=(",", ":"), allow_nan=False)
            gz.write(line.encode("utf-8") + b"\n")
    return buf.getvalue()


def decode_ndjson_gz(data: bytes) -> list[dict[str, Any]]:
    text = gzip.decompress(data).decode("utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def payload_of(record: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in record.items() if k not in INGEST_FIELDS}


def payload_digest(records: Iterable[Mapping[str, Any]]) -> str:
    h = hashlib.sha256()
    for rec in records:
        h.update(json.dumps(payload_of(rec), sort_keys=True, separators=(",", ":")).encode())
        h.update(b"\n")
    return h.hexdigest()


RevisionKind = Literal["changed", "added", "removed"]


@dataclass(frozen=True)
class Revision:
    kind: RevisionKind
    key: tuple[str, ...]
    old_value: Any
    new_value: Any


def diff_partition(
    old: list[dict[str, Any]],
    new: list[dict[str, Any]],
    key_fields: tuple[str, ...],
    value_field: str,
) -> list[Revision]:
    def index(rows: list[dict[str, Any]]) -> dict[tuple[str, ...], Any]:
        return {tuple(str(r[f]) for f in key_fields): r.get(value_field) for r in rows}

    o, n = index(old), index(new)
    out: list[Revision] = []
    for k in sorted(o.keys() | n.keys()):
        if k not in o:
            out.append(Revision("added", k, None, n[k]))
        elif k not in n:
            out.append(Revision("removed", k, o[k], None))
        elif o[k] != n[k]:
            out.append(Revision("changed", k, o[k], n[k]))
    return out


PartitionStatus = Literal["created", "unchanged", "revised"]


@dataclass
class PartitionResult:
    key: str
    status: PartitionStatus
    rows: int
    digest: str
    revisions: list[Revision] = field(default_factory=list)


def write_partition(
    storage: Storage,
    key: str,
    records: list[dict[str, Any]],
    *,
    sort_fields: tuple[str, ...],
    value_field: str,
    ingested_at: str,
    run_id: str,
) -> PartitionResult:
    """Overwrite ``key`` with ``records`` unless the payload is identical."""
    rows = sorted(records, key=lambda r: tuple(str(r[f]) for f in sort_fields))
    keys = [tuple(str(r[f]) for f in sort_fields) for r in rows]
    if len(set(keys)) != len(keys):
        raise ValueError(f"duplicate natural keys in partition {key}")
    digest = payload_digest(rows)
    existing_bytes = storage.read(key)
    revisions: list[Revision] = []
    if existing_bytes is not None:
        existing = sorted(
            decode_ndjson_gz(existing_bytes),
            key=lambda r: tuple(str(r[f]) for f in sort_fields),
        )
        if payload_digest(existing) == digest:
            return PartitionResult(key, "unchanged", len(rows), digest)
        revisions = diff_partition(existing, rows, sort_fields, value_field)
    stamped = [{**payload_of(r), "ingested_at": ingested_at, "run_id": run_id} for r in rows]
    storage.write(key, encode_ndjson_gz(stamped))
    status: PartitionStatus = "created" if existing_bytes is None else "revised"
    return PartitionResult(key, status, len(rows), digest, revisions)
