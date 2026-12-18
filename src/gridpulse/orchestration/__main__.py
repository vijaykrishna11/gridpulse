"""Run a GridPulse Dagster job in-process: ``python -m gridpulse.orchestration run <job>``.

GitHub Actions calls this; there is no Dagster server or database to keep running.
Each run uses a throwaway Dagster instance, prints its step results and exits
non-zero if any step or blocking check failed.
"""

from __future__ import annotations

import argparse
import importlib
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

JOB_NAMES = ("ingest", "warehouse", "forecast", "pipeline")


def dbt_parse(dbt_dir: Path) -> None:
    """Write dbt/target/manifest.json, which the dbt assets are built from."""
    env = {**os.environ, "DBT_PROFILES_DIR": str(dbt_dir)}
    env.setdefault("GCP_PROJECT_ID", "parse-only")
    env.setdefault("DBT_SEND_ANONYMOUS_USAGE_STATS", "false")
    subprocess.run(
        ["dbt", "parse", "--target", "ci", "--quiet"],  # noqa: S607 - dbt from the venv
        cwd=dbt_dir,
        env=env,
        check=True,
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m gridpulse.orchestration", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="print jobs and assets")
    r = sub.add_parser("run", help="run one job")
    r.add_argument("job", choices=JOB_NAMES)
    r.add_argument("--start", default="", help="first UTC day (default: rolling window)")
    r.add_argument("--end", default="", help="last UTC day, inclusive")
    r.add_argument("--sources", default="eia,weather,weather_pd1")
    r.add_argument("--regions", default="all")
    r.add_argument("--ahead-days", type=int, default=-1, help="0-2; default 1 rolling, 0 range")
    r.add_argument("--holdout-days", type=int, default=56)
    r.add_argument("--landing-root", default="landing")
    r.add_argument("--reports-dir", default="reports")
    r.add_argument("--site-dir", default="site")
    return p


def run_config(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "resources": {
            "workspace": {
                "config": {
                    "landing_root": args.landing_root,
                    "reports_dir": args.reports_dir,
                    "site_dir": args.site_dir,
                }
            },
            "window": {
                "config": {
                    "start": args.start,
                    "end": args.end,
                    "sources": args.sources,
                    "regions": args.regions,
                    "ahead_days": args.ahead_days,
                }
            },
            "settings": {"config": {"holdout_days": args.holdout_days}},
        }
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    dbt_dir = Path(os.environ.get("GRIDPULSE_DBT_DIR", "dbt")).resolve()
    if not (dbt_dir / "target" / "manifest.json").exists() or args.command == "run":
        dbt_parse(dbt_dir)
    d = importlib.import_module("gridpulse.orchestration.definitions")

    if args.command == "list":
        for name, job in d.JOBS.items():
            print(f"job {name}: {job.name}")
        graph = d.defs.resolve_asset_graph()
        for key in sorted(graph.get_all_asset_keys(), key=lambda k: k.to_user_string()):
            parents = sorted(p.to_user_string() for p in graph.get(key).parent_keys)
            print(f"asset {key.to_user_string()} <- {', '.join(parents) or '-'}")
        return 0

    job = d.defs.resolve_job_def(d.JOBS[args.job].name)
    result = job.execute_in_process(run_config=run_config(args), raise_on_error=False)
    for event in result.all_events:
        if event.is_step_failure or event.is_step_success:
            print(f"{event.event_type_value}: {event.step_key}")
    checks = result.get_asset_check_evaluations()
    for ev in checks:
        warn_only = ev.severity.value != "ERROR"
        state = "passed" if ev.passed else ("WARN" if warn_only else "FAILED")
        print(f"check {ev.asset_key.to_user_string()}:{ev.check_name} {state}")
    ok = result.success and all(ev.passed for ev in checks if ev.severity.value == "ERROR")
    _summary(args.job, result, checks, ok)
    return 0 if ok else 1


def _summary(job: str, result: Any, checks: Sequence[Any], ok: bool) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    mats = result.get_asset_materialization_events()
    lines = [
        f"## Dagster `{job}` job: {'success' if ok else 'failed'}",
        "",
        f"{len(mats)} assets materialized, "
        f"{sum(c.passed for c in checks)} of {len(checks)} asset checks passed"
        f" ({sum(not c.passed and c.severity.value != 'ERROR' for c in checks)} warn-level).",
        "",
    ]
    with Path(path).open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())
