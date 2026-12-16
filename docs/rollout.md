# Rollout, Game Day and Backup Restore

HW3 Milestone 2, Level 5 (#113; task doc 7.5 and 7.7). This page plans how Course Autopilot reaches its users and how we take it back when something goes wrong, then records the drills that check those plans. The launch it serves and its objectives are in the [readiness record](readiness.md); the failures it prepares for are in the [failure analysis](failure-analysis.md).

**Status (Nov 27):** plan written and reviewed by Shreyas ([#120](https://github.com/Shreyas191/OSPSD-Team-3/pull/120)). The stage dates, the sister team, the daily backup and the execution switch are agreed. The drills in sections 4 to 6 have not run yet; each says what it needs first. The coverage days (section 9) are for the team to confirm. **Nov 30:** the signed-in smoke check (section 3) is in the deploy scripts; it starts running once the smoke user is set up and its session stored.

## 1. What a release is

A release is one commit on `hw2`, built once into one image and deployed by digest to all three services of an environment: the API, the agent and the interface ([Release Pipeline](release-pipeline.md)). Everything that changes behaviour is versioned with it, or recorded next to it:

| Part | Where it lives | Versioned by |
|---|---|---|
| Code, the agent's prompt and its tool contracts | the image (`course_agent_service/loop.py`, `tools.py`) | the commit |
| Database schema | migrations in `course_autopilot_store`, applied by the API service when it starts | the commit; the database records the applied revision |
| Model | fixed model version in the agent's configuration, recorded in every run record | the commit, and each run's record |
| Configuration (limits, `MODEL_PROVIDER`, service settings) | `infra/` (OpenTofu) | the commit that changed it; applied by hand |
| Secrets (database URL, model key, provider tokens) | Secret Manager | secret versions; values never in git |

**Rules this implies:**

- **Every migration must work with the previous release.** The candidate revision migrates the database while the previous one is still serving, and a rollback restores code, not the schema. So a release may add tables and nullable columns, but removing or renaming one takes two releases: stop using it, then drop it.
- **The API must keep serving the previous agent and interface.** Each deploy job releases the API service first, then the agent, then the interface. If a later check fails, the services before it are one release ahead until the next deploy. Likewise the agent must keep serving the previous interface.
- **Configuration and secrets are not rolled back with the code.** A rollback after a configuration change needs that change reverted too.

## 2. Rollout stages

Launch week starts on Dec 2 for every team at once, so the stages before it must finish by Dec 1.

| Stage | Who | Where, when | Go on when | Stop and roll back when |
|---|---|---|---|---|
| 0. Every merge | Pipeline | `test`, on each merge to `hw2` | Smoke check passes on both services | The smoke check fails: the pipeline keeps the old revision |
| 1. Our team | The five of us, each with our own Google, Dropbox and Trello accounts | `demo`, Nov 30 | All five complete S1 with no help; every date correct; no stuck proposal; no alert | Any safety violation (a change without approval, another user's data), or a wrong date we can't explain |
| 2. One sister team | Two people from Team 5, who already use our storage package | `demo`, Dec 1 | S1 complete for both, without coaching (task 5.10); feedback filed as issues | As stage 1 |
| 3. Everyone | Assigned teams and staff | `demo`, Dec 2–6 | Not a gate: we watch the measures below | As stage 1, or a measure stays past its threshold for 30 minutes |

Stage 1 needs the proposals and execution (#116), the agent loop, sign-in, provider connections, the OAuth clients and the S1 pages (#95) all on `demo` by Nov 30. **If that slips, both stages run on Dec 1:** our team in the morning, Team 5 in the afternoon.

**What we watch** (objectives from the readiness record; agent dashboard and alert from #112):

| Measure | Healthy | Act when |
|---|---|---|
| Task success: turns ending `replied` or `proposal_ready` | most turns | the agent alert opens (more than 3 failed turns in 5 minutes) |
| Full-turn latency p95 | ≤ 45 s | above 45 s for 30 minutes |
| API errors (5xx) | < 1% | the 5xx alert opens |
| Execution | no change left `uncertain`, no proposal silent in `executing` | any; reconcile it with the student (section 8) |
| Safety | 0 changes without approval, 0 cross-user reads | any, at once |
| Gemini daily use | below the free-tier allowance | above 80% of it before the evening: lower the per-user daily cap (#102) for the rest of the day |

**Stop actions, fastest first:**

1. **Turn the assistant off** when it misbehaves (wrong proposals, a prompt injection that gets through): set `MODEL_PROVIDER=disabled` on the agent service. Turns answer `503 assistant_disabled`; students can still see their plans, approve and execute, because those go to the API. It takes about a minute:

    ```bash
    SERVICE=course-agent-demo REGION=us-central1
    serving=$(gcloud run services describe "$SERVICE" --region="$REGION" --format=json \
      | python3 -c 'import json,sys; print(next(t["revisionName"] for t in json.load(sys.stdin)["status"]["traffic"] if t.get("percent") == 100))')
    image=$(gcloud run revisions describe "$serving" --region="$REGION" --format='value(spec.containers[0].image)')
    gcloud run services update "$SERVICE" --region="$REGION" \
      --image="$image" --update-env-vars=MODEL_PROVIDER=disabled --tag=switch
    gcloud run services update-traffic "$SERVICE" --region="$REGION" --to-tags=switch=100
    ```

    The last command is the one that switches. Each release gives its own tagged revision all the traffic, and Cloud Run then keeps traffic on that revision: a revision made later, by `gcloud run services update` or by `tofu apply`, [gets none](infrastructure.md) until traffic is moved to it ([Cloud Run: traffic migration](https://cloud.google.com/run/docs/rollouts-rollbacks-traffic-migration)).

    The `switch` revision is built from the image that is serving now (`$image`, by digest), not from the service's template: `deploy_agent.sh` puts each release's image in the template before its smoke check, and a release that failed the check stays there without traffic, which is most likely right when this is needed. The same reasoning and commands are in [Pausing executions](deployment.md#pausing-executions). Check that `switch` now has 100% with the command in [Which version is running?](release-pipeline.md#which-version-is-running) (`course-agent-demo` in place of the API service).

    The setting stays in the service's template, so the next release keeps the assistant off too. `tofu apply` sets the template back to `agent_model_provider`, so while the assistant should stay off, set `agent_model_provider = { demo = "disabled" }` as well (and don't move traffic to the revision `tofu apply` creates). **To turn it back on,** move traffic back to the release that was serving (`--to-tags=rel-<sha>=100`; its revision still has the model on), then put the model back in the template so later releases have it: `gcloud run services update "$SERVICE" --region="$REGION" --update-env-vars=MODEL_PROVIDER=gemini` (the revision it makes gets no traffic; leave it so), or remove `demo` from `agent_model_provider` and apply.
2. **Stop executions** when the fault is in execution (wrong writes, or writes failing): set `EXECUTION=disabled` on the API service and move traffic to the new revision, as [Pausing executions](deployment.md#pausing-executions) shows (setting the variable alone creates a revision that serves nothing). Execute then answers `503`, while proposals and approvals are still recorded, so students can review and approve and run them later. This avoids rolling back a release that is otherwise fine.
3. **Roll back a release** (section 4) when errors start with a new revision.
4. **Restore data** (section 6) when a release or a bug damaged the database. Neon can restore the last 6 hours; the daily backup covers older damage.

## 3. Production smoke check

What the pipeline checks before a revision gets traffic. The signed-in rows run as the smoke user, once its session is stored (below):

| Check | API service | Agent service | Interface |
|---|---|---|---|
| Liveness (`/health`) | yes | yes (the only check today) | yes |
| Our page, naming the release being deployed (`GET /`) | n/a | n/a | yes |
| Database reached and migrated (`/health/database`) | yes | n/a | n/a |
| Provider access | Dropbox only, with our own account (`/health/provider`) | n/a | n/a |
| A storage round trip (`scripts/consumer_workflow.py`) | yes | n/a | n/a |
| Sign-in: the stored session is accepted, none is refused | yes | yes | yes |
| Provider access: Dropbox, Google Calendar and Trello connected | yes | yes | yes |
| The signed-in course list shows the smoke course | n/a | n/a | yes |
| One turn, "List my courses.", names the smoke course | n/a | yes | n/a |
| S1's write path: an event proposed, approved, run, read back and removed | yes | yes | yes |

**How the signed-in check works** ([`scripts/smoke_check.py`](https://github.com/Shreyas191/OSPSD-Team-3/blob/hw2/scripts/smoke_check.py), run by [`scripts/smoke_signed_in.sh`](https://github.com/Shreyas191/OSPSD-Team-3/blob/hw2/scripts/smoke_signed_in.sh) from each deploy script), the same on `test` and `demo`. There is no shortcut sign-in, since dev sign-in is never on `demo`:

- **A smoke user** with its own Google, Dropbox and Trello test accounts signs in once through the interface, the real way.
- **Apply `infra/smoke.tf` first.** Each deploy script runs this check, so the secret and the deployer's access to it must exist before the check is merged. Without access, Secret Manager answers the deployer `PERMISSION_DENIED` even for a secret that doesn't exist, and the check fails the deploy. With access and no version yet, it answers `NOT_FOUND`, and the check skips.
- **Its session token** goes into Secret Manager as `smoke-session-<env>`, readable only by the deployer (`infra/smoke.tf`, which shows the command). The token is the `ca_session` cookie's value after signing in. Copy it from the browser's developer tools, **Network** tab: reload the page, open its request, and take the value after `ca_session=` in the `Cookie` request header. The **Application** tab's cookie list can be stale, and `ca_csrf` looks the same (43 characters) but signs nobody in. The smoke user's Dropbox needs `Apps/Course Autopilot/Course Autopilot/Smoke Test/` with any readable file in it: the first `Course Autopilot` is the folder of the App folder app people connect to (#155), the second is where the API looks for courses.
- **A session ends after 24 hours idle or 7 days in all,** and the Calendar connection lapses after 7 days too (the Google OAuth app is in Testing mode). Any deploy uses the session; on a day without one, the [runbook](runbook.md#keeping-the-signed-in-smoke-check-working) has the one call that keeps it alive, and what to do after 7 days.

**Status (Dec 3):** set up on `demo` only. `test` has no session, so its deploys warn and go on. The smoke user is Shreyas's own Google, Dropbox and Trello accounts, signed in on Dec 3 at 15:51 UTC: the session ends by **Dec 10, 15:51 UTC**, and the Calendar connection (15:48 UTC) lapses about then. Each deploy adds and removes "Smoke check" events in that calendar.

**First run** (Dec 3, CircleCI job 2945, release `c7f89c7`, a rerun of its workflow): on all three `demo` services, before traffic moved, every signed-in step passed.

| Deploy step | Provider access | Interface | Agent turn | Calendar round trip |
|---|---|---|---|---|
| API service | pass | | | pass: made, read back and removed |
| Agent service | pass | | pass: replied, naming "Smoke Test" | pass |
| Interface | pass | pass: the course list shows "Smoke Test" | | pass |

Sign-in has no line of its own: every later step uses the stored session. On `test` (job 2942) each step warned "no smoke session" and the deploy went on, as designed.

After each deploy, before traffic moves, the smoke check:

1. checks that the stored session is accepted (`GET /auth/me`), and that a request without one is refused (`401`). It never signs out, which would end the stored session;
2. checks each provider connection reads as `connected`;
3. on the interface's deploy only, loads the signed-in course list and expects the smoke course, which the API reads from the smoke user's Dropbox;
4. on the agent's deploy only, sends one turn, "List my courses.", and expects `replied` naming the smoke course. If the turn ends because the model couldn't be reached or replied with nothing, it is sent once more. That is one or two model calls per agent deploy (up to four with the retry), which matters at 500 a day;
5. proposes, approves and runs one calendar event in the smoke course, finds it in the course plan (read back from Google Calendar), then removes it the same way. Smoke events an earlier run left behind are removed too. If removing fails, or the create ended `uncertain` (the event may exist without the plan knowing it), the check fails and says to delete them by hand.

**Some states are warnings, not failures,** because they say nothing about the release, and blocking it would block the fix for an incident. The API deploys first, so a failure in a later step would also leave a half-finished release (a new API, an old agent and interface). The check skips the steps that need the state and prints why:

| State | How it shows | Skipped |
|---|---|---|
| The smoke session expired or ended | `GET /auth/me` answers `401` | every signed-in step |
| Google Calendar needs reconnecting | `/connections` reads `needs_attention`; or it still reads `connected` and making the event fails with "Reconnect Google Calendar" (the weekly Testing-mode lapse shows only when the token is used) | the calendar round trip |
| Executions paused (`EXECUTION=disabled`, [Pausing executions](deployment.md#pausing-executions)) | running the proposal answers `503 execution_disabled`; the approved smoke proposal stays unrun | the calendar round trip |
| The assistant turned off (`MODEL_PROVIDER=disabled`) | `503 assistant_disabled` | the turn |
| The assistant full (every running and queued place taken) | `429 assistant_busy` | the turn |
| Gemini down, or an empty reply | the turn ends `model_unavailable` or `empty_reply`, and again when sent once more | the turn |
| The smoke user's daily model limit | the turn is refused (`429 daily_limit_reached`), or ends `daily_limit` partway | the turn |
| No smoke session stored yet | `smoke-session-<env>` has no version (gcloud says `NOT_FOUND`) | every signed-in step |

Any other error reading the secret, such as a lost permission, **fails** the check, so it can't stop running without anyone noticing. Every other result fails the check too.

Steps 4 and 5 cover S1's path end to end without a full setup's model cost; the full setup is still checked by hand in stage 1.

## 4. Release rollback

Each service rolls back on its own: every release is a tagged revision (`rel-<sha>`) on all three.

```bash
# Which releases are there, and which serves?
gcloud run services describe course-agent-demo --region=us-central1 \
  --format="table(status.traffic[].tag,status.traffic[].percent)"
# Send traffic back to the previous good release (interface, agent, API, or several).
gcloud run services update-traffic course-web-demo --region=us-central1 --to-tags=rel-<good sha>=100
gcloud run services update-traffic course-agent-demo --region=us-central1 --to-tags=rel-<good sha>=100
gcloud run services update-traffic cloud-storage-service-demo --region=us-central1 --to-tags=rel-<good sha>=100
```

Then run the smoke check against the service URL. Roll back the service whose errors started with the new revision. When rolling back more than one, go in reverse deploy order: interface, then agent, then API. That way, at every step, each service only calls services of its own release or newer, and section 1 requires those to keep serving it. If the new release included a migration, check that the old code works with the new schema (section 1) before rolling the API back.

**What rollback can't undo:** the schema, configuration and secrets; and changes a faulty release already made in the database or in students' Dropbox, Trello or Calendar. Database changes can be restored within 6 hours (section 6); provider changes have to be found through the proposals' outcomes and removed with the student.

**Moving traffic doesn't change the service's template.** If the fault is a setting rather than the image, the template still holds it after the rollback, and the next deploy builds on the template and brings the fault back. Put the setting right on the template with no traffic, and check that the template's `release` label names the release now serving:

```bash
gcloud run services update course-agent-demo --region=us-central1 --no-traffic \
  --update-env-vars=<NAME>=<good value> --update-labels=release=<good sha>
gcloud run services describe course-agent-demo --region=us-central1 --format=json \
  | jq '.spec.template.metadata.labels.release, .spec.template.spec.containers[0].env'
```

**Drill:** run on Dec 4 on `test`; results in [section 10](#agent-release-rollback-dec-4).

**Whole-release drill (Dec 3, on `test`):** the release `c7f89c7` was rolled back to the previous one, `9a417d2`, and forward again, with the commands above.
- **Order:** interface, then agent, then API; forward in the opposite order.
- **Rollback:** 71 s for all three.
  - The interface and the API switched in about 4 s each.
  - The agent took 62 s, because its old revision had scaled to zero and Cloud Run started an instance before moving traffic.
- **Forward:** 13 s for all three.
- **Checks:**
  - Every service answered `/health` with `200` on the old release.
  - The request log shows the old revisions serving (`course-web-test-00055-yud`, `course-agent-test-00083-suy`, `cloud-storage-service-test-00174-tor`), then the current ones again.
  - No migration lies between the two releases.

## 5. Game day

A planned failure on `test`, recovered by a teammate who didn't write the runbook, using only the runbook and the dashboards.

- **When:** Nov 30, after the agent loop (#92) is deployed and the agent alert (#119) is applied.
- **Who:** John injects the failure and observes; the responder is a teammate who didn't write the runbook (Zesan, Jing or Victor). The responder isn't told the cause.
- **The failure:** the model key is rejected on the agent service. It is a realistic failure (a revoked key, or the project's billing changing), it is recoverable without touching data, and it fires the agent alert, so the same exercise is the alert's test from firing to clearing. It is injected with the [agent alert drill](runbook.md#agent-alert-drill) steps, on a revision that serves the test service.
- **What we record:** time to detect (alert email), time to diagnose (cause named), time to recover (turns succeed again), every place the runbook was unclear or wrong, and the fix for each.

**Run on Dec 4** on `test`, not as planned in two ways: John was the responder (assigned by Shreyas), and he wrote this plan and knew the cause. So it tests the runbook's steps and the alert, not a blind diagnosis. Results in [section 10](#game-day-dec-4).

## 6. Backup restore

**What Neon keeps on our plan** (Neon docs, read Nov 27, 2026): the free plan can restore a branch to any point in its **last 6 hours**, up to 1 GB of changes; a project may have **10 branches**; computes suspend after **5 minutes** idle and can't be kept on.

**What that means:** damage noticed within 6 hours can be undone from Neon; damage noticed the next morning can't. During launch week that is a real gap.

**Decided: a daily `pg_dump` of the `demo` database, automated.** It is to be in place by Dec 2 (#113).
- **How:** a scheduled Cloud Run job, about 40 lines of `infra/`, writes it to a private Cloud Storage bucket that deletes dumps after 14 days. It is small, from kilobytes to a few megabytes, and makes recovery possible beyond 6 hours.
- **The bucket stays private.** The dump holds students' conversation text.
- **No key rotation during launch week.** Provider tokens in the dump stay encrypted, but a restore can only read them with the same `token-encryption-key-demo`.

Restoring a dump goes into a new Neon branch first, as in the drill below.

**The drill**, restoring into a throwaway branch so production is never touched:

1. Note the time `T` (UTC) and count the rows of a few tables on the production branch (`users`, `proposals`, `change_outcomes`).
2. Create a branch `restore-drill` in the same project.
3. Restore `restore-drill` from the production branch's history at `T`: in the console, open `restore-drill` → Backup & Restore → Restore from history, with the production branch as the source; or `neon branches restore restore-drill <production branch>@<T>`.
4. Connect to `restore-drill` and compare the row counts with step 1. Note how long the restore took.
5. Delete `restore-drill` and the `restore-drill_old_…` branch the restore leaves behind (the plan allows 10 branches).

It needs access to the team's Neon project (Shreyas owns it).

**Run on Dec 5** against a fresh disposable PostgreSQL 18 instance (matching Neon's PostgreSQL 18) rather than Neon itself, because the Neon account holder was unavailable and the rest of the team failed to ask him for access ahead of time (an oversight on all teammates' parts). Results in [section 10](#backup-restore-dec-5).

Two drills on `demo`'s own data had already run on Dec 3, by the account holder:

**Neon point-in-time restore (Dec 3, 8:47 PM EST; T = Dec 4, 01:47:00 UTC): passed.**
- **The branch:** a new branch `restore-drill`, created from the production branch (the `demo` database's compute) as it was at `T`, with the console's point-in-time option. That gives the same result as steps 2–3 in one step, without the `_old` branch. Creating it took **about a minute**.
- **The comparison:** read-only queries against both branches, with neither connection string shown:
  - Schema `0005` on both.
  - For every table (users, sessions, conversations, messages, proposals, approvals, change outcomes, external records, provider connections), the rows up to `T` are the same rows, with nothing missing or extra.
  - The branch holds nothing from after `T`.
  - Proposals are identical field by field.
  - The comparison took 2.7 s.
- **Clean-up:** the branch was deleted right after.

**The daily dump, restored (Dec 3):** the drill for damage noticed after 6 hours.
- **The dump:** `demo/2026-12-03T090215Z.dump` (04:02 ET, 35 KB), made by `pg_dump` 18.7 from PostgreSQL 18.7.
- **The restore:** into a disposable PostgreSQL 17.10 database on a laptop, reachable only from that machine. `pg_restore` 17 reads the dump (archive format 1.16). The restore took under a second (`--exit-on-error`, no errors) and brought back 13 tables.
- **User data, against `demo` at the dump time** (read-only queries):
  - Every row that existed then and still exists is in the restore: users, conversations, messages, proposals, approvals, change outcomes, external records.
  - Proposals and messages are field-for-field identical.
  - The only rows in the restore but not in `demo` are ones deleted since:
    - 3 sessions that ended;
    - the 3 provider connections replaced when the account reconnected through the new Dropbox app (#155);
    - one sign-in attempt and one connection attempt, both already used.
- **Service health:** the API service (release `c7f89c7`) started on the restored database with nothing to migrate (schema `0005`, the current one), and `/health/database` answered `200`.
- **Not checked:**
  - Provider tokens were not decrypted: that needs `token-encryption-key-demo`, which stayed in Secret Manager.
  - Pointing a deployed service at a restored database (`database-url-<env>`) was not rehearsed.
- **Clean-up:** the dump and the database were deleted afterwards.

## 7. Data loss and recovery time

How much work a failure can lose, and how long until students can use the product again. The times are targets: the measured ones come from HW2's rollback drill; the others are checked by the drills above.

| Failure | Data lost | Back in service within | Basis |
|---|---|---|---|
| Bad release, caught by the smoke check | none | 0: it never gets traffic | the pipeline's gate (HW2 [rollback drill](rollback-drill.md), evidence 1) |
| Bad release that reached users | none in our database; changes it made are kept, and those in students' accounts need finding | **5 minutes** from deciding to roll back: the traffic switch took 4 s, then the smoke check | measured in HW2 for the traffic switch. Dec 3 on `test`: 71 s for all three services, 62 s of it the agent's cold start (section 4) |
| Assistant misbehaving | none | **5 minutes**: one setting, one new revision | assumed; the game day measures a similar change |
| Database damaged (a bad migration, a bug that overwrites rows), **noticed within 6 hours** | none: restore to just before the damage | **1 hour**: find the time, restore, check | the Neon point-in-time branch took about a minute and the check 2.7 s on Dec 3 (section 6). Finding the time and switching the service are not rehearsed, so the hour stays an estimate |
| The same, **noticed later** | everything since the last daily backup, up to **24 hours** | **2 hours** to restore from the dump | restoring `demo`'s Dec 3 dump took under a second, plus about 15 minutes of checks (section 6). Moving the service to the restored database is not rehearsed, so the 2 hours stays an estimate |
| Neon or Gemini down | none; turns and executions in progress stop with a fixed message (failure analysis) | when the provider is back | not in our control |

**What a database loss costs students:** their courses, conversations, proposals and outcomes live in our database. The events, cards and documents we made live in their own accounts, so those survive. But a lost `external_records` row means we no longer know a record was ours, and later changes to it are refused as "not created by Course Autopilot". The student can still edit or delete it themselves.

## 8. Reconciling partial external actions

An execution can end with some changes made and others not. With execution as in [#116](https://github.com/Shreyas191/OSPSD-Team-3/pull/116) (P3), each change is saved as `started` just before its write and gets its outcome after it. So the proposal itself says what happened, and nobody edits its status by hand:

| Outcome | Meaning | What we do |
|---|---|---|
| `completed` | made and read back | nothing; it is never made again |
| `failed` | not made (refused before writing) | the student runs the proposal again; only `failed` and not-yet-run changes run |
| `uncertain` | the write may have happened, but its reply was lost or the read-back differed | never retried automatically. The student checks their calendar or board and settles it on the proposal's page (`POST /proposals/{id}/changes/{index}/resolve`): "it's there", giving the event's or card's ID, which is read back and recorded as ours; or "it isn't", which lets the next run make it |
| `started`, proposal still `executing` | the run stopped mid-change (a redeploy, a crash, a timeout) | once the proposal has been silent for 10 minutes (`proposals.heartbeat_at`), running it again takes it over: the `started` change becomes `uncertain`, and the rest run. The student settles the uncertain one as above |

**Once a day during launch week**, the on-duty person runs these read-only queries. They follow up on anything found with its student, who either runs the silent proposal again or settles the uncertain change:

```sql
-- Proposals whose run stopped and that nobody has run again
SELECT id, created_at, heartbeat_at FROM proposals
WHERE status = 'executing' AND heartbeat_at < now() - interval '10 minutes';
-- Changes waiting for the student to settle
SELECT proposal_id, change_index, recorded_at FROM change_outcomes WHERE status = 'uncertain';
```

The queries use a read-only database role (section 9). Each run also writes one `proposal_execution` log line (`final_status` and the count of completed, failed and uncertain changes). A dashboard panel and an alert on uncertain changes come from that line (#112), and once they exist they show partial executions as they happen.

## 9. Launch-week coverage, escalation and support

**Proposed for the team to confirm:**

| Day (Dec) | On duty | Backup |
|---|---|---|
| Wed 2 | John | Shreyas |
| Thu 3 | Shreyas | Zesan |
| Fri 4 | Zesan | Jing |
| Sat 5 | Jing | Victor |
| Sun 6 | Victor | John |

- **Hours:** 9:00–21:00 Eastern. Outside them, alerts still email the team and are handled the next morning. If something unsafe happens overnight, whoever sees it first turns the assistant off (section 2), which needs no other decision.
- **The on-duty person:**
  - checks the agent and API dashboards at the start, middle and end of the day, and Gemini's daily use in AI Studio;
  - handles alert emails within 30 minutes during hours, using the runbook;
  - keeps the smoke user's session alive (section 3). Reading it needs the project owner, since only the deployer can read the secret otherwise;
  - runs the reconciliation queries (section 8);
  - answers support requests within 2 hours.
- **Database access for whoever is on duty:** today only Shreyas can reach the `demo` database.
  - Before Dec 2, he creates a **read-only Neon role** that can only `SELECT` the product tables.
  - Its connection string goes into Secret Manager as `database-readonly-url-demo`, readable by the five of us.
  - That is enough for section 8's queries. Nobody on duty gets write access to the database.
- **Escalation**, in this order:
  1. the day's backup;
  2. **Shreyas or John** for anything that needs owner access: the Google Cloud project, Neon, the Gemini key's project, or Secret Manager. Shreyas gives John owner access for launch week, so escalation doesn't run through one person;
  3. **course staff** for a safety violation that affected another team's users (a change without approval, or one user reading another's data). We tell them the same day, after turning the assistant off.
- **Support channel:** a GitHub issue in this repository with a `launch-support` label, linked from the interface's footer, so every report has a record and an owner.
  - **Issues are public.** So the prefilled issue, and the getting-started page, say not to include personal details: no email addresses, grades, syllabus contents, or screenshots of a calendar or board.
  - **Private reports**, and students without a GitHub account, message Team 3 on the course Slack, as the getting-started page says.
  - **The footer link prefills the issue** instead of using an issue template, which GitHub reads only from `main`. Its title starts with "Support:".
  - **The on-duty person adds the label**: GitHub doesn't let people outside the team set it. So look for new issues without it as well.

## 10. Results

| Drill | Date | Result | Findings and fixes |
|---|---|---|---|
| Release rollback, all three services | Dec 3, `test` | **Passed.** Back 71 s, forward 13 s; old revisions served `/health` with `200` (section 4) | The agent's old revision starts cold (62 s) |
| Neon point-in-time restore into a throwaway branch | Dec 3, `demo` | **Passed.** Branch at `T` created in about a minute; every table matches production at `T`, nothing missing, nothing after `T` (section 6) | Branch deleted after. Pointing a service at a restored branch not rehearsed |
| `demo`'s daily dump restored into a disposable database | Dec 3 | **Passed.** Restored in under a second; every row that existed at the dump and still exists matches; the API runs on it (section 6) | Token decryption and moving a service to it not rehearsed |
| Agent release rollback | Dec 4 | **Rollback restored turns in 5 s** with one command. **The gate didn't stop the faulty release on `test`**: it checks only `/health` there, so the release took all traffic for 57 s. See below | Template step added to section 4. #175 (misleading "no such conversation"); the `test` gate needs a smoke session (#165) |
| Game day (model key rejected) | Dec 4 | **Recovered with the runbook as written, in 22 s.** Turns failed for 49 min, because the alert's email didn't reach the person responding. See below | #174 (alert recipients). Runbook: confirm with a test turn; query 2 h back, not 30 min |
| Backup restore into a disposable database | Dec 5 | **Restored in 1.1 s** (`pg_dump --format=custom` → `pg_restore` on fresh PostgreSQL 18); all 6 table counts and app-level reads matched. **Not run on Neon** (account holder unavailable; team failed to request access). See below | Share Neon project access across the team before launch week; RPO is up to 24 h (daily dump) or ≤ 6 h (Neon PITR) |
| Stage 1: our team on `demo` | Dec 1 to Dec 5 (in progress) | **5 of 5 people** completed S1 with every date correct: Shreyas (with help), Zesan, John, Jing, Victor. See below | Getting-started page (#146); set up Trello first (#171); reply describes a moved date backwards (#170); retry a transient Gemini error (#169) |
| Stage 2: sister team on `demo` | pending | | |
| Signed-in smoke check on `demo` | Dec 3 | Passed on all three services (job 2945); see section 3 | Copying the session: the Network tab, not the cookie list |

### Agent release rollback (Dec 4)

On `course-agent-test` only, from release `24a3521`, between 23:31 and 23:34 UTC. No merges into `hw2` happened during the run. It changed no student data and used about 3 model calls, all on the good release.

**The fault:** the release's own image with one wrong setting, `API_BASE_URL` pointing at a path the `test` API doesn't have. Docker wasn't available to build a faulty image, and a wrong setting in one environment is one of the faults the gate exists for ([HW2 drill](rollback-drill.md)). It fails every turn, and `/health` still answers `200`.

| Check | Expected | Observed (UTC) |
|---|---|---|
| Baseline turn, "List my courses." | names the course | 23:31, names "CS-GY 6083" (the first try got a Gemini `503`, Google overloaded; the retry worked) |
| The pipeline's deploy step (`scripts/deploy_agent.sh`, unchanged) with the faulty setting | the check fails, no traffic moves | **`/health` 200, signed-in check skipped (no smoke session on `test`), 100% of traffic moved to `rel-drill01` at 23:32:36** |
| A student's turn on the faulty release | fails | 23:32:52, the page says **"There's no such conversation"** (the API's `404` for the wrong path, passed through; no run record written) |
| Rollback, `update-traffic --to-tags=rel-24a3521=100` | one command | 23:33:28 to 23:33:33, **5 s** |
| Turn after rollback | works | 23:33:49, names "CS-GY 6083" in 7 s |
| Template | holds the good setting | still held the wrong one; put right by hand at 23:33:57, drill tag removed (its URL then answered `404`) |

**Findings:**

1. **On `test` the agent's gate is liveness only.** Without a stored smoke session, a release that breaks every turn passes. On `demo` the signed-in turn ("List my courses.") would have stopped it. Storing a session for `test` too (#165) closes the gap.
2. **The student is told something false** (#175): a misconfigured agent shows "There's no such conversation", which also sends whoever is on duty looking for a deleted conversation. It isn't counted by the failing-turns alert either.
3. **Rolling back traffic leaves the template wrong**, so the next deploy brings the fault back; the deploy script's `release` label also stayed `drill01` on the template until it was set back. Section 4 now says to fix both.

### Game day (Dec 4)

On `course-agent-test`, Dec 4 23:49 to Dec 5 00:41 UTC. No merges into `hw2` during the run. No student data changed (failed turns only read), and the failing turns made no successful model calls.

**The fault:** a rejected key added as version 2 of `gemini-api-key-test` (version 1, the real key, untouched), and a new revision from the serving image, reading it, given all traffic. That is how a revoked key shows up, so the runbook's fix applies as written. The [agent alert drill](runbook.md#agent-alert-drill)'s shortcut (the key as a plain setting) would make that fix fail for reasons that have nothing to do with the runbook.

| Time (UTC) | Step |
|---|---|
| 23:50:15 | The revision with the rejected key serves 100% of `test` |
| 23:50:30 to 23:50:47 | 5 turns as the test student, each "The assistant failed to answer; try again later." |
| 23:56:33 | Alert **opened** (5 min 46 s after the first failed turn), emailed to the alert address |
| 23:59:23 | Alert **closed** by itself, the fault still serving: no new turns came in |
| 00:38:49 | Diagnosed with the runbook's step 1: `model_unavailable` on every turn, Gemini answering `400`, so row "Gemini rejects our key" |
| 00:39:01 to 00:39:23 | Recovered with that row's steps: a new key version (for the drill, version 1's value piped in, never printed), a new revision from the serving image, traffic moved: **22 s** |
| 00:39:41 | A turn works again (5 s) |
| 00:39 to 00:41 | Rejected version disabled; traffic back on `rel-24a3521`'s revision; drill tag and labels removed; a last turn worked at 00:41:07 |

**Time to detect:** 5 min 46 s for the alert to open, but nobody responding saw it. **Time to diagnose:** under a minute once looked at. **Time to recover:** 22 s. **Total time turns failed:** about 49 minutes, almost all of it waiting.

**Findings:**

1. **The alert reached nobody on duty** (#174). Every alert goes to one email address (`alert_email`), not to the day's on-duty person. This is what made the outage 49 minutes instead of a few.
2. **A closed alert doesn't mean fixed.** It closed 3 minutes after opening because the test stopped sending turns. The runbook's "Confirm it's fixed" now also asks for a test turn.
3. **The runbook's query looked back only 30 minutes,** and found nothing when the response started 48 minutes later. It now looks back 2 hours.
4. **Open question: who can make a new Gemini key.** The fix needs a new key from AI Studio. The drill reused the real key, so it didn't test whether the person on duty can create one.

**What the drill didn't test:** a blind diagnosis. The responder knew the cause and wrote the rollout plan, so how clear the runbook is to someone reading it cold is still untested.

### Stage 1, first run (Dec 1)

Shreyas, on `demo`, release `3d8e253`, with their own Google and Trello accounts and their own Dropbox connected through the new App folder app (#155). The course was a made-up one with four dated items, so the right dates were known beforehand.

| Check | Result |
|---|---|
| Connections | Sign-in, Google Calendar, Trello and Dropbox all connected |
| Assistant turn | `proposal_ready` in 19 s, 6 model calls, 8 changes |
| Execution | `done` in 12.5 s: 8 of 8 completed, none failed or uncertain |
| Dates | All four events and three card dates correct, in Eastern time; an 11:59 PM deadline stayed on its day |
| Errors | No error-level log lines on `demo` from the release's deploy to the end of the run |

**What it doesn't show:**

- **It wasn't unassisted.** The course folder was first in the wrong place: it must be in the second `Course Autopilot` folder, inside the one Dropbox makes for the app. The first attempt ended with a reply and no proposal (the folder answered 404), and nothing was changed. #146's page gives the full path.
- **The dates were compared with the syllabus after the run, not before approval.** Approving makes the changes at once, so the review page is the last chance to check them.
- **Not checked:** the text of the plan document the run wrote.

### Stage 1, Zesan (Dec 3)

From Zesan's notes, posted on #107 by Jing. With their own accounts and syllabus, on `demo`.

| Check | Result |
|---|---|
| Time | About 17 minutes (4:30 to 4:47 PM), of which 7 to 10 were spent signing up for Trello: the browser's cookie settings blocked Trello's sign-up |
| Setup | The assistant set up the course from the syllabus; "all the details were correct and in their correct positions" |
| Changing the plan | Asked to move the final exam from Dec 21 to Dec 17: the change was right, but the assistant's reply described it backwards, from the 17th to the 21st (#170) |

**What changed because of it:** the getting-started page now says to set up Trello before starting (#171).

### Stage 1, John (Dec 5)

John's own Google, Dropbox and Trello accounts (the same ones he used for the S1 run on `test`, #95), on `demo`, release `24a3521`. The course was a made-up one, CS-GY 6233, with four dated items, so the right answers were known before the run. Only the getting-started page was followed.

| Check | Result (UTC) |
|---|---|
| Sign-in and connections | Signed in at 00:57:29; Dropbox, Google Calendar and Trello connected by 00:58:29 (Google showed "hasn't verified this app", as the page warns) |
| Syllabus | Put in `Apps / Course Autopilot / Course Autopilot / CS-GY 6233`; listed on Your courses at 00:59:26 |
| First request | "The assistant is busy right now" at 00:59:50: Gemini answered `503` on the third model call. Sent again a minute later, as the page says |
| Assistant turn | `proposal_ready` at 01:01:12, 3 model calls, 9 changes (4 events, 4 cards, the course plan) |
| Review | Every date and time checked against the syllabus **before** approving: all four right, including the change to daylight time (Mar 29 and May 13 are UTC−4, Feb 5 and Mar 9 UTC−5); an 11:59 PM deadline stayed on its day |
| Execution | `done` at 01:01:39: 9 of 9 completed, none failed or uncertain |
| Read back | The 4 events in Google Calendar at the proposed times, the 4 cards on the chosen Trello list, `course plan.md` in the course's Dropbox folder; Your courses shows 4 deadlines, 4 tasks, 1 document |
| Errors | No error-level log lines or 5xx responses on `demo` during the run |

About 4.5 minutes from start to the last change. **What it doesn't show:** how long a new student takes. The Trello board already existed and Dropbox had already approved the app during the `test` run, so connecting took one minute. One more thing seen: the `test` run's course (CS-GY 6083) is listed on `demo` too, with no deadlines, because both environments use the same Dropbox app folder for a person.

### Stage 1, Jing (Dec 5)

Total: 15 minutes from start to finish.
About 10 minutes creating a new Trello account and uploading the syllabus to Dropbox, the rest of the run
took about 5 minutes:
The conversation lasted 5 turns:
- One to set up the course (agent took 0m:49s)
- Two due to setting up the folders in Dropbox wrongly and having to fix it (agent took 0m:20s)
- One to ask for the course proposal to be created (agent took 0m:32s)
- One to correct some errors (agent took 0m:46s)

### Stage 1, Victor (Dec 5)

Following the getting_started guide:

| Check | Result |
|---|---|
| Connections | Signing in with Google OAuth, connecting Google Calendar, Trello, Dropbox, 12 minutes |
| Assistant turn | Created proposal with four calendar events and four trello cards in 1 minute |
| Execution | Setup successful, all Calendar events and Trello dates correct  |
| Errors | N/A |

### Backup restore (Dec 5)

Run by Jing (who did not write the backup runbook) on an ad-hoc deployment on a VPS running `postgres:18` Docker containers

**Note:** Neon was unavailable for this drill because the Neon account holder was unavailable and the rest of the team failed to ask him for access ahead of time, which was an oversight on all teammates' parts. The drill therefore exercised the `pg_dump` / `pg_restore` path from [database-backup.md](database-backup.md) against a fresh PostgreSQL 18 instance, not Neon's branch-restore UI or Cloud Storage download.

| Step | Command / check | Observed |
|---|---|---|
| Schema & seed | Applied all Alembic migrations (`Database.upgrade()`) on source DB and seeded representative rows | `users: 2`, `conversations: 2`, `messages: 3`, `proposals: 2`, `approvals: 1`, `change_outcomes: 3` |
| Backup (`pg_dump`) | `pg_dump --format=custom` (same format as `backup_main.py`) | **267 ms**, **27,409 bytes**, exit `0` |
| Restore (`pg_restore`) | `pg_restore --no-owner --no-privileges --clean --if-exists` into empty disposable PostgreSQL 18 instance | **1,067 ms (~1.1 s)**, exit `0` |
| Row-count check | Counted all 6 tables on source vs. restored DB | Exact match (`users: 2`, `conversations: 2`, `messages: 3`, `proposals: 2`, `approvals: 1`, `change_outcomes: 3`) |
| Representative operation | Queried restored DB through `course_autopilot_store` for user `drill-sub-1`, conversation `"CS-GY 6083 setup"`, completed proposal (3 changes), and 3 completed `change_outcomes` | Passed; all fields and foreign-key relationships intact |
| Teardown | Removed both temporary containers and deleted the dump and volume data | Clean |

**Recovery time and possible data loss:**
- **Recovery time (RTO):** **~1.1 s** for `pg_restore` itself (at launch-week scale, we expect **~2–5 min** end to end including downloading the dump from Cloud Storage, creating a Neon branch, and verifying row counts).
- **Possible data loss (RPO):** up to **24 hours** when restoring from the daily 04:00 Eastern `pg_dump` (or **0–6 hours** using Neon's point-in-time branch restore if caught within 6 hours).
