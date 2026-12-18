output "datasets" {
  description = "Fully qualified dataset ids."
  value       = { for k, d in google_bigquery_dataset.this : k => "${d.project}.${d.dataset_id}" }
}
