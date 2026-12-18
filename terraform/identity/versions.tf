terraform {
  required_version = ">= 1.7"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }

  # Local state, as in ../warehouse: no billing means no state bucket.
}

provider "google" {
  project = var.project_id
}
