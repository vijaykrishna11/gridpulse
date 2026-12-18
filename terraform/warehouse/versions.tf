terraform {
  # 1.7+ for `import` blocks with for_each.
  required_version = ">= 1.7"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }

  # Local state on purpose: a Cloud Storage bucket for remote state needs billing,
  # and the sandbox has none. Every plan starts by importing the live datasets.
}

provider "google" {
  project = var.project_id
  region  = var.location
}
