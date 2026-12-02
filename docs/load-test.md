# Load Test

HW3 Milestone 2, Level 5 (#111). This page is the plan for the load test of real user journeys, and where its results go. The workload, environment and targets come from the [readiness record](readiness.md) (§1, the launch and its acceptance criteria; §2, capacity); this test replaces its **[assumed]** numbers with measured ones.

**Status (Dec 1):** the workload script and the slowed calendar are written and tested locally, against the real API and agent apps (`tests/test_load_test.py`) and against services that fail, time out or refuse on purpose (`tests/test_load_test_failures.py`). **The run itself hasn't happened yet:** it needs the test environment set up as below, by someone with deploy rights.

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
| Ordinary API requests (list courses, view proposal, course plan), p95 | ≤ 500 ms | | | |
| Full agent turn, p95 (queue wait reported beside it) | ≤ 45 s; every turn ends by 60 s | | | |
| Execute an approved proposal, p95 | ≤ 30 s | | | |
| Unexpected errors (`5xx` other than refusals, timeouts, transport errors) | < 1% | | | |
| Deliberate rejections (`429`: `assistant_busy` and the model-call limits; `503 service_busy`) and the setups they stopped | reported | | | |
| Turns that answered `200` but ended on a limit or failure (counted as failed turns) | reported | | | |
| Duplicate records after a retry (checks made / skipped) | **0** | | | |
| Proposals another user could see (checks made / skipped) | **0** | | | |

In the slow phase, executions are expected to miss the 30 s objective (each event costs two delayed calls). What it checks is that they still finish, and that nothing else slows down: list courses, view proposal, and agent turns that don't touch the calendar.

## Limits

- **Smaller courses than the record assumes.** The evaluation syllabi have 1 to 4 deadlines, against the 9 the record assumes, so an execution makes 2 to 8 writes, not 19. Execution times will be shorter than a real course's.
- **The duplicate check sees only what our database recorded.** It compares the course plan, which lists the records our executions stored. An event or card created twice at Google or Trello but recorded once wouldn't show. The script could compare cards with the board's own list, but only with Trello credentials of its own, and none for Google Calendar; we kept provider credentials out of it. Tests cover the cases that could cause one: a retry runs only the changes not yet made, an uncertain write is never retried by itself, and a run taken over or frozen mid-change never repeats it (`test_a_partial_failure_keeps_completed_changes_and_a_retry_runs_only_the_rest`, `test_an_uncertain_write_is_never_retried_automatically`, `test_a_run_that_stops_mid_change_is_taken_over_and_never_repeats_the_write` and `test_a_frozen_run_that_wakes_after_a_takeover_repeats_nothing` in `test_proposal_routes.py`).
- **Shared test accounts.** Development users all write to `test`'s own Trello board and Google Calendar, not each to their own. That's the same per-request work as students' own accounts, but per-user connection lookups aren't exercised.
- **The client's view.** Latencies are measured by the script, from one machine, and include the network to Cloud Run. Cloud Run's request log is the server's view, for comparison.
- **One run per phase.** About 60 turns and 30 executions is enough for a p95, not a p99.

## Results

Not run yet.
