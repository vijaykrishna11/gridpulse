from __future__ import annotations

from typing import Any

import pytest

from gridpulse.landing import (
    decode_ndjson_gz,
    diff_partition,
    eia_partition_key,
    encode_ndjson_gz,
    payload_digest,
    weather_partition_key,
    write_partition,
)
from gridpulse.storage import MemoryStorage


def recs(values: list[float | None]) -> list[dict[str, Any]]:
    return [
        {"period_utc": f"2026-12-10T{h:02d}:00:00Z", "value_mwh": v} for h, v in enumerate(values)
    ]


def test_partition_keys_are_hive_style() -> None:
    assert eia_partition_key("D", "ERCO", "2026-12-10") == (
        "source=eia930/type=D/respondent=ERCO/date=2026-12-10/data.ndjson.gz"
    )
    assert weather_partition_key("ERCO", "ERCO-houston", "2026-12-10").startswith(
        "source=open_meteo_hf/region=ERCO/point=ERCO-houston/date=2026-12-10/"
    )


def test_encoding_is_deterministic_and_roundtrips() -> None:
    a = encode_ndjson_gz([{"b": 1, "a": 2}])
    b = encode_ndjson_gz([{"a": 2, "b": 1}])
    assert a == b  # sorted keys + gzip mtime=0
    assert decode_ndjson_gz(a) == [{"a": 2, "b": 1}]


def test_nan_is_rejected() -> None:
    with pytest.raises(ValueError):
        encode_ndjson_gz([{"v": float("nan")}])


def test_digest_ignores_ingest_metadata() -> None:
    r = recs([1.0])
    stamped = [{**r[0], "ingested_at": "x", "run_id": "y"}]
    assert payload_digest(r) == payload_digest(stamped)


def _write(store: MemoryStorage, rows: list[dict[str, Any]], run: str) -> Any:
    return write_partition(
        store,
        "k.ndjson.gz",
        rows,
        sort_fields=("period_utc",),
        value_field="value_mwh",
        ingested_at=f"t-{run}",
        run_id=run,
    )


def test_create_then_replay_is_noop() -> None:
    store = MemoryStorage()
    first = _write(store, recs([1.0, 2.0]), "r1")
    before = store.objects["k.ndjson.gz"]
    second = _write(store, list(reversed(recs([1.0, 2.0]))), "r2")
    assert (first.status, second.status) == ("created", "unchanged")
    assert store.writes == 1 and store.objects["k.ndjson.gz"] == before
    stored = decode_ndjson_gz(before)
    assert {r["run_id"] for r in stored} == {"r1"}


def test_restatement_overwrites_and_records_revisions() -> None:
    store = MemoryStorage()
    _write(store, recs([1.0, 2.0, None]), "r1")
    res = _write(store, recs([1.0, 2.5, 3.0, 4.0]), "r2")
    assert res.status == "revised" and store.writes == 2
    kinds = sorted((r.kind, r.key[0][11:13], r.old_value, r.new_value) for r in res.revisions)
    assert kinds == [
        ("added", "03", None, 4.0),
        ("changed", "01", 2.0, 2.5),
        ("changed", "02", None, 3.0),
    ]
    stored = decode_ndjson_gz(store.objects["k.ndjson.gz"])
    assert len(stored) == 4 and {r["run_id"] for r in stored} == {"r2"}


def test_duplicate_natural_keys_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        _write(MemoryStorage(), recs([1.0]) + recs([2.0]), "r1")


def test_diff_removed() -> None:
    (rev,) = diff_partition(recs([1.0, 2.0]), recs([1.0]), ("period_utc",), "value_mwh")
    assert rev.kind == "removed" and rev.old_value == 2.0
