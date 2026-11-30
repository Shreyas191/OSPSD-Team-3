# Load Test

HW3 Milestone 2, Level 5 (#111). This page is the plan for the load test of real user journeys, and where its results go. The workload, environment and targets come from the [readiness record](readiness.md) (§1, the launch and its acceptance criteria; §2, capacity); this test replaces its **[assumed]** numbers with measured ones.

**Status (Nov 30):** the workload script and the slowed calendar are written and tested locally against the real API and agent apps (`tests/test_load_test.py`). **The run itself hasn't happened yet:** it needs the test environment set up as below, by someone with deploy rights.

## What a virtual user does

[`scripts/load_test.py`](https://github.com/Shreyas191/OSPSD-Team-3/blob/hw2/scripts/load_test.py) plays key scenario S1 the way a student does, timing every request:

1. upload a syllabus into a new course folder;
2. list their courses;
3. ask the assistant "Set up *course* from my syllabus.", answering its question if it asks one (at most twice);
4. open the proposal, approve the exact content, and run it;
5. read the course plan back from Trello and Google Calendar, and check every event and card is there.

Then two checks that must find nothing:

- **No duplicate writes on retry:** running the same proposal again adds no record.
- **Isolation:** another user asking for the proposal gets `404`.

The syllabi, and the answers to the assistant's questions, are the five labelled S1 evaluation cases ([`scripts/s1_eval_cases.json`](https://github.com/Shreyas191/OSPSD-Team-3/blob/hw2/scripts/s1_eval_cases.json)). Afterwards every event and card is removed through a delete proposal, and each course folder is deleted.

## Phases

| Phase | Users | Shape | Duration | Model calls (estimate) |
|---|---|---|---|---|
| **Steady** (the declared load) | 20 | Each user sets up one course every 10 minutes, starting at a random point in the first 10 | 15 minutes, plus setups still running | about 30 setups × 3 to 8 calls: **90 to 240** |
| **Burst** | 20 | Every user starts one setup within 10 seconds | Until all 20 finish | **60 to 160** |
| **Slow dependency** | 5 | As steady, with every Google Calendar call delayed 5 s (`CALENDAR_IMPL=slow`) | 10 minutes | about 5 setups: **15 to 40** |

**Quota.** The phases together could use up to about 440 of the test project's 500 model calls a day. The API's own cap (`MODEL_CALLS_PER_PROJECT_PER_DAY`, 500) stops the run before Gemini does, but nothing else can use the assistant on `test` that day. So the run is booked with the team, on a day no evaluation (#103–#105) runs.

**Expected queueing.** The declared load is about 16 model calls a minute, and the API admits 15 (`MODEL_CALLS_PER_MINUTE`, Gemini's free-tier rate). So some turns wait for the next minute, by design; each turn reports its wait (`waited_ms`), and the burst should show it clearly. In a local check, 24 calls in one second made the last turn wait 49 s, then succeed.

## Environment

Run on **`test`** only, never `demo`. Development users are only accepted on a revision that serves **no traffic**, reached through its own tagged URL, so the normal `test` URL never accepts them. The steps follow the runbook's [agent alert drill](runbook.md#agent-alert-drill).

**Before the run** (deploy rights needed):

1. Check `test` runs the real providers: `vertical_implementations` has `test = { issue_tracker = "team4", calendar = "team5" }`, and the calendar test token is current (renewed Nov 28; it lasts about a week).
2. A tagged API revision with development sign-in, serving no traffic:
   ```bash
   gcloud run services update cloud-storage-service-test --region=us-central1 --no-traffic \
     --tag=loadtest --update-env-vars=DEV_SIGN_IN=enabled
   ```
3. A tagged agent revision that calls that API revision, serving no traffic:
   ```bash
   gcloud run services update course-agent-test --region=us-central1 --no-traffic \
     --tag=loadtest --update-env-vars=API_BASE_URL=https://loadtest---cloud-storage-service-test-<hash>-uc.a.run.app
   ```
4. For the slow phase only, a second API tag, `loadslow`, with `--update-env-vars=DEV_SIGN_IN=enabled,CALENDAR_IMPL=slow,CALENDAR_DELAY_SECONDS=5`, and point the agent's tag at it.

**After the run:** these updates also change each service's template, so put the template back before anything else deploys (`--remove-env-vars=DEV_SIGN_IN,CALENDAR_IMPL,CALENDAR_DELAY_SECONDS` on the API, and the original `API_BASE_URL` on the agent). Then drop the tags with `gcloud run services update-traffic <service> --remove-tags=loadtest,loadslow`, and check the normal URL refuses `X-Dev-User` with `401`.

## Running it

```bash
API=https://loadtest---cloud-storage-service-test-<hash>-uc.a.run.app
AGENT=https://loadtest---course-agent-test-<hash>-uc.a.run.app
uv run python scripts/load_test.py --api $API --agent $AGENT --phase steady --users 20 --minutes 15 --out steady.json
uv run python scripts/load_test.py --api $API --agent $AGENT --phase burst --users 20 --out burst.json
uv run python scripts/load_test.py --api $SLOW_API --agent $AGENT --phase slow --users 5 --minutes 10 --out slow.json
```

Each run prints a table per operation (count, errors, p50, p95, max), the setups (proposed, done, every record found, stop reasons) and the safety counts. `--out` keeps every sample. Exit status 1 means a safety check found something.

## What passes

Against the readiness record's [objectives](readiness.md#service-level-indicators-and-objectives-per-operation):

| Measure | Objective | Steady | Burst | Slow |
|---|---|---|---|---|
| Ordinary API requests (list courses, view proposal, course plan), p95 | ≤ 500 ms | | | |
| Full agent turn, p95 (queue wait reported beside it) | ≤ 45 s; every turn ends by 60 s | | | |
| Execute an approved proposal, p95 | ≤ 30 s | | | |
| Unexpected errors (`5xx`, timeouts) | < 1% | | | |
| Deliberate rejections (`429`, `503 assistant_busy`) and the setups they stopped | reported | | | |
| Duplicate records after a retry | **0** | | | |
| Proposals another user could see | **0** | | | |

In the slow phase, executions are expected to miss the 30 s objective (each event costs two delayed calls). What it checks is that they still finish, and that nothing else slows down: list courses, view proposal, and agent turns that don't touch the calendar.

## Limits

- **Smaller courses than the record assumes.** The evaluation syllabi have 1 to 4 deadlines, against the 9 the record assumes, so an execution makes 2 to 8 writes, not 19. Execution times will be shorter than a real course's.
- **Shared test accounts.** Development users all write to `test`'s own Trello board and Google Calendar, not each to their own. That's the same per-request work as students' own accounts, but per-user connection lookups aren't exercised.
- **The client's view.** Latencies are measured by the script, from one machine, and include the network to Cloud Run. Cloud Run's request log is the server's view, for comparison.
- **One run per phase.** About 60 turns and 30 executions is enough for a p95, not a p99.

## Results

Not run yet.
