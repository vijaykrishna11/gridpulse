"""Run GridPulse on Apache Airflow in a local kind (Kubernetes-in-Docker) cluster.

Works the same on Windows (Docker Desktop), macOS and Linux, and is what CI runs:

    python scripts/airflow_kind.py up        # cluster, images, postgres, Airflow
    python scripts/airflow_kind.py secrets   # EIA key, GCP project, Google credentials
    python scripts/airflow_kind.py run       # trigger the DAG and wait for it
    python scripts/airflow_kind.py ui        # Airflow UI on http://localhost:8080
    python scripts/airflow_kind.py down      # delete the cluster

Needs docker, kind, kubectl and helm on PATH. Nothing here costs money: the cluster
is containers on your own machine, and the pipeline uses the same free BigQuery
sandbox and APIs as the GitHub Actions runs.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLUSTER = "gridpulse"
NS = "airflow"
RELEASE = "airflow"
CHART_VERSION = "1.22.0"
DAG_ID = "gridpulse_pipeline"
IMAGES = {
    "gridpulse-task:local": "airflow/images/task.Dockerfile",
    "gridpulse-airflow:local": "airflow/images/airflow.Dockerfile",
}
TERMINAL = {"success", "failed", "skipped", "upstream_failed", "removed"}
FAILED = {"failed", "upstream_failed"}


def tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        sys.exit(f"{name} not found on PATH; see docs/AIRFLOW_KIND.md for install steps")
    return path


def sh(*args: str, check: bool = True, capture: bool = False, stdin: str | None = None) -> str:
    print("+", " ".join(args), flush=True)
    res = subprocess.run(  # noqa: S603 - fixed tools, arguments built here
        [tool(args[0]), *args[1:]],
        check=check,
        text=True,
        input=stdin,
        stdout=subprocess.PIPE if capture else None,
    )
    return res.stdout or ""


def kubectl(*args: str, **kw: object) -> str:
    return sh("kubectl", "--context", f"kind-{CLUSTER}", "-n", NS, *args, **kw)  # type: ignore[arg-type]


def apply_secret(name: str, data: dict[str, bytes]) -> None:
    """Create or update a Secret through stdin, so values never show in a process list."""
    manifest = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": name, "namespace": NS},
        "type": "Opaque",
        "data": {k: base64.b64encode(v).decode() for k, v in data.items()},
    }
    kubectl("apply", "-f", "-", stdin=json.dumps(manifest))


def secret_exists(name: str) -> bool:
    out = kubectl("get", "secret", name, "--ignore-not-found", "-o", "name", capture=True)
    return bool(out.strip())


# ----------------------------------------------------------------------------- up


def cmd_up(args: argparse.Namespace) -> int:
    clusters = sh("kind", "get", "clusters", capture=True).split()
    if CLUSTER not in clusters:
        sh("kind", "create", "cluster", "--config", str(ROOT / "airflow/kind/cluster.yaml"))
    for image, dockerfile in IMAGES.items():
        sh("docker", "build", "-f", str(ROOT / dockerfile), "-t", image, str(ROOT))
        sh("kind", "load", "docker-image", image, "--name", CLUSTER)

    ns = sh(
        "kubectl",
        "--context",
        f"kind-{CLUSTER}",
        "get",
        "ns",
        NS,
        "--ignore-not-found",
        "-o",
        "name",
        capture=True,
    )
    if not ns.strip():
        sh("kubectl", "--context", f"kind-{CLUSTER}", "create", "namespace", NS)

    if not secret_exists("gridpulse-postgres"):
        password = secrets.token_urlsafe(24)  # local only, generated, never written to disk
        uri = f"postgresql://airflow:{password}@gridpulse-postgres.{NS}:5432/airflow"
        apply_secret("gridpulse-postgres", {"password": password.encode()})
        apply_secret("gridpulse-airflow-metadata", {"connection": uri.encode()})
    kubectl("apply", "-f", str(ROOT / "airflow/k8s/base.yaml"))
    kubectl("rollout", "status", "deployment/gridpulse-postgres", "--timeout=300s")

    chart = args.chart
    if not chart:
        sh("helm", "repo", "add", "apache-airflow", "https://airflow.apache.org", "--force-update")
        chart = "apache-airflow/airflow"
    sh(
        "helm",
        "upgrade",
        "--install",
        RELEASE,
        chart,
        "--version",
        CHART_VERSION,
        "--kube-context",
        f"kind-{CLUSTER}",
        "-n",
        NS,
        "-f",
        str(ROOT / "airflow/helm/values.yaml"),
        "--wait",
        "--timeout",
        "20m",
    )
    print("Airflow is up. Next: python scripts/airflow_kind.py secrets, then run.")
    return 0


# ------------------------------------------------------------------------ secrets


def default_adc() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", "")) / "gcloud/application_default_credentials.json"
    return Path.home() / ".config/gcloud/application_default_credentials.json"


def cmd_secrets(args: argparse.Namespace) -> int:
    env: dict[str, bytes] = {}
    for name in ("EIA_API_KEY", "GCP_PROJECT_ID"):
        if os.environ.get(name):
            env[name] = os.environ[name].encode()
        else:
            print(f"warning: {name} is not set in this shell; steps that need it will fail")
    apply_secret("gridpulse-env", env)

    creds = Path(
        args.credentials or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or default_adc()
    )
    if creds.is_file():
        apply_secret("gridpulse-gcp", {"credentials.json": creds.read_bytes()})
        print(f"Google credentials loaded from {creds}")
    else:
        print(
            "No Google credentials found: run `gcloud auth application-default login`, "
            "or trigger with --no-warehouse to stop after ingest."
        )
    return 0


# ---------------------------------------------------------------------------- run


def scheduler_pod() -> str:
    out = kubectl("get", "pods", "-l", "component=scheduler", "-o", "name", capture=True)
    pods = out.split()
    if not pods:
        sys.exit("no scheduler pod; run `up` first")
    return pods[0]


def airflow(*args: str, capture: bool = True, check: bool = True) -> str:
    return kubectl(
        "exec",
        scheduler_pod(),
        "-c",
        "scheduler",
        "--",
        "airflow",
        *args,
        capture=capture,
        check=check,
    )


def wait_for_dag(timeout_s: int = 300) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if DAG_ID in airflow("dags", "list", "-o", "plain", check=False):
            return
        errors = airflow("dags", "list-import-errors", check=False)
        if DAG_ID in errors or "gridpulse_pipeline.py" in errors:
            sys.exit(f"DAG failed to import:\n{errors}")
        time.sleep(10)
    sys.exit(f"{DAG_ID} was not parsed within {timeout_s}s")


def task_states(run_id: str) -> dict[str, str]:
    out = airflow("tasks", "states-for-dag-run", DAG_ID, run_id, "-o", "json", check=False)
    # Airflow logs "[info] ..." lines before the JSON, so start at the JSON list.
    start = out.find('[{"')
    if start < 0:
        return {}
    try:
        rows, _ = json.JSONDecoder().raw_decode(out, start)
    except json.JSONDecodeError:
        return {}
    return {r["task_id"]: str(r.get("state") or "none") for r in rows}


def save_logs(run_id: str, dest: Path) -> None:
    pod = scheduler_pod()
    base = f"/opt/airflow/logs/dag_id={DAG_ID}/run_id={run_id}"
    listing = kubectl(
        "exec",
        pod,
        "-c",
        "scheduler",
        "--",
        "find",
        base,
        "-name",
        "*.log",
        capture=True,
        check=False,
    )
    dest.mkdir(parents=True, exist_ok=True)
    for path in listing.split():
        text = kubectl("exec", pod, "-c", "scheduler", "--", "cat", path, capture=True, check=False)
        name = path.removeprefix(base + "/").replace("/", "__")
        (dest / name).write_text(text, encoding="utf-8")
    print(f"task logs saved to {dest}")


def cmd_run(args: argparse.Namespace) -> int:
    wait_for_dag()
    conf: dict[str, object] = {"warehouse": not args.no_warehouse}
    if args.start:
        conf.update(start=args.start, end=args.end or args.start, ahead_days=args.ahead_days)
    run_id = "kind__" + datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    airflow("dags", "unpause", DAG_ID)
    airflow(
        "dags", "trigger", DAG_ID, "--run-id", run_id, "--conf", json.dumps(conf), capture=False
    )

    deadline = time.monotonic() + args.timeout_min * 60
    states: dict[str, str] = {}
    last = ""
    while time.monotonic() < deadline:
        states = task_states(run_id)
        line = ", ".join(f"{t}={s}" for t, s in states.items())
        if line != last:
            print(datetime.now(UTC).strftime("%H:%M:%S"), line, flush=True)
            last = line
        if states and all(s in TERMINAL for s in states.values()):
            break
        time.sleep(20)

    if args.logs_dir:
        save_logs(run_id, Path(args.logs_dir))
    _summary(run_id, states)
    if not states or any(s not in TERMINAL for s in states.values()):
        print(f"run {run_id} did not finish within {args.timeout_min} min")
        return 1
    failed = [t for t, s in states.items() if s in FAILED]
    print(f"run {run_id}: {'failed: ' + ', '.join(failed) if failed else 'success'}")
    return 1 if failed else 0


def _summary(run_id: str, states: dict[str, str]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = [
        f"## Airflow `{DAG_ID}` on kind, run `{run_id}`",
        "",
        "| task | state |",
        "|---|---|",
        *(f"| {t} | {s} |" for t, s in states.items()),
        "",
    ]
    with Path(path).open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


# --------------------------------------------------------------------- ui, down


def cmd_ui(_: argparse.Namespace) -> int:
    print("Airflow UI: http://localhost:8080 (Ctrl+C to stop)")
    kubectl("port-forward", f"svc/{RELEASE}-api-server", "8080:8080")
    return 0


def cmd_status(_: argparse.Namespace) -> int:
    kubectl("get", "pods")
    return 0


def cmd_down(_: argparse.Namespace) -> int:
    sh("kind", "delete", "cluster", "--name", CLUSTER)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="command", required=True)
    up = sub.add_parser("up", help="create the cluster and install Airflow")
    up.add_argument("--chart", help="local chart .tgz instead of the Apache Helm repo")
    s = sub.add_parser("secrets", help="load EIA key, GCP project and credentials")
    s.add_argument("--credentials", help="Google credentials JSON (default: gcloud ADC)")
    r = sub.add_parser("run", help="trigger the DAG and wait for the result")
    r.add_argument("--start", help="first UTC day (default: rolling window)")
    r.add_argument("--end", help="last UTC day")
    r.add_argument("--ahead-days", type=int, default=0)
    r.add_argument("--no-warehouse", action="store_true", help="stop after ingest")
    r.add_argument("--timeout-min", type=int, default=90)
    r.add_argument("--logs-dir", help="save every task log here")
    sub.add_parser("ui", help="port-forward the Airflow UI to localhost:8080")
    sub.add_parser("status", help="list the cluster's pods")
    sub.add_parser("down", help="delete the cluster")
    args = p.parse_args(argv)
    handlers = {
        "up": cmd_up,
        "secrets": cmd_secrets,
        "run": cmd_run,
        "ui": cmd_ui,
        "status": cmd_status,
        "down": cmd_down,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
