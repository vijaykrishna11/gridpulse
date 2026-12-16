"""Ingest orchestration: fetch -> partition -> overwrite-or-skip -> manifest."""

from __future__ import annotations

import json
import logging
import os
import secrets
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from gridpulse import __version__
from gridpulse.eia import EiaClient, EiaRow
from gridpulse.http import HttpClient, Params
from gridpulse.landing import (
    PartitionResult,
    eia_partition_key,
    encode_ndjson_gz,
    manifest_key,
    revisions_key,
    weather_partition_key,
    write_partition,
)
from gridpulse.regions import Region
from gridpulse.storage import Storage
from gridpulse.timeutil import iter_days, to_iso_z, utcnow
from gridpulse.weather import OpenMeteoClient, WeatherRow

log = logging.getLogger("gridpulse.ingest")


class CountingHttp:
    """Decorator that counts and times requests per client, for the manifest and logs."""

    def __init__(self, inner: HttpClient, log_every: int = 25) -> None:
        self._inner = inner
        self._log_every = log_every
        self.count = 0
        self.seconds = 0.0

    def get_json(self, url: str, params: Params) -> Any:
        self.count += 1
        t0 = time.monotonic()
        try:
            return self._inner.get_json(url, params)
        finally:
            self.seconds += time.monotonic() - t0
            if self._log_every and self.count % self._log_every == 0:
                host = urlsplit(url).hostname
                log.info("%s: %d requests, %.1f s in requests", host, self.count, self.seconds)


def new_run_id() -> str:
    gh_run = os.environ.get("GITHUB_RUN_ID")
    if gh_run:
        return f"gh-{gh_run}-{os.environ.get('GITHUB_RUN_ATTEMPT', '1')}"
    return f"local-{utcnow().strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(3)}"


def github_run_url() -> str | None:
    server, repo, run = (
        os.environ.get("GITHUB_SERVER_URL"),
        os.environ.get("GITHUB_REPOSITORY"),
        os.environ.get("GITHUB_RUN_ID"),
    )
    return f"{server}/{repo}/actions/runs/{run}" if server and repo and run else None


@dataclass
class SourceSummary:
    rows: int = 0
    requests: int = 0
    partitions: Counter[str] = field(default_factory=Counter)
    revisions: Counter[str] = field(default_factory=Counter)
    extra: dict[str, Any] = field(default_factory=dict)

    def absorb(self, result: PartitionResult) -> None:
        self.rows += result.rows
        self.partitions[result.status] += 1
        for rev in result.revisions:
            self.revisions[rev.kind] += 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "rows": self.rows,
            "requests": self.requests,
            "partitions": dict(sorted(self.partitions.items())),
            "revisions": dict(sorted(self.revisions.items())),
            **self.extra,
        }


def ingest_eia(
    client: EiaClient,
    storage: Storage,
    regions: Sequence[Region],
    types: Sequence[str],
    start: date,
    end: date,
    *,
    run_id: str,
    ingested_at: str,
) -> tuple[SourceSummary, list[dict[str, Any]]]:
    codes = [r.code for r in regions]
    groups: dict[tuple[str, str, str], list[EiaRow]] = defaultdict(list)
    seen: set[tuple[str, str, str]] = set()
    duplicates = 0
    for row in client.iter_region_data(codes, types, start, end):
        if row.key() in seen:
            duplicates += 1  # paging overlap or API duplicate; first one wins
            continue
        seen.add(row.key())
        groups[(row.type, row.respondent, row.period_utc[:10])].append(row)

    summary = SourceSummary()
    revision_records: list[dict[str, Any]] = []
    for (type_code, respondent, day), rows in sorted(groups.items()):
        result = write_partition(
            storage,
            eia_partition_key(type_code, respondent, day),
            [r.to_record() for r in rows],
            sort_fields=("period_utc",),
            value_field="value_mwh",
            ingested_at=ingested_at,
            run_id=run_id,
        )
        summary.absorb(result)
        for rev in result.revisions:
            revision_records.append(
                {
                    "detected_at": ingested_at,
                    "run_id": run_id,
                    "respondent": respondent,
                    "type": type_code,
                    "period_utc": rev.key[0],
                    "kind": rev.kind,
                    "old_value_mwh": rev.old_value,
                    "new_value_mwh": rev.new_value,
                }
            )

    hours = 24 * len(list(iter_days(start, end)))
    coverage: dict[str, dict[str, int]] = {}
    for type_code in types:
        coverage[type_code] = {}
        for code in codes:
            got = sum(len(v) for (t, r, _), v in groups.items() if t == type_code and r == code)
            coverage[type_code][code] = got
    summary.extra = {
        "api_version": client.last_api_version,
        "expected_rows": hours * len(codes) * len(types),
        "duplicates_dropped": duplicates,
        "null_values": sum(1 for v in groups.values() for r in v if r.value_mwh is None),
        "rows_by_type_respondent": coverage,
    }
    return summary, revision_records


def ingest_weather(
    client: OpenMeteoClient,
    storage: Storage,
    regions: Sequence[Region],
    start: date,
    end: date,
    *,
    run_id: str,
    ingested_at: str,
) -> SourceSummary:
    summary = SourceSummary()
    for region in regions:
        for point in region.points:
            by_day: dict[str, list[WeatherRow]] = defaultdict(list)
            for row in client.iter_point(region, point, start, end):
                by_day[row.time_utc[:10]].append(row)
            for day, rows in sorted(by_day.items()):
                result = write_partition(
                    storage,
                    weather_partition_key(
                        region.code, point.key(region.code), day, client.feed.source
                    ),
                    [r.to_record() for r in rows],
                    sort_fields=("time_utc",),
                    value_field="temperature_2m",
                    ingested_at=ingested_at,
                    run_id=run_id,
                )
                summary.absorb(result)
    summary.extra = {"points": sum(len(r.points) for r in regions)}
    return summary


def write_revisions(
    storage: Storage, records: list[dict[str, Any]], *, run_id: str, day: str
) -> str | None:
    if not records:
        return None
    key = revisions_key(day, run_id)
    storage.write(key, encode_ndjson_gz(records))
    return key


def build_manifest(
    *,
    run_id: str,
    started_at: str,
    params: dict[str, Any],
    sources: dict[str, SourceSummary],
    revisions_object: str | None,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "gridpulse_version": __version__,
        "started_at": started_at,
        "finished_at": to_iso_z(utcnow()),
        "git_sha": os.environ.get("GITHUB_SHA"),
        "github_run_url": github_run_url(),
        "params": params,
        "sources": {name: s.to_dict() for name, s in sources.items()},
        "revisions_object": revisions_object,
    }


def write_manifest(storage: Storage, manifest: dict[str, Any]) -> str:
    key = manifest_key(manifest["started_at"][:10], manifest["run_id"])
    storage.write(key, (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode())
    return key


def manifest_markdown(manifest: dict[str, Any]) -> str:
    """Render a GitHub step summary. Every number here comes from the manifest."""
    lines = [f"## GridPulse ingest `{manifest['run_id']}`", ""]
    p = manifest["params"]
    lines.append(f"Range **{p['start']} -> {p['end']}** (UTC), {len(p['regions'])} regions")
    lines.append("")
    lines.append("| source | rows | requests | partitions | revisions |")
    lines.append("|---|---:|---:|---|---|")
    for name, s in manifest["sources"].items():
        parts = ", ".join(f"{k}={v}" for k, v in s["partitions"].items()) or "-"
        revs = ", ".join(f"{k}={v}" for k, v in s["revisions"].items()) or "-"
        lines.append(f"| {name} | {s['rows']} | {s['requests']} | {parts} | {revs} |")
    eia = manifest["sources"].get("eia930")
    if eia:
        lines += [
            "",
            f"EIA expected rows: {eia['expected_rows']}, received: {eia['rows']}, "
            f"null values: {eia['null_values']}, duplicates dropped: "
            f"{eia['duplicates_dropped']}, apiVersion: {eia['api_version']}",
        ]
    return "\n".join(lines) + "\n"
