# GridPulse Phase 0: account setup (do these yourself)

Rules for every step: no credit card, no trial, no billing account. If any screen
asks for a card or payment method, stop. Never paste a key,
token or secret value into chat, code, commits or logs.

## 1. BigQuery sandbox project (no billing)

1. Sign in to https://console.cloud.google.com/bigquery with the Google account you want to use.
2. Accept the Google Cloud terms when asked. Skip any "Start free trial" banner.
3. Create a new project (e.g. `gridpulse-<something>`). When it asks about billing, leave it with no billing account.
4. Confirm the BigQuery page shows the **SANDBOX** badge.
5. Note the **Project ID** (not the name). The project ID is not a secret; you can tell Claude.

## 2. EIA API key

1. Register at https://www.eia.gov/opendata/register.php with your email (free).
2. Copy the key from the email.
3. In GitHub: repo `gridpulse` > Settings > Secrets and variables > Actions > New repository secret.
   Name: `EIA_API_KEY`. Paste the key there only.

## 3. Workload Identity Federation (lets GitHub Actions reach BigQuery with no key file)

Easiest place to run these: Cloud Shell (the `>_` icon at the top of the Cloud console).
It's free and already has gcloud. Replace the two values on the first lines, then paste the rest.

```bash
PROJECT_ID="your-project-id"
GITHUB_REPO="vijaykrishna11/gridpulse"

gcloud config set project "$PROJECT_ID"
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')

# APIs (all free; if this asks for billing, stop)
gcloud services enable iam.googleapis.com iamcredentials.googleapis.com \
  sts.googleapis.com bigquery.googleapis.com

# Service account the workflows run as
gcloud iam service-accounts create gridpulse-ci --display-name="GridPulse CI"
SA="gridpulse-ci@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${SA}" --role="roles/bigquery.dataEditor"
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${SA}" --role="roles/bigquery.jobUser"

# Identity pool + GitHub OIDC provider, locked to this one repo
gcloud iam workload-identity-pools create github \
  --location=global --display-name="GitHub Actions"

gcloud iam workload-identity-pools providers create-oidc gridpulse \
  --location=global --workload-identity-pool=github \
  --issuer-uri="https://token.actions.githubusercontent.com" \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository" \
  --attribute-condition="assertion.repository=='${GITHUB_REPO}'"

# Let only this repo's workflows act as the service account
gcloud iam service-accounts add-iam-policy-binding "$SA" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github/attribute.repository/${GITHUB_REPO}"

# Print the three values for repo secrets
echo "GCP_PROJECT_ID=${PROJECT_ID}"
echo "GCP_WORKLOAD_IDENTITY_PROVIDER=projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github/providers/gridpulse"
echo "GCP_SERVICE_ACCOUNT=${SA}"
```

## 4. Repo secrets to add (Settings > Secrets and variables > Actions)

| Secret name | Value comes from |
|---|---|
| `EIA_API_KEY` | EIA registration email (step 2) |
| `GCP_PROJECT_ID` | last echo output |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | last echo output |
| `GCP_SERVICE_ACCOUNT` | last echo output |

`EIA_API_KEY` is read by `.github/workflows/ingest.yml` (Phase 1). The three `GCP_*`
secrets are read by the BigQuery load workflow (Phase 2) through
`google-github-actions/auth` with Workload Identity Federation, so no JSON key file
ever exists.

## 5. First run

Actions > ingest > Run workflow, with a 7-day range ending at least 2 days ago
(e.g. start `2026-12-07`, end `2026-12-13`). The run first executes
`verify-eia-route` and `validate-regions`; ingest only starts if both pass.
