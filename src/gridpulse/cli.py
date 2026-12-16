"""``gridpulse`` command line."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

from gridpulse import snapshot
from gridpulse.config import ConfigError, eia_api_key, float_env
from gridpulse.eia import EXPECTED_TYPES, EiaClient, EiaContractError
from gridpulse.http import HttpError, RateLimiter, RequestsHttpClient
from gridpulse.ingest import (
    CountingHttp,
    SourceSummary,
    build_manifest,
    github_run_url,
    ingest_eia,
    ingest_weather,
    manifest_markdown,
    new_run_id,
    write_manifest,
    write_revisions,
)
from gridpulse.regions import RegistryError, load_registry, select_regions
from gridpulse.seeds import render_seeds
from gridpulse.storage import LocalStorage
from gridpulse.timeutil import parse_day, to_iso_z, utcnow
from gridpulse.verify import Report, validate_regions, verify_eia_route, verify_weather_route
from gridpulse.warehouse import BigQueryLoader, load_all
from gridpulse.weather import FEEDS, OpenMeteoClient

log = logging.getLogger("gridpulse")


def _eia_client() -> tuple[EiaClient, CountingHttp]:
    http = CountingHttp(
        RequestsHttpClient(RateLimiter(float_env("GRIDPULSE_EIA_MIN_INTERVAL_S", 0.5)))
    )
    return EiaClient(http, eia_api_key()), http


def _emit(report: Report, out: str | None) -> int:
    doc = report.to_dict()
    print(json.dumps(doc, indent=2))
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    _step_summary(report.to_markdown())
    return 0 if report.ok else 1


def _step_summary(markdown: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with Path(path).open("a", encoding="utf-8") as fh:
            fh.write(markdown + "\n")


def cmd_regions(_: argparse.Namespace) -> int:
    for r in load_registry():
        pts = ", ".join(f"{p.id}({p.weight:.2f})" for p in r.points)
        print(f"{r.code:5} {r.timezone:20} {r.name}  [{pts}]")
    return 0


def cmd_verify_eia_route(args: argparse.Namespace) -> int:
    client, _ = _eia_client()
    return _emit(verify_eia_route(client, args.probe, utcnow().date()), args.out)


def cmd_validate_regions(args: argparse.Namespace) -> int:
    client, _ = _eia_client()
    return _emit(validate_regions(client, load_registry()), args.out)


def _weather_http() -> CountingHttp:
    return CountingHttp(
        RequestsHttpClient(RateLimiter(float_env("GRIDPULSE_WEATHER_MIN_INTERVAL_S", 0.25)))
    )


def cmd_verify_weather_route(args: argparse.Namespace) -> int:
    names = [s.strip() for s in args.feeds.split(",") if s.strip()]
    unknown = [n for n in names if n not in FEEDS]
    if unknown:
        raise SystemExit(f"unknown feeds {unknown}; choose from {sorted(FEEDS)}")
    region = select_regions(load_registry(), args.probe)[0]
    http = _weather_http()
    clients = {n: OpenMeteoClient(http, FEEDS[n]) for n in names}
    report = verify_weather_route(clients, region.points[0], utcnow().date(), args.history_days)
    return _emit(report, args.out)


def cmd_ingest(args: argparse.Namespace) -> int:
    start, end = parse_day(args.start), parse_day(args.end)
    if end < start:
        raise SystemExit("--end is before --start")
    if (end - start).days > 366:
        raise SystemExit("range capped at 366 days per run; split backfills")
    if not 0 <= args.ahead_days <= 2:
        raise SystemExit("--ahead-days must be 0, 1 or 2")
    ahead_end = end + timedelta(days=args.ahead_days)
    regions = select_regions(load_registry(), args.regions)
    sources = [s.strip() for s in args.sources.split(",") if s.strip()]
    types = [t.strip().upper() for t in args.types.split(",") if t.strip()]
    storage = LocalStorage(args.landing_root)
    run_id = new_run_id()
    started = to_iso_z(utcnow())
    summaries: dict[str, SourceSummary] = {}
    revisions_obj: str | None = None

    if "eia" in sources:
        client, counter = _eia_client()
        summary, revs = ingest_eia(
            client, storage, regions, types, start, ahead_end, run_id=run_id, ingested_at=started
        )
        summary.requests = counter.count
        summary.extra["request_seconds"] = round(counter.seconds, 1)
        summaries["eia930"] = summary
        revisions_obj = write_revisions(storage, revs, run_id=run_id, day=started[:10])
    for name, feed in FEEDS.items():
        if name not in sources:
            continue
        whttp = _weather_http()
        wsummary = ingest_weather(
            OpenMeteoClient(whttp, feed),
            storage,
            regions,
            start,
            ahead_end if feed.name == "pd1" else end,
            run_id=run_id,
            ingested_at=started,
        )
        wsummary.requests = whttp.count
        wsummary.extra["request_seconds"] = round(whttp.seconds, 1)
        summaries[feed.source] = wsummary

    params: dict[str, Any] = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "ahead_days": args.ahead_days,
        "sources": sources,
        "types": types,
        "regions": [r.code for r in regions],
    }
    manifest = build_manifest(
        run_id=run_id,
        started_at=started,
        params=params,
        sources=summaries,
        revisions_object=revisions_obj,
    )
    key = write_manifest(storage, manifest)
    print(json.dumps(manifest, indent=2))
    log.info("manifest written to %s", key)
    _step_summary(manifest_markdown(manifest))
    return 0


def cmd_export_seeds(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stale = []
    for name, text in render_seeds(load_registry()).items():
        path = out / name
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if args.check:
            if current != text:
                stale.append(name)
        else:
            path.write_text(text, encoding="utf-8")
    if stale:
        print(f"seeds out of date: {', '.join(stale)}; run gridpulse export-seeds", file=sys.stderr)
        return 1
    return 0


def cmd_load_bq(args: argparse.Namespace) -> int:
    project = args.project or os.environ.get("GCP_PROJECT_ID", "")
    if not project:
        raise ConfigError("GCP project id missing: pass --project or set GCP_PROJECT_ID")
    loader = BigQueryLoader(project, location=args.location)
    results = load_all(LocalStorage(args.landing_root), loader, args.dataset)
    lines = ["## BigQuery raw load", "", "| table | rows loaded |", "|---|---:|"]
    for r in results:
        print(f"{args.dataset}.{r.table}: {r.rows_loaded} rows")
        lines.append(f"| `{r.table}` | {r.rows_loaded} |")
    _step_summary("\n".join(lines) + "\n")
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(
            json.dumps([r.__dict__ for r in results], indent=2) + "\n", encoding="utf-8"
        )
    return 0


def cmd_forecast(args: argparse.Namespace) -> int:
    from gridpulse import forecast_job  # noqa: PLC0415 - optional [forecast] extra

    if args.input:
        raw = forecast_job.read_csv(args.input)
        bytes_processed = None
    else:
        project = args.project or os.environ.get("GCP_PROJECT_ID", "")
        if not project:
            raise ConfigError("GCP project id missing: pass --project or set GCP_PROJECT_ID")
        raw = forecast_job.fetch_bigquery(project, args.location)
        bytes_processed = raw.attrs.get("bytes_processed")
    result = forecast_job.run(raw, args.holdout_days)
    out_dir = Path(args.out_dir)
    run_url = github_run_url()
    run_id = new_run_id()
    extra: dict[str, Any] = {
        "run_id": run_id,
        "github_run_url": run_url,
        "generated_at": to_iso_z(utcnow()),
        "input_rows": len(raw),
        "bigquery_bytes_processed": bytes_processed,
    }
    forecast_job.write_outputs(result, out_dir, extra)
    if args.mlflow_uri:
        mlflow_run = forecast_job.log_mlflow(result, out_dir, args.mlflow_uri, run_id)
        log.info("mlflow run %s", mlflow_run)
    o = result.metrics["benchmark"]["overall"]
    lines = [
        "## Day-ahead benchmark (holdout)",
        "",
        f"Holdout {result.metrics['holdout_start_utc']} to {result.metrics['holdout_end_utc']}, "
        f"{o['hours_scored']} of {o['hours_in_holdout']} region-hours scored.",
        "",
        "| forecaster | MAPE % |",
        "|---|---:|",
        f"| GridPulse | {o['gridpulse_mape']:.2f} |",
        f"| EIA day-ahead | {o['eia_mape']:.2f} |",
        f"| persistence (same hour last week) | {o['persistence_mape']:.2f} |",
    ]
    print("\n".join(lines))
    _step_summary("\n".join(lines) + "\n")
    return 0


def cmd_snapshot(args: argparse.Namespace) -> int:
    doc = snapshot.write(Path(args.forecast_dir), Path(args.out), load_registry())
    print(f"snapshot: {len(doc['regions'])} regions, generated {doc['generated_at']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gridpulse", description=__doc__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("regions", help="list the region registry").set_defaults(func=cmd_regions)

    v = sub.add_parser("verify-eia-route", help="check the EIA-930 route contract live")
    v.add_argument("--probe", default="ERCO", help="respondent used for the sample pull")
    v.add_argument("--out", help="write the JSON report here")
    v.set_defaults(func=cmd_verify_eia_route)

    r = sub.add_parser("validate-regions", help="check registry codes against EIA's facet list")
    r.add_argument("--out", help="write the JSON report here")
    r.set_defaults(func=cmd_validate_regions)

    w = sub.add_parser("verify-weather-route", help="check Open-Meteo feeds live")
    w.add_argument("--feeds", default="weather,weather_pd1", help="comma list of feeds")
    w.add_argument("--probe", default="ERCO", help="region whose first weather point is used")
    w.add_argument("--history-days", type=int, default=0, help="also probe a day this far back")
    w.add_argument("--out", help="write the JSON report here")
    w.set_defaults(func=cmd_verify_weather_route)

    i = sub.add_parser("ingest", help="ingest a UTC day range into the landing zone")
    i.add_argument("--start", required=True, help="first UTC day, YYYY-MM-DD")
    i.add_argument("--end", required=True, help="last UTC day (inclusive), YYYY-MM-DD")
    i.add_argument("--sources", default="eia,weather", help="comma list: eia,weather,weather_pd1")
    i.add_argument("--types", default=",".join(EXPECTED_TYPES), help="EIA type codes")
    i.add_argument("--regions", default="all", help="comma list of codes, or 'all'")
    i.add_argument(
        "--ahead-days",
        type=int,
        default=0,
        help="extend --end this many days for EIA (day-ahead forecast) and weather_pd1",
    )
    i.add_argument("--landing-root", default="landing", help="landing zone directory")
    i.set_defaults(func=cmd_ingest)

    f = sub.add_parser("forecast", help="train, benchmark against EIA, forecast ahead")
    f.add_argument("--input", help="CSV of fct_demand_hourly instead of BigQuery (tests)")
    f.add_argument("--project", help="defaults to $GCP_PROJECT_ID")
    f.add_argument("--location", default="US")
    f.add_argument("--holdout-days", type=int, default=56)
    f.add_argument("--out-dir", default="reports/forecast")
    f.add_argument("--mlflow-uri", default="", help="e.g. file:./mlruns; empty skips MLflow")
    f.set_defaults(func=cmd_forecast)

    n = sub.add_parser("snapshot", help="build the static JSON every serving surface reads")
    n.add_argument("--forecast-dir", default="reports/forecast")
    n.add_argument("--out", default="site/data/snapshot.json")
    n.set_defaults(func=cmd_snapshot)

    s = sub.add_parser("export-seeds", help="write dbt seeds from the region registry")
    s.add_argument("--out", default="dbt/seeds")
    s.add_argument("--check", action="store_true", help="fail if committed seeds are stale")
    s.set_defaults(func=cmd_export_seeds)

    b = sub.add_parser("load-bq", help="full-refresh BigQuery raw tables from the landing zone")
    b.add_argument("--landing-root", default="landing")
    b.add_argument("--project", help="defaults to $GCP_PROJECT_ID")
    b.add_argument("--dataset", default="gridpulse_raw")
    b.add_argument("--location", default="US")
    b.add_argument("--out", help="write a JSON load report here")
    b.set_defaults(func=cmd_load_bq)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        rc: int = args.func(args)
    except (ConfigError, RegistryError, HttpError, EiaContractError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
