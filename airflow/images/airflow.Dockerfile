# Airflow with the GridPulse DAG baked in (no git-sync, no DAG volume).
# The official image already ships the cncf.kubernetes and standard providers.
# Build from the repository root:
#   docker build -f airflow/images/airflow.Dockerfile -t gridpulse-airflow:local .
ARG AIRFLOW_IMAGE=apache/airflow:3.2.2-python3.12
FROM ${AIRFLOW_IMAGE}
COPY --chown=airflow:root airflow/dags/ /opt/airflow/dags/
