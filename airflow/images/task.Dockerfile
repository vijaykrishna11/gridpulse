# Task image for the Airflow DAG: the gridpulse CLI with its warehouse and forecast
# extras, the dbt project, and git (to sync the landing branch). Every DAG step is
# one pod of this image. Build from the repository root:
#   docker build -f airflow/images/task.Dockerfile -t gridpulse-task:local .
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/* && useradd --create-home --uid 1000 app
WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[warehouse,forecast]" && rm -rf /src
COPY --chown=app:app dbt /app/dbt
ENV GIT_TERMINAL_PROMPT=0 HOME=/home/app
USER app
WORKDIR /work
