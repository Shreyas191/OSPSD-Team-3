# HW3 Milestone 2 (#113, docs/rollout.md section 3): the smoke user's session, for the
# signed-in smoke check each deploy runs before moving traffic (scripts/smoke_signed_in.sh).
#
# OpenTofu creates the empty secret and lets only the deployer read it; the value never passes
# through OpenTofu. After signing in as the smoke user on <env>'s interface, copy the
# `ca_session` cookie's value from the browser and add it as a version:
#
#   read -rs SESSION && printf %s "$SESSION" \
#     | gcloud secrets versions add smoke-session-<env> --data-file=- ; unset SESSION
#
# A session ends after 24 hours idle or 7 days in all, so it is renewed the same way; until
# then the deploy prints a warning and skips the signed-in steps.
resource "google_secret_manager_secret" "smoke_session" {
  for_each = var.environments

  secret_id = "smoke-session-${each.key}"

  replication {
    auto {}
  }

  labels = {
    service     = "course-autopilot"
    environment = each.key
    component   = "smoke-check"
  }

  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_iam_member" "deployer_reads_smoke_session" {
  for_each = var.environments

  secret_id = google_secret_manager_secret.smoke_session[each.key].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.deployer.member
}
