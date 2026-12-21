"""GridPulse as an Airflow DAG: every step runs as its own Kubernetes pod.

The steps are the same ``gridpulse`` and ``dbt`` commands the scheduled GitHub
Actions run through Dagster, in the same order, on the same task image:

    sync_landing -> source_contracts -> ingest -> warehouse_enabled -> load_bq
      -> raw_freshness -> dbt_build -> forecast -> snapshot

Pods share one volume (``/work``) holding a checkout of the ``landing`` branch, the
reports and the snapshot. Nothing is pushed back to git: GitHub Actions stays the
production writer of the landing zone and the published snapshot.

Secrets never live here. ``EIA_API_KEY`` and ``GCP_PROJECT_ID`` come from the
Kubernetes Secret ``gridpulse-env`` and Google credentials from ``gridpulse-gcp``,
both created by ``scripts/airflow_kind.py secrets``.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any

from airflow.providers.cncf.kubernetes.operators.pod import KubernetesPodOperator
from airflow.providers.standard.operators.python import ShortCircuitOperator
from airflow.sdk import DAG, Param
from kubernetes.client import models as k8s

NAMESPACE = os.environ.get("GRIDPULSE_NAMESPACE", "airflow")
TASK_IMAGE = os.environ.get("GRIDPULSE_TASK_IMAGE", "gridpulse-task:local")
LANDING_REPO = os.environ.get(
    "GRIDPULSE_LANDING_REPO", "https://github.com/vijaykrishna11/gridpulse.git"
)
# Off by default: GitHub Actions already runs production on this cadence. Set
# GRIDPULSE_AIRFLOW_SCHEDULE="23 */3 * * *" to have this cluster run it too.
SCHEDULE = os.environ.get("GRIDPULSE_AIRFLOW_SCHEDULE") or None

WORK = "/work"
LANDING = f"{WORK}/landing"
REPORTS = f"{WORK}/reports"
GCP_KEY_DIR = "/var/secrets/gcp"


def _secret_env(name: str, secret: str) -> k8s.V1EnvVar:
    return k8s.V1EnvVar(
        name=name,
        value_from=k8s.V1EnvVarSource(
            secret_key_ref=k8s.V1SecretKeySelector(name=secret, key=name, optional=True)
        ),
    )


ENV = [
    _secret_env("EIA_API_KEY", "gridpulse-env"),
    _secret_env("GCP_PROJECT_ID", "gridpulse-env"),
    k8s.V1EnvVar(name="GOOGLE_APPLICATION_CREDENTIALS", value=f"{GCP_KEY_DIR}/credentials.json"),
    k8s.V1EnvVar(name="GRIDPULSE_WEATHER_MIN_INTERVAL_S", value="0.5"),
    k8s.V1EnvVar(name="DBT_PROFILES_DIR", value="/app/dbt"),
    k8s.V1EnvVar(name="DBT_SEND_ANONYMOUS_USAGE_STATS", value="false"),
    k8s.V1EnvVar(name="MLFLOW_DISABLE_AGENT_HINT", value="1"),
]
VOLUMES = [
    k8s.V1Volume(
        name="work",
        persistent_volume_claim=k8s.V1PersistentVolumeClaimVolumeSource(
            claim_name="gridpulse-work"
        ),
    ),
    k8s.V1Volume(
        name="gcp",
        # A Secret's name, not its value.
        secret=k8s.V1SecretVolumeSource(secret_name="gridpulse-gcp", optional=True),  # noqa: S106
    ),
]
MOUNTS = [
    k8s.V1VolumeMount(name="work", mount_path=WORK),
    k8s.V1VolumeMount(name="gcp", mount_path=GCP_KEY_DIR, read_only=True),
]


def step(task_id: str, script: str, **kwargs: Any) -> KubernetesPodOperator:
    """One pipeline step: a shell script run in a fresh pod of the task image."""
    return KubernetesPodOperator(
        task_id=task_id,
        name=f"gridpulse-{task_id.replace('_', '-')}",
        namespace=NAMESPACE,
        in_cluster=True,
        image=TASK_IMAGE,
        image_pull_policy="IfNotPresent",
        cmds=["bash", "-euo", "pipefail", "-c"],
        arguments=[script],
        env_vars=ENV,
        volumes=VOLUMES,
        volume_mounts=MOUNTS,
        get_logs=True,
        on_finish_action="delete_pod",
        startup_timeout_seconds=600,
        **kwargs,
    )


# Params are validated by Airflow before a run starts, so the patterns below are
# what keeps the shell scripts safe to template.
PARAMS = {
    "start": Param(
        "",
        type="string",
        pattern=r"^(\d{4}-\d{2}-\d{2})?$",
        description="First UTC day. Empty: rolling window (2 days ago..today).",
    ),
    "end": Param(
        "",
        type="string",
        pattern=r"^(\d{4}-\d{2}-\d{2})?$",
        description="Last UTC day, inclusive. Give with start.",
    ),
    "sources": Param("eia,weather,weather_pd1", type="string", pattern=r"^[a-z0-9_,]+$"),
    "regions": Param("all", type="string", pattern=r"^[A-Za-z,]+$"),
    "ahead_days": Param(
        1,
        type="integer",
        minimum=0,
        maximum=2,
        description="Days past end for EIA's day-ahead forecast and weather_pd1.",
    ),
    "holdout_days": Param(56, type="integer", minimum=7, maximum=120),
    "warehouse": Param(
        True, type="boolean", description="Off: stop after ingest (no Google credentials needed)."
    ),
}

SYNC_LANDING = f"""
if [ -d {LANDING}/.git ]; then
  git -C {LANDING} fetch --depth 1 origin landing
  git -C {LANDING} reset --hard -q FETCH_HEAD
  git -C {LANDING} clean -fdq
else
  rm -rf {LANDING}
  git clone -q --depth 1 --branch landing {LANDING_REPO} {LANDING}
fi
mkdir -p {REPORTS}
echo "landing at $(git -C {LANDING} log -1 --format='%h %cI')"
"""

SOURCE_CONTRACTS = f"""
gridpulse verify-eia-route --out {REPORTS}/verify-eia-route.json
gridpulse validate-regions --out {REPORTS}/validate-regions.json
feeds=$(echo "{{{{ params.sources }}}}" | tr ',' '\\n' | grep '^weather' | paste -sd, || true)
if [ -n "$feeds" ]; then
  gridpulse verify-weather-route --feeds "$feeds" --history-days 365 \\
    --out {REPORTS}/verify-weather-route.json
fi
"""

INGEST = f"""
start="{{{{ params.start }}}}"; end="{{{{ params.end }}}}"
if [ -z "$start" ] || [ -z "$end" ]; then
  start=$(date -u -d '2 days ago' +%F); end=$(date -u +%F)
fi
echo "window $start..$end, ahead {{{{ params.ahead_days }}}} day(s)"
gridpulse ingest --start "$start" --end "$end" --sources "{{{{ params.sources }}}}" \\
  --regions "{{{{ params.regions }}}}" --ahead-days {{{{ params.ahead_days }}}} \\
  --landing-root {LANDING}
"""

LOAD_BQ = f"gridpulse load-bq --landing-root {LANDING} --out {REPORTS}/load-bq.json"
# Fails when the newest raw hour is over 36 h old, so a stalled ingest can't pass.
RAW_FRESHNESS = "cd /app/dbt && dbt source freshness --target ci"
DBT_BUILD = "cd /app/dbt && dbt build --target ci"
# The cluster keeps its own MLflow store: the one on the landing branch records
# artifact paths on the GitHub runners, which don't exist in these pods.
FORECAST = f"""
gridpulse forecast --holdout-days {{{{ params.holdout_days }}}} --out-dir {REPORTS}/forecast \\
  --mlflow-uri file://{WORK}/mlruns
"""
SNAPSHOT = f"""
gridpulse snapshot --forecast-dir {REPORTS}/forecast --out {WORK}/site/data/snapshot.json
python - <<'EOF'
import json
overall = json.load(open("{REPORTS}/forecast/metrics.json"))["benchmark"]["overall"]
print("benchmark MAPE %:", {{k: v for k, v in overall.items() if k.endswith("_mape")}})
EOF
"""

with DAG(
    dag_id="gridpulse_pipeline",
    description="EIA-930 + Open-Meteo -> BigQuery -> dbt -> forecast, one pod per step",
    schedule=SCHEDULE,
    start_date=datetime(2026, 12, 1, tzinfo=UTC),
    catchup=False,
    max_active_runs=1,
    params=PARAMS,
    default_args={"retries": 1, "retry_delay": timedelta(minutes=2)},
    tags=["gridpulse", "kubernetes"],
    doc_md=__doc__,
) as dag:
    sync_landing = step("sync_landing", SYNC_LANDING)
    source_contracts = step("source_contracts", SOURCE_CONTRACTS)
    ingest = step("ingest", INGEST, execution_timeout=timedelta(minutes=60))
    warehouse_enabled = ShortCircuitOperator(
        task_id="warehouse_enabled",
        python_callable=lambda params: bool(params["warehouse"]),
        ignore_downstream_trigger_rules=True,
    )
    load_bq = step("load_bq", LOAD_BQ)
    raw_freshness = step("raw_freshness", RAW_FRESHNESS, retries=0)
    dbt_build = step("dbt_build", DBT_BUILD)
    forecast = step("forecast", FORECAST, execution_timeout=timedelta(minutes=45))
    snapshot = step("snapshot", SNAPSHOT)

    (
        sync_landing
        >> source_contracts
        >> ingest
        >> warehouse_enabled
        >> load_bq
        >> raw_freshness
        >> dbt_build
        >> forecast
        >> snapshot
    )
