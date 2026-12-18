variable "project_id" {
  description = "Google Cloud project that holds the BigQuery sandbox."
  type        = string
}

variable "github_repo" {
  description = "The only GitHub repository allowed to act as the CI service account."
  type        = string
  default     = "vijaykrishna11/gridpulse"
}
