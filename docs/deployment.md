# Deployment runbook (Cloud Run + Atlas M0 + GitHub Actions)

One-time cloud setup for the public search API (`feat-034`, [spec](specs/34-deploy-api.md), [spike 33](spikes/33-deployment-hosting.md)). Day-to-day deployments run automatically via [`.github/workflows/deploy.yml`](../.github/workflows/deploy.yml) on merge to `main`.

## 1. MongoDB Atlas M0 (least-privilege database user)
1. Keep the existing M0 cluster (`AWS eu-west-3`, Paris) and the `0.0.0.0/0` Network Access rule (zero-cost option; TLS + SCRAM-SHA-256).
2. In **Database Access**, create a dedicated user (e.g. `watch_tonight_api`) with a strong generated password and **built-in role `readWrite` scoped to database `watch_tonight` only** (never `atlasAdmin` or cross-database privileges).
3. Build its connection string (`mongodb+srv://watch_tonight_api:<password>@<cluster>/watch_tonight?retryWrites=true&w=majority`).

## 2. Google Cloud project & APIs
Set shell variables (never commit values):
```bash
PROJECT_ID="watch-tonight-api"   # replace with your globally unique GCP project ID
REGION="europe-west1"
AR_REPO="watch-tonight"
SERVICE="watch-tonight-api"
GH_REPO="serjaou/watch-tonight"
```

Create the project, attach billing (required by Cloud Run even inside the free tier), and enable the needed APIs:
```bash
gcloud projects create "$PROJECT_ID" --name="watch-tonight"
# Link your billing account in Cloud Console or via `gcloud billing projects link`.
gcloud config set project "$PROJECT_ID"
gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  iamcredentials.googleapis.com \
  iam.googleapis.com
```

## 3. Artifact Registry & cleanup policy (stays inside 0.5 GiB free tier)
```bash
gcloud artifacts repositories create "$AR_REPO" \
  --repository-format=docker \
  --location="$REGION" \
  --description="watch-tonight container images"

gcloud artifacts repositories set-cleanup-policies "$AR_REPO" \
  --location="$REGION" \
  --policy=- <<'EOF'
[
  {
    "name": "keep-latest-3",
    "action": {"type": "Keep"},
    "mostRecentVersions": {"keepCount": 3}
  },
  {
    "name": "delete-old",
    "action": {"type": "Delete"},
    "condition": {"tagState": "ANY", "olderThan": "1d"}
  }
]
EOF
```

## 4. Runtime service account & Secret Manager
Create a dedicated runtime service account and store the two secrets (2 of 6 free active versions):
```bash
RUNTIME_SA="watch-tonight-runtime@${PROJECT_ID}.iam.gserviceaccount.com"
gcloud iam service-accounts create watch-tonight-runtime \
  --display-name="watch-tonight Cloud Run runtime"

gcloud secrets create WATCH_TONIGHT_MONGODB_URI --replication-policy="automatic"
gcloud secrets create OPENAI_API_KEY --replication-policy="automatic"
# Add secret versions from stdin (never pass secrets in shell history or CLI args):
# printf '%s' "$URI" | gcloud secrets versions add WATCH_TONIGHT_MONGODB_URI --data-file=-
# printf '%s' "$KEY" | gcloud secrets versions add OPENAI_API_KEY --data-file=-

for SECRET in WATCH_TONIGHT_MONGODB_URI OPENAI_API_KEY; do
  gcloud secrets add-iam-policy-binding "$SECRET" \
    --member="serviceAccount:${RUNTIME_SA}" \
    --role="roles/secretmanager.secretAccessor"
done
```

## 5. GitHub Actions keyless auth (Workload Identity Federation)
```bash
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
DEPLOY_SA="github-deployer@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud iam service-accounts create github-deployer \
  --display-name="GitHub Actions Cloud Run deployer"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${DEPLOY_SA}" --role="roles/run.admin"
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${DEPLOY_SA}" --role="roles/artifactregistry.writer"
gcloud iam service-accounts add-iam-policy-binding "$RUNTIME_SA" \
  --member="serviceAccount:${DEPLOY_SA}" --role="roles/iam.serviceAccountUser"

gcloud iam workload-identity-pools create "github-pool" \
  --location="global" --display-name="GitHub Actions Pool"

gcloud iam workload-identity-pools providers create-oidc "github-provider" \
  --location="global" \
  --workload-identity-pool="github-pool" \
  --display-name="GitHub OIDC Provider" \
  --attribute-mapping="google.subject=assertion.sub,attribute.actor=assertion.actor,attribute.repository=assertion.repository,attribute.ref=assertion.ref" \
  --attribute-condition="assertion.repository=='${GH_REPO}' && assertion.ref=='refs/heads/main'" \
  --issuer-uri="https://token.actions.githubusercontent.com"

WIF_PROVIDER="projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github-pool/providers/github-provider"

gcloud iam service-accounts add-iam-policy-binding "$DEPLOY_SA" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github-pool/attribute.repository/${GH_REPO}"
```

Set the three GitHub repository variables (none are secrets):
```bash
gh variable set GCP_PROJECT_ID --body "$PROJECT_ID"
gh variable set GCP_WORKLOAD_IDENTITY_PROVIDER --body "$WIF_PROVIDER"
gh variable set GCP_SERVICE_ACCOUNT --body "$DEPLOY_SA"
```

`deploy.yml` already passes `--service-account=watch-tonight-runtime@${{ vars.GCP_PROJECT_ID }}.iam.gserviceaccount.com` so Cloud Run uses the dedicated runtime service account rather than the default Compute Engine service account.

## 6. Seed the cloud database & verify
From a machine with `spikes/16-recommendation/pool_b_profiles.jsonl` and `TMDB_API_KEY`:
```bash
WATCH_TONIGHT_MONGODB_URI="<dedicated-user-uri>" \
WATCH_TONIGHT_MONGODB_DATABASE="watch_tonight" \
uv run python scripts/seed_skeleton.py --allow-remote
```

Verify the deployed HTTPS API on demand:
```bash
WATCH_TONIGHT_API_URL="https://<service-url>" uv run poe test-deployed
WATCH_TONIGHT_API_URL="https://<service-url>" uv run poe measure-deployed
```

## 7. Daily availability refresh job (`feat-020`)
The job is a Cloud Run Job, `watch-tonight-refresh`, built from the API's image. `deploy.yml` creates it on its first run and updates it on every deploy (`gcloud run jobs deploy`; the deployer's `roles/run.admin` covers jobs). It refreshes every stored film's availability from TMDB and records the run in `ingestion_runs` ([spec](specs/20-availability-refresh.md)).

**Since `feat-035`** the job runs `python -m watch_tonight.jobs.daily --allow-remote`: admission first (crawl, admit new films, refresh their TMDB numbers, critic scores; [spec](specs/35-admission.md)), then the availability refresh, which runs even when admission failed. Its timeout is 60 minutes. It keeps its name, schedule, secrets and alert, so nothing below needs redoing; the alert's text still says "availability refresh" until the policy is edited. It prints two JSON summary lines, `kind: "admission"` and `kind: "availability_refresh"`; the monthly `critic_refresh` run appears only in `ingestion_runs`. The execution fails when either part failed, and Cloud Run retries it once (a full re-crawl and a full refresh).
- **The first run after the merge** admits the whole catalogue. Locally on 2026-12-29 ([the feat-035 handoff](handoffs/feat-035.md)) it admitted 14,969 films and took 32.6 minutes: admission 19.4 (crawl 4.8, bundles 13.9, the monthly critic pass 0.6), then the refresh of 15,269 films 13.1. M0's writes may be slower. The movies collection grew to 25.5 MiB of data (19.6 MiB on disk), about 5% of M0's 512 MB, before `feat-021` adds profiles and vectors. Start it by hand rather than waiting for 04:00, and check both summary lines:
  ```bash
  gcloud run jobs execute watch-tonight-refresh --region="$REGION" --wait
  ```
- Every later run admits only the films new to the crawl (about 25 a day in feat-017) and takes about 20 minutes (estimated: the crawl, then one refresh call per stored film).
- Admitted films have no profile: search ignores them until `feat-021` enriches and embeds them.

**Since `feat-021`** enrichment is the job's third step ([spec](specs/21-enrich-embed.md)): it profiles each film that needs it with `gpt-6-luna` (normal calls) and embeds the profile, most popular first, and stops at **$0.10 a run** (about 1,000 films at the measured $0.0000994 a film); the rest wait for the next day. It runs even when an earlier step failed, and the execution fails unless all three completed. The job prints a third JSON summary line, `kind: "enrichment"`, with the counts, tokens and estimated cost. `deploy.yml` gives the job two things it didn't have:
- the `OPENAI_API_KEY` secret. It already exists for the API and the job uses the same runtime service account, so there is nothing to create. Without the key, admission and the refresh still run, and the enrichment step fails naming the variable;
- 1 GiB of memory instead of 512 MiB, because enrichment loads the embedder.

A Cloud Run retry of a failed execution runs enrichment again, so a bad day can spend up to $0.20. A deployed change of the prompt version or the model re-profiles the corpus at $0.10 a day (about 16 days); to do it at once, run enrichment from a laptop with a higher limit, as for the first pass.

**The first full pass** ran once from a laptop against the cloud database, after the first live admission run above had completed, rather than through 16 days of the job's limit. **Done on 2026-12-30:** 15,274 films in 87.2 minutes, $1.52, 0 errors, peak memory 554 MiB ([feat-021 handoff](handoffs/feat-021.md#the-first-full-pass-on-m0-from-the-laptop-2026-12-30)). The same commands re-profile the corpus at once after a prompt or model change:
```powershell
# PowerShell; the URI goes straight into the variable and is never printed
$env:WATCH_TONIGHT_MONGODB_URI = (gcloud secrets versions access latest --secret=WATCH_TONIGHT_MONGODB_URI)
uv run poe enrich --allow-remote --max-cost 2.50
Remove-Item Env:WATCH_TONIGHT_MONGODB_URI
```
It logs one progress line per chunk of 100 films and prints the run's summary at the end. If it stops early (the limit, a rejected key, OpenAI down), running it again continues where it stopped: films already done are skipped. The first pass took 87 minutes in all: 2.92 films a second, embedding 680 s of it. Don't let a pass overlap the daily job (from 04:00 Madrid; 34.8 minutes on Cloud Run on 2026-12-30, with the first full admission; 18–21 minutes in local runs): both would start with the same most popular films and pay for them twice, up to the job's $0.10.

**Before merging the `feat-020` PR**, add the TMDB key as a secret (3 of 6 free active versions). The job's deploy step fails if the secret is missing:
```bash
gcloud secrets create TMDB_API_KEY --replication-policy="automatic"
# printf '%s' "$TMDB_API_KEY" | gcloud secrets versions add TMDB_API_KEY --data-file=-
gcloud secrets add-iam-policy-binding TMDB_API_KEY \
  --member="serviceAccount:${RUNTIME_SA}" \
  --role="roles/secretmanager.secretAccessor"
```
If the PR is merged first (as happened on 2026-12-28), the deploy run's job step fails with *"Permission denied on secret … TMDB_API_KEY"*, while the API steps before it still pass. Create the secret as above, then re-run only the failed run: `gh run rerun <run-id> --failed`.

**After the first deploy** has created the job, run it once by hand and check its summary line:
```bash
gcloud run jobs execute watch-tonight-refresh --region="$REGION" --wait
gcloud logging read 'resource.type="cloud_run_job" AND resource.labels.job_name="watch-tonight-refresh"' \
  --limit=20 --format=json   # the summary is a JSON line, stored as jsonPayload
```

**Schedule it daily at 04:00 Madrid time** with Cloud Scheduler (1 of 3 free jobs). A dedicated service account may only start this job:
```bash
gcloud services enable cloudscheduler.googleapis.com
SCHEDULER_SA="watch-tonight-scheduler@${PROJECT_ID}.iam.gserviceaccount.com"
gcloud iam service-accounts create watch-tonight-scheduler \
  --display-name="watch-tonight Cloud Scheduler (starts the refresh job)"
gcloud run jobs add-iam-policy-binding watch-tonight-refresh --region="$REGION" \
  --member="serviceAccount:${SCHEDULER_SA}" --role="roles/run.invoker"
gcloud scheduler jobs create http watch-tonight-refresh-daily \
  --location="$REGION" \
  --schedule="0 4 * * *" --time-zone="Europe/Madrid" \
  --uri="https://run.googleapis.com/v2/projects/${PROJECT_ID}/locations/${REGION}/jobs/watch-tonight-refresh:run" \
  --http-method=POST \
  --oauth-service-account-email="$SCHEDULER_SA"
# Check it once without waiting for 04:00:
gcloud scheduler jobs run watch-tonight-refresh-daily --location="$REGION"
```

**Email on a failed run** (done on 2026-12-28; the owner approved its future cost the same day). Alerting is free today but will become a small recurring cost. The [Cloud Monitoring pricing page](https://cloud.google.com/stackdriver/pricing) (read 2026-12-28) says: *"Starting no sooner than September 1, 2027, Cloud Monitoring will begin charging for alerting."* Its price table lists *"$0.35 per month for each metric reference in an alerting policy"* and *"$0.50 per 1,000,000 points returned by the query of a metric alerting policy condition"*. This policy has one metric reference.

1. **An email notification channel.** `gcloud beta monitoring channels create` needs the `beta` component. Without it, use the console (*Monitoring → Alerting → Edit notification channels → Email*) or the REST API:
   ```bash
   curl -s -X POST -H "Authorization: Bearer $(gcloud auth print-access-token)" -H "Content-Type: application/json" \
     "https://monitoring.googleapis.com/v3/projects/${PROJECT_ID}/notificationChannels" \
     -d '{"type": "email", "displayName": "watch-tonight owner email", "labels": {"email_address": "<your email>"}}'
   # The answer's "name" is the channel: projects/<project>/notificationChannels/<id>
   ```
2. **The policy:** save this as `policy.json`, with the channel's name, then run `gcloud monitoring policies create --policy-from-file=policy.json` (in the standard component):
   ```json
   {
     "displayName": "watch-tonight-refresh failed",
     "documentation": {"content": "The daily availability refresh (Cloud Run Job `watch-tonight-refresh`) failed. Search availability may be stale until the next successful run (product rules P1 and P6). Check the execution logs and `ingestion_runs`; runbook: docs/deployment.md section 7.", "mimeType": "text/markdown"},
     "combiner": "OR",
     "conditions": [{
       "displayName": "A watch-tonight-refresh execution failed",
       "conditionThreshold": {
         "filter": "resource.type = \"cloud_run_job\" AND resource.labels.job_name = \"watch-tonight-refresh\" AND metric.type = \"run.googleapis.com/job/completed_execution_count\" AND metric.labels.result = \"failed\"",
         "aggregations": [{"alignmentPeriod": "300s", "perSeriesAligner": "ALIGN_SUM", "crossSeriesReducer": "REDUCE_SUM"}],
         "comparison": "COMPARISON_GT", "thresholdValue": 0, "duration": "0s", "trigger": {"count": 1}
       }
     }],
     "alertStrategy": {"autoClose": "86400s"},
     "notificationChannels": ["projects/<project>/notificationChannels/<id>"],
     "enabled": true
   }
   ```

To test the alert, start one execution that refuses to run (without `--allow-remote` it exits with code 2; it writes nothing), and check the email arrives. On 2026-12-28 the alert opened about 5 minutes after the failed execution (`gcloud monitoring alerts list`):
```bash
gcloud run jobs execute watch-tonight-refresh --region="$REGION" \
  --args=-m,watch_tonight.jobs.refresh_availability
```

Locally, `uv run poe refresh` refreshes the database in `WATCH_TONIGHT_MONGODB_URI` (the local container by default) and refuses any other unless given `--allow-remote`. The same goes for `uv run poe admit`, `uv run poe enrich` and `uv run poe daily`.
