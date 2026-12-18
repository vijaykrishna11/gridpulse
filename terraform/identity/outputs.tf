output "workload_identity_provider" {
  description = "Value of the GCP_WORKLOAD_IDENTITY_PROVIDER repo secret."
  value       = google_iam_workload_identity_pool_provider.gridpulse.name
}

output "service_account" {
  description = "Value of the GCP_SERVICE_ACCOUNT repo secret."
  value       = google_service_account.ci.email
}
