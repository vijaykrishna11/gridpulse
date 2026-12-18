locals {
  # The sandbox sets both table and partition expiry on every dataset it holds.
  sandbox_expiration_ms = var.default_table_expiration_days * 24 * 60 * 60 * 1000

  # dbt's generate_schema_name macro builds the last three as
  # "<target schema>_<custom schema>".
  datasets = toset([
    "gridpulse_raw",     # raw EIA-930 and Open-Meteo rows, reloaded from the landing branch
    "gridpulse_staging", # dbt staging views: typed, deduplicated source rows
    "gridpulse_marts",   # dbt marts: hourly demand with weather, and the forecast benchmark
    "gridpulse_ref",     # dbt seeds: balancing-authority registry from regions.json
  ])
}

# The datasets were created by the loader and by dbt before Terraform existed.
import {
  for_each = local.datasets
  to       = google_bigquery_dataset.this[each.key]
  id       = "projects/${var.project_id}/datasets/${each.key}"
}

resource "google_bigquery_dataset" "this" {
  for_each = local.datasets

  dataset_id                      = each.key
  location                        = var.location
  default_table_expiration_ms     = local.sandbox_expiration_ms
  default_partition_expiration_ms = local.sandbox_expiration_ms

  # Tables are owned by the load jobs and dbt, never by Terraform.
  delete_contents_on_destroy = false

  lifecycle {
    prevent_destroy = true
    # The loader and dbt create datasets without a description; leave
    # descriptions to whoever edits them in the console.
    ignore_changes = [description, friendly_name]
  }
}
