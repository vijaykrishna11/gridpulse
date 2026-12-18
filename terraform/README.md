# Terraform for GridPulse's Google Cloud resources

Two small Terraform roots describe everything GridPulse has in Google Cloud. Both
start by **importing** what already exists (it was made by hand in Phase 0), so a
plan against the live project should read "N to import, 0 to add, 0 to change,
0 to destroy". Nothing here has been applied.

| Root | What it holds | Who runs it |
| --- | --- | --- |
| `warehouse/` | The four BigQuery datasets (`gridpulse_raw`, `_staging`, `_marts`, `_ref`) | CI runs `fmt`, `validate` and `plan` on every change (`.github/workflows/terraform.yml`), logged in through the same keyless Workload Identity Federation as the pipeline |
| `identity/` | The free APIs, the `gridpulse-ci` service account, its two BigQuery roles, the GitHub identity pool and provider, and the binding that lets only this repo act as the service account | CI runs `fmt` and `validate` only. The CI account can't read IAM, so planning this root needs an owner of the project (Vijay, in Cloud Shell) |

Tables are not in Terraform: the raw load and dbt replace them on every run, so
dbt owns their schema and Terraform owns the containers they live in.

## Why there is no storage bucket and no remote state

The landing zone is the repo's `landing` branch, not a Cloud Storage bucket,
because the BigQuery sandbox has no billing account and a bucket would need one
(rule: $0, no card). For the same reason Terraform state is local. That is safe
here because each root imports what exists: a fresh checkout plans the same way
every time, and `prevent_destroy` stops a plan from ever deleting a dataset.

## Running it yourself (only after deciding to apply)

In Cloud Shell, as the project owner:

```bash
cd terraform/warehouse            # or terraform/identity
terraform init
terraform plan -var "project_id=YOUR_PROJECT_ID"
# apply only after reading the plan; it should show imports and nothing else
```
