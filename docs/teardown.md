# Teardown

This page covers HW2 Milestone 3, item 2.4: removing everything the team created for the deployed service, and confirming nothing is still costing money.

**When:** after HW2 grades are returned. The proposed date is **Dec 18, 2026** ([HW2 design, "Cost, ownership and teardown"](design-hw2.md#cost-ownership-and-teardown)).
**Who:** the Google Cloud project owner, who also owns the Dropbox apps: OSPSD, which `test` and `demo` both use, and Course Autopilot, which people connect their own Dropbox to.
**Status:** written on Nov 9 and updated on Nov 11, 2026 for the CircleCI sign-in (item 2.6). Not run yet: the infrastructure is live and in use. A teammate who did not write it must run it from this page alone and record any question they had to ask (see the last section).

## 1. Destroy what OpenTofu created

Run from a terminal signed in as the project owner (see "One-time setup by hand" in [Infrastructure](infrastructure.md)). `infra/terraform.tfvars` needs the same four values as the apply did: `project_id`, `circleci_org_id`, `circleci_project_id` and `alert_email`. From a clean checkout of the commit that was applied:

```bash
cd infra
tofu init -backend-config="bucket=<project-id>-tofu-state"
tofu plan -destroy -out=destroy.tfplan     # read it: only our resources, all marked "destroy"
tofu apply destroy.tfplan
```

This removes:

- both Cloud Run services and every revision;
- the Artifact Registry repository and every image in it;
- the six Dropbox secrets and all their versions;
- the three service accounts and every IAM binding they had;
- the CircleCI workload identity pool and its provider, so CI can no longer sign in;
- the three log-based metrics, the golden-signals dashboard, the 5xx alert and its email channel, and the two synthetic-probe uptime checks.

Check that nothing is left:

```bash
tofu state list                                                   # prints nothing
gcloud run services list --region=us-central1                     # no cloud-storage-service-*
gcloud artifacts repositories list --location=us-central1         # no cloud-storage-service
gcloud secrets list --filter="labels.service=cloud-storage-service"   # 0 items
gcloud iam service-accounts list --filter="email~^storage-"       # 0 items
gcloud iam workload-identity-pools list --location=global         # circleci shows state DELETED
```

Google keeps a deleted workload identity pool for 30 days, and its ID can't be reused in that time. To provision again within 30 days, either undelete it (`gcloud iam workload-identity-pools undelete circleci --location=global`, then the same for its provider) and `tofu import` both, or change `workload_identity_pool_id` in `infra/ci.tf`.

## 2. Delete the state bucket

OpenTofu can't delete the bucket that holds its own state. Once step 1 shows nothing left:

```bash
gcloud storage rm --recursive gs://<project-id>-tofu-state
```

`--recursive` also removes the old state versions kept by versioning.

## 3. Remove what lives outside OpenTofu

| What | How | Why it isn't in OpenTofu |
|---|---|---|
| CircleCI context `gcp-deploy` (empty; only lets the release jobs get a sign-in token) | CircleCI → Organization Settings → Contexts → delete `gcp-deploy` | CircleCI settings aren't managed by our OpenTofu code |
| Files the services made in the shared Dropbox account | OSPSD has Full Dropbox access, so its files are in the account itself, not in an app folder, and deleting the app leaves them. Before deleting it, delete by hand `/Course Autopilot`, `/bug-reports`, and what checks left behind (`/conformance-…`, `/workflow-…`, `/slo-run-…`, and `/ospsd-it-…` and `/ospsd-tutorial`, which the integration tests and the tutorial delete unless a run stops partway). The services didn't authenticate callers, so also check the account's recent files for anything else they wrote. | Dropbox has no OpenTofu provider we use |
| The Dropbox apps (OSPSD, and Course Autopilot) | Dropbox App Console → each app → Settings → Delete app, which disables its credentials. | Dropbox has no OpenTofu provider we use |
| Local credentials | `uv run python -m dropbox_client_impl logout`, then delete `.env` and `infra/terraform.tfvars` | They live only on each person's machine |

Telemetry needs nothing here: logs, metrics, traces and the dashboard all live in the Google Cloud project, and step 4 deletes what step 1 left (stored log entries and traces).

## 4. Delete the project

```bash
gcloud projects delete <project-id>
```

This removes anything left in the project, including the enabled APIs and the budget alert. Google keeps the project for 30 days before deleting it for good, and nothing in it is billed during that time.

## What intentionally stays

- **The CircleCI project itself.** HW1 already used it, and it costs nothing.
- **The GitHub repository and its releases.** They are the record of the work.
- **The billing account.** It may belong to a person and serve other projects; unlink it from this project only (step 4 does that), never close it.

## Confirm nothing costs money

Two days after teardown, the owner checks Billing → Reports for the project: cost for the last 2 days should be $0.00. The budget alert from setup would also email the owner if any spend appeared.

## Record of runs

Each run of this page goes here: date, who ran it, and every question they had to ask. A question is a gap in this page; fix the page in the same pull request.

| Date | Run by | Questions asked | Result |
|---|---|---|---|
| — | — | — | Not run yet |
