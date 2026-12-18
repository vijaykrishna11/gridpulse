# Everything docs/PHASE0_SETUP.md made with gcloud, as code. Each resource is
# imported first, so planning this against the live project changes nothing.

data "google_project" "this" {
  project_id = var.project_id
}

locals {
  apis       = toset(["iam.googleapis.com", "iamcredentials.googleapis.com", "sts.googleapis.com", "bigquery.googleapis.com"])
  ci_roles   = toset(["roles/bigquery.dataEditor", "roles/bigquery.jobUser"])
  sa_email   = "gridpulse-ci@${var.project_id}.iam.gserviceaccount.com"
  pool_name  = "projects/${data.google_project.this.number}/locations/global/workloadIdentityPools/github"
  repo_agent = "principalSet://iam.googleapis.com/${local.pool_name}/attribute.repository/${var.github_repo}"
}

# --- free APIs ---------------------------------------------------------------

import {
  for_each = local.apis
  to       = google_project_service.api[each.key]
  id       = "${var.project_id}/${each.key}"
}

resource "google_project_service" "api" {
  for_each = local.apis
  service  = each.key

  disable_on_destroy         = false
  disable_dependent_services = false
}

# --- the service account the workflows run as --------------------------------

import {
  to = google_service_account.ci
  id = "projects/${var.project_id}/serviceAccounts/${local.sa_email}"
}

resource "google_service_account" "ci" {
  account_id   = "gridpulse-ci"
  display_name = "GridPulse CI"
}

# Two roles and no more: write BigQuery tables and run BigQuery jobs.
import {
  for_each = local.ci_roles
  to       = google_project_iam_member.ci[each.key]
  id       = "${var.project_id} ${each.key} serviceAccount:${local.sa_email}"
}

resource "google_project_iam_member" "ci" {
  for_each = local.ci_roles
  project  = var.project_id
  role     = each.key
  member   = "serviceAccount:${google_service_account.ci.email}"
}

# --- keyless login from GitHub Actions ----------------------------------------

import {
  to = google_iam_workload_identity_pool.github
  id = "projects/${var.project_id}/locations/global/workloadIdentityPools/github"
}

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"
}

import {
  to = google_iam_workload_identity_pool_provider.gridpulse
  id = "projects/${var.project_id}/locations/global/workloadIdentityPools/github/providers/gridpulse"
}

resource "google_iam_workload_identity_pool_provider" "gridpulse" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "gridpulse"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
  }
  # Tokens from any other repository are refused before they reach IAM.
  attribute_condition = "assertion.repository=='${var.github_repo}'"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

# Only this repository's workflows may act as the service account.
import {
  to = google_service_account_iam_member.github_acts_as_ci
  id = "projects/${var.project_id}/serviceAccounts/${local.sa_email} roles/iam.workloadIdentityUser ${local.repo_agent}"
}

resource "google_service_account_iam_member" "github_acts_as_ci" {
  service_account_id = google_service_account.ci.name
  role               = "roles/iam.workloadIdentityUser"
  member             = local.repo_agent
}
