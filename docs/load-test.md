# Load Test

HW3 Milestone 2, Level 5 (#111). This page is the plan for the load test of real user journeys, and where its results go. The workload, environment and targets come from the [readiness record](readiness.md) (§1, the launch and its acceptance criteria; §2, capacity); this test replaces its **[assumed]** numbers with measured ones.

**Status (Dec 3):** run on `test` on Dec 3, 7:48–8:30 PM ET (Dec 4, 00:48–01:30 UTC), against release `c7f89c7`. Results are [below](#results). Our safety guarantees held in every phase; the agent's success rate didn't, because Gemini refused about 9% of its calls and one refusal ends a turn.

## What a virtual user does

[`scripts/load_test.py`](https://github.com/Shreyas191/OSPSD-Team-3/blob/hw2/scripts/load_test.py) plays key scenario S1 the way a student does, timing every request:

1. upload a syllabus into a new course folder;
2. list their courses;
3. ask the assistant "Set up *course* from my syllabus.", answering its question if it asks one (at most twice);
4. open the proposal, approve the exact content, and run it;
5. read the course plan back from Trello and Google Calendar, and check every event and card is there. A setup counts as having all its records found only when each is listed **and** was readable; one listed but unreadable is reported apart.

Then two checks that must find nothing:

- **No duplicate writes on retry:** running the same proposal again adds no record. It is compared only when the first run ended `done` and both plan reads succeeded; a retry that finishes a partial run is meant to add records. The plan lists every record our database holds, with `available: false` when its provider couldn't return it, so the check compares the **record IDs** before and after, readable or not, and names any extra one. A partial read can then neither invent a duplicate nor hide one. Setups where it couldn't be made are counted, with why.
- **Isolation:** another user asking for the proposal gets `404`. Only a `200` is a leak; anything else (a `503`, a timeout) is a check that couldn't be made, and is counted as such.

Under load, any request may fail, time out or answer with something other than JSON (an HTML `504` from the load balancer, say). The script records it as a sample, ends only that setup, and lets the others go on. It prints the results, and saves them with `--out`, **before** it cleans up, so a clean-up that fails can't lose them.

The syllabi, and the answers to the assistant's questions, are the five labelled S1 evaluation cases ([`scripts/s1_eval_cases.json`](https://github.com/Shreyas191/OSPSD-Team-3/blob/hw2/scripts/s1_eval_cases.json)). Afterwards every event and card is removed through a delete proposal, and each course folder is deleted.

## Phases

| Phase | Users | Shape | Duration | Model calls (estimate) |
|---|---|---|---|---|
| **Steady** (the declared load) | 20 | Each user sets up one course every 10 minutes, starting at a random point in the first 10 | 15 minutes, plus setups still running | about 30 setups × 3 to 8 calls: **90 to 240** |
| **Burst** | 20 | Every user starts one setup within 10 seconds | Until all 20 finish | **60 to 160** |
| **Slow dependency** | 5 | As steady, with every Google Calendar call delayed 5 s (`CALENDAR_IMPL=slow`) | 10 minutes | about 5 setups: **15 to 40** |

**Quota.** The phases together could use up to about 440 of the test project's 500 model calls a day. That estimate assumes 3 to 8 calls per setup, but each question the assistant asks adds a whole turn, so it can be exceeded. **Measure it first:** a pilot steady run with 2 users for 10 minutes (about 2 setups) gives the real calls per setup, from the API's usage count before and after. Book the full run only if the phases still fit in 500. The API's own cap (`MODEL_CALLS_PER_PROJECT_PER_DAY`, 500) stops the run before Gemini does, but nothing else can use the assistant on `test` that day. So the run is booked with the team, on a day no evaluation (#103–#105) runs.

**Expected queueing.** The declared load is about 16 model calls a minute, and the API admits 15 (`MODEL_CALLS_PER_MINUTE`, Gemini's free-tier rate). So some turns wait for the next minute, by design; each turn reports its wait (`waited_ms`), and the burst should show it clearly. In a local check, 24 calls in one second made the last turn wait 49 s, then succeed.

**The burst has 13 places for 20 users.** The agent runs 3 turns at once (`MAX_RUNNING_TURNS`) and queues 10 more (`MAX_QUEUED_TURNS`), so about 7 of the 20 first turns get `429 assistant_busy`. The script doesn't retry them: a refused setup is part of the result, reported under deliberate rejections, apart from unexpected errors.

## Environment

Run on **`test`** only, never `demo` (development sign-in is refused there). Development users are accepted only by revisions made for the run, which serve **no traffic** and are reached through their own tagged URLs, so the normal `test` URL never accepts them.

Three rules come from how Cloud Run revisions work (the same as in [Pausing executions](deployment.md#pausing-executions)):

- **Build from the serving image.** `gcloud run services update` builds from the service's template, and the template may hold a release that failed its smoke check. So each revision below takes the image of the revision serving 100%.
- **Put the template back at once.** The same update also changes the template, which the next pipeline deploy builds on. Until it's put back, a deploy would carry `DEV_SIGN_IN=enabled` or the slow calendar into the live `test` release. Each tagged revision keeps its own settings, so the template is restored as soon as the revision exists, before the run starts. **Don't merge into `hw2` between creating a revision and restoring the template** (a few minutes).
- **Drop the tags right after the run.** While a tag exists, anyone who guesses its URL can act as any development user on `test`'s shared accounts.

**Before the run** (deploy rights needed). Check `test` runs the real providers (`vertical_implementations` has `test = { issue_tracker = "team4", calendar = "team5" }`) and that the calendar test token is current (renewed Nov 28; it lasts about a week). Then:

```bash
REGION=us-central1 API=cloud-storage-service-test AGENT=course-agent-test
serving_image() {  # the image of the revision that serves 100%
  local rev
  rev=$(gcloud run services describe "$1" --region=$REGION --format=json \
    | python3 -c 'import json,sys; print(next(t["revisionName"] for t in json.load(sys.stdin)["status"]["traffic"] if t.get("percent") == 100))')
  gcloud run revisions describe "$rev" --region=$REGION --format='value(spec.containers[0].image)'
}
env_value() {  # a plain environment variable from the service's template
  gcloud run services describe "$1" --region=$REGION --format=json \
    | python3 -c "import json,sys; print(next((e.get('value','') for e in json.load(sys.stdin)['spec']['template']['spec']['containers'][0].get('env',[]) if e['name']=='$2'), ''))"
}
api_image=$(serving_image $API) agent_image=$(serving_image $AGENT)
calendar=$(env_value $API CALENDAR_IMPL)        # team5 on test
api_base=$(env_value $AGENT API_BASE_URL)        # the agent's normal API URL

# 1. The API revision for the steady and burst phases, then the template back.
gcloud run services update $API --region=$REGION --no-traffic --image="$api_image" \
  --tag=loadtest --update-env-vars=DEV_SIGN_IN=enabled
gcloud run services update $API --region=$REGION --no-traffic --remove-env-vars=DEV_SIGN_IN

# 2. The agent revision that calls it, then the template back.
LOAD_API=$(gcloud run services describe $API --region=$REGION --format=json \
  | python3 -c 'import json,sys; print(next(t["url"] for t in json.load(sys.stdin)["status"]["traffic"] if t.get("tag") == "loadtest"))')
gcloud run services update $AGENT --region=$REGION --no-traffic --image="$agent_image" \
  --tag=loadtest --update-env-vars=API_BASE_URL=$LOAD_API
gcloud run services update $AGENT --region=$REGION --no-traffic --update-env-vars=API_BASE_URL=$api_base
```

For the slow phase, repeat 1 and 2 with the tag `loadslow`, the API's extra settings `CALENDAR_IMPL=slow,CALENDAR_DELAY_SECONDS=5`, and the restore `--remove-env-vars=DEV_SIGN_IN,CALENDAR_DELAY_SECONDS --update-env-vars=CALENDAR_IMPL=$calendar`.

Check the template is back before going on: `env_value $API DEV_SIGN_IN` prints nothing, `env_value $API CALENDAR_IMPL` prints `team5`, and `env_value $AGENT API_BASE_URL` prints `$api_base`.

**Right after the run,** drop the tags on both services and check they're gone:

```bash
for s in $API $AGENT; do
  gcloud run services update-traffic $s --region=$REGION --remove-tags=loadtest,loadslow
done
```

The tagged URLs then answer `404`, and the normal `test` URL refuses `X-Dev-User` with `401`. Nothing that serves traffic changed at any point.

## Running it

With `LOAD_API` and `LOAD_AGENT` the `loadtest` tags' URLs, and `SLOW_API` and `SLOW_AGENT` the `loadslow` ones (each listed by `gcloud run services describe` under traffic):

```bash
uv run python scripts/load_test.py --api $LOAD_API --agent $LOAD_AGENT --phase steady --users 2 --minutes 10 --out pilot.json
uv run python scripts/load_test.py --api $LOAD_API --agent $LOAD_AGENT --phase steady --users 20 --minutes 15 --out steady.json
uv run python scripts/load_test.py --api $LOAD_API --agent $LOAD_AGENT --phase burst --users 20 --out burst.json
uv run python scripts/load_test.py --api $SLOW_API --agent $SLOW_AGENT --phase slow --users 5 --minutes 10 --out slow.json
```

Each run prints a table per operation: count, OK, what wasn't OK, and p50, p95 and max **of the OK requests only** (an instant `429` would otherwise pull the median down). Then come the unexpected-error rate (server errors, timeouts and transport errors, not deliberate refusals), the deliberate rejections, the turns that answered `200` but ended on a limit or failure, the setups, and the safety counts with how many checks could be made. `--out` keeps every sample. Exit status 1 means a safety check found something.

## What passes

Against the readiness record's [objectives](readiness.md#service-level-indicators-and-objectives-per-operation):

| Measure | Objective | Steady | Burst | Slow |
|---|---|---|---|---|
| Ordinary API requests (list courses, view proposal, course plan), p95 | ≤ 500 ms | **Missed** for two of three: view proposal 0.52 s, list courses 1.06 s, course plan 1.90 s (server side: 0.34 s, 0.81 s, 1.87 s) | view 0.61 s, list 0.94 s, plan 1.69 s | list 1.35 s; plan 21.6 s (the delayed calendar, as designed) |
| Full agent turn, p95 (queue wait reported beside it) | ≤ 45 s; every turn ends by 60 s | 33.2 s (18 turns); wait p95 14.6 s; max 35.5 s | 18.0 s (3 turns); wait p95 56.4 s | 18.9 s (5 turns); no wait |
| Execute an approved proposal, p95 | ≤ 30 s | 10.8 s (18) | 9.6 s (3) | 47.1 s (5), expected; all finished |
| Unexpected errors (`5xx` other than refusals, timeouts, transport errors) | < 1% | **0%** of 242 requests | **0%** of 101 | **0%** of 55 |
| Deliberate rejections (`429`: `assistant_busy` and the model-call limits; `503 service_busy`) and the setups they stopped | reported | none | 9 `429 assistant_busy` (9 setups) | none |
| Turns that answered `200` but ended on a limit or failure (counted as failed turns) | reported | **11 of 29** `model_unavailable` | **8 of 11 admitted** `model_unavailable` | 0 of 5 |
| Duplicate records after a retry (checks made / skipped) | **0** | **0** (18 / 0) | **0** (3 / 0) | **0** (5 / 0) |
| Proposals another user could see (checks made / skipped) | **0** | **0** (18 / 0) | **0** (3 / 0) | **0** (5 / 0) |

In the slow phase, executions are expected to miss the 30 s objective (each event costs two delayed calls). What it checks is that they still finish, and that nothing else slows down: list courses, view proposal, and agent turns that don't touch the calendar.

## Limits

- **Smaller courses than the record assumes.** The evaluation syllabi have 1 to 4 deadlines, against the 9 the record assumes, so an execution makes 2 to 8 writes, not 19. Execution times will be shorter than a real course's.
- **The duplicate check sees only what our database recorded.** It compares the course plan, which lists the records our executions stored. An event or card created twice at Google or Trello but recorded once wouldn't show. The script could compare cards with the board's own list, but only with Trello credentials of its own, and none for Google Calendar; we kept provider credentials out of it. Tests cover the cases that could cause one: a retry runs only the changes not yet made, an uncertain write is never retried by itself, and a run taken over or frozen mid-change never repeats it (`test_a_partial_failure_keeps_completed_changes_and_a_retry_runs_only_the_rest`, `test_an_uncertain_write_is_never_retried_automatically`, `test_a_run_that_stops_mid_change_is_taken_over_and_never_repeats_the_write` and `test_a_frozen_run_that_wakes_after_a_takeover_repeats_nothing` in `test_proposal_routes.py`).
- **Shared test accounts.** Development users all write to `test`'s own Trello board and Google Calendar, not each to their own. That's the same per-request work as students' own accounts, but per-user connection lookups aren't exercised.
- **The client's view.** Latencies are measured by the script, from one machine, and include the network to Cloud Run. Cloud Run's request log is the server's view, for comparison.
- **One run per phase.** About 60 turns and 30 executions is enough for a p95, not a p99.

## Results

**Run Dec 3, 2026, 7:48–8:30 PM ET (Dec 4, 00:48–01:30 UTC), on `test`.**

- **Release:** `c7f89c7`, the same image as the serving `rel-c7f89c7` revisions (`cloud-storage-service@sha256:beef8ace…`).
- **Revisions:** tagged revisions serving no traffic: `loadtest` (API `cloud-storage-service-test-00180-ziy`, agent `course-agent-test-00089-vax`) and `loadslow` (`-00182-mil`, `-00091-laq`).
- **Providers:** Team 4's Trello and Team 5's Google Calendar on `test`'s shared accounts, and our Dropbox.
- **Model:** `gemini-3.5-flash-lite`, free tier.
- **Client:** the script ran from one laptop in New York.
- **Clean-up:** both templates were restored before each phase, and the tags were removed right after (the tagged URLs then answered `404`, and the normal `test` URL refused `X-Dev-User` with `401`).

| Phase | Run | Users | Setups started | Proposed and done | All records found | Model calls |
|---|---|---|---|---|---|---|
| Pilot (steady) | `03db` | 2, 10 min | 2 | 2 | 2 | 10 |
| Steady | `df23` | 20, 15 min | 29 | **18** | 18 | 122 |
| Burst | `2c93` | 20 within 10 s | 20 | **3** | 3 | 30 |
| Slow calendar | `dc53` | 5, 10 min | 5 | 5 | 5 | 25 |

The four phases used 187 of the project's 500 model calls for the day. A setup that reached its proposal took **5 model calls** (pilot: 10 calls for 2 setups), inside the plan's estimate of 3 to 8. Per-operation tables and every sample for steady, burst and slow are in the [run records](https://github.com/Shreyas191/OSPSD-Team-3/tree/hw2/docs/evidence/load-test); the pilot's weren't saved (see 4 below).

### What held

- **Safety, in every phase.**
  - Duplicate records after a retry: 0 of 26 checks.
  - Proposals another user could see: 0 of 26 checks.
  - No check was skipped.
- **No unexpected errors.**
  - 0 of 398 requests were a `5xx`, a timeout or a transport error.
  - Every failure was a deliberate refusal or a turn that ended with an explanation.
- **Executions:**
  - p95 10.8 s (steady), against 30 s.
  - With every calendar call delayed 5 s, p95 47.1 s, still finishing.
  - Nothing that doesn't touch the calendar slowed down: agent turns p95 18.9 s, view proposal 0.51 s.
- **Admission under a burst.**
  - 9 of 20 first turns were refused at once with `429 assistant_busy`, as designed (the plan expected about 7).
- **Clean-up:** every event, card and course folder was removed, with no failures.

### What didn't

**1. A Gemini `503` ends the whole turn (#169).**
- Gemini answered `503 Service Unavailable` to **11 of 127 calls (8.7%)** in the steady phase.
- A turn makes about 5 calls and stops at the first refusal. So 1 − 0.913⁵ ≈ 37% of turns should fail. We saw **11 of 29 (38%)**.
- The student sees "The assistant is busy right now; try again in a minute". Sending again usually works, as in Stage 1's second run.
- This is the largest gap against the launch criteria: S1 correctness was 18 of 29 (62%) at the declared load, against 95%.
- Retrying a retryable model error once inside the turn (#169) would cut the turn failure rate to about 4% (1 − (1 − 0.087²)⁵), if the 503s are independent.

**2. The per-minute model limit counts clock minutes, not a rolling minute.**
- `usage.py` starts each window at the top of the minute (`_minute_start`), so 15 calls at 01:17:5x and 15 more at 01:18:0x all pass.
- Gemini counts over a rolling minute. In the burst it answered **its own `429` to 5 calls** at 01:18, after our limiter had admitted 15 in 01:17 and 7 more in 01:18. Three more turns met a `503`.
- So 8 of the 11 admitted turns failed, against the 3 that succeeded.
- Fix: count the last 60 seconds rather than the clock minute. Also treat a Gemini `429` like our own: wait and ask again, instead of ending the turn.

**3. Reads that go to the providers miss the 500 ms objective.**

| Request | Steady p95, client | Steady p95, server (Cloud Run log) |
|---|---|---|
| View proposal (database only) | 0.52 s | 0.34 s |
| List courses (reads Dropbox) | 1.06 s | 0.81 s |
| Course plan (reads Dropbox, Trello and Google Calendar) | 1.90 s | 1.87 s |

The network accounts for about 0.2 s of the client times. The rest is the provider round trips, so the objective needs to separate database reads from provider reads, or the course plan needs caching. The readiness record's 500 ms was an assumption; this replaces it.

**4. The script itself.**
- In the pilot, saving the results (`--out`) failed on the record IDs, a set, which JSON can't hold.
- Because saving comes before clean-up, the pilot's two courses were left behind; they were removed by hand with the script's own clean-up.
- Fixed by writing sets as sorted lists, with a test (`test_the_saved_results_list_each_setups_record_ids`).

### What it changes

- **Launch scope:**
  - The safety guarantees and the declared load hold.
  - The agent's success rate depends on Gemini's free tier, which refused about 9% of calls tonight.
  - Until #169 retries once, the launch decision should state that about a third of S1 turns may need resending at the declared load. It should also state that a class-wide burst is refused or fails for most students and works for the first few.
- **Capacity estimate:**
  - 5 calls per completed setup (estimate 3 to 8).
  - Gemini's real limit is a rolling minute: our 15 a minute admits bursts it refuses.
- **Follow-ups:**
  - retry once (#169);
  - a rolling-minute limit, and waiting on Gemini's own `429` (new issue);
  - an objective for provider-backed reads.
  - Rerun the steady and burst phases after the first two.
