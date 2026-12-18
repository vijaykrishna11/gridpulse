variable "project_id" {
  description = "Google Cloud project that holds the BigQuery sandbox. CI passes it from the GCP_PROJECT_ID secret."
  type        = string
}

variable "location" {
  description = "BigQuery location. The loader and dbt both default to US."
  type        = string
  default     = "US"
}

variable "default_table_expiration_days" {
  description = "The sandbox expires tables and partitions after 60 days; the datasets carry that default."
  type        = number
  default     = 60
}
