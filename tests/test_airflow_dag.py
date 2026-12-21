"""The Airflow DAG imports cleanly and keeps the pipeline's order.

Runs only where Airflow is installed (the ``airflow-dag`` CI job); the end-to-end
run on a kind cluster is the ``airflow-kind`` workflow.
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("airflow")
pytest.importorskip("airflow.providers.cncf.kubernetes")

try:
    from airflow.dag_processing.dagbag import DagBag
except ImportError:  # older Airflow 3
    from airflow.models.dagbag import DagBag

DAGS = Path(__file__).resolve().parents[1] / "airflow" / "dags"
ORDER = [
    "sync_landing",
    "source_contracts",
    "ingest",
    "warehouse_enabled",
    "load_bq",
    "raw_freshness",
    "dbt_build",
    "forecast",
    "snapshot",
]


@pytest.fixture(scope="module")
def dag() -> Any:
    bag = DagBag(dag_folder=str(DAGS), include_examples=False)
    assert bag.import_errors == {}
    return bag.dags["gridpulse_pipeline"]


def test_steps_run_in_pipeline_order(dag: Any) -> None:
    assert sorted(dag.task_ids) == sorted(ORDER)
    for upstream, downstream in pairwise(ORDER):
        assert dag.get_task(downstream).upstream_task_ids == {upstream}


def test_unscheduled_by_default(dag: Any) -> None:
    # GitHub Actions is the production scheduler; the cluster runs on demand.
    assert type(dag.timetable).__name__ == "NullTimetable"


def test_pods_use_the_task_image_and_shared_volume(dag: Any) -> None:
    for task_id in ORDER:
        if task_id == "warehouse_enabled":
            continue
        task = dag.get_task(task_id)
        assert task.image == "gridpulse-task:local"
        assert {m.mount_path for m in task.volume_mounts} == {"/work", "/var/secrets/gcp"}
        secret_refs = {
            e.value_from.secret_key_ref.name for e in task.env_vars if e.value_from is not None
        }
        assert secret_refs == {"gridpulse-env"}
