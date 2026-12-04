# S3 upcoming-work summary evaluation

Issue [#106](https://github.com/Shreyas191/OSPSD-Team-3/issues/106) asks for an overview
of approved work for a chosen period. For example, ask “What approved work is coming up
across my courses from November 27 through December 10, 2026, New York time? Flag packed
dates and suggest when I should start.” You can name one course or ask across courses.
Ask to save a course's suggested starts to get a pending start-early card proposal for
review and approval.

## Scope and assumptions

- The chosen local dates are inclusive. The current instant is the earliest eligible
  due time. UTC timestamps are converted to the requested IANA time zone for display
  and grouping.
- The plan tracks live records created through Course Autopilot's approval flow. The
  live event's end is the deadline proxy. This follows S1's point-deadline convention.
  The plan has no distinct due field for a timed assessment, so the same proxy applies
  there. Cards have titles but no due field in the plan. A matching card contributes
  no second deadline. Calendar events with no verifiable timestamp count as unavailable,
  so the summary can acknowledge incomplete coverage.
- The draft S3 product brief gives three deadlines in two days as a heavy-week example.
  The implementation counts three or more across one or two consecutive local dates,
  including across courses. It reports the earliest qualifying window, then skips dates
  already included in that cluster. Each deadline contributes to at most one cluster.
  Deadlines outside a cluster still appear in the course summary. The live plan
  carries no grade weights or effort estimates.
- Across courses, the tool makes one course-list request and one plan request per course
  with recorded events. The course list has no size cap, and the turn's tool-call limit
  does not bound this fan-out. For the student-sized plans in scope, the tool reads every
  eligible course to avoid silently omitting deadlines. A student can scope the request
  to one course, which makes a single plan request.
- A suggested start can fall from today through the day before a deadline. The tool uses
  the preceding local day as a simple default. Work due today gets flagged for immediate
  attention. The date is in the proposed card's title if the student asks to save it,
  since the existing create-card operation only accepts a title.

## Case and rubric

The labeled fixture in `scripts/s3_eval_cases.json` uses a Database Systems course and an
Operating Systems course, with four included deadlines and one three-deadline cluster.
It also seeds mirrored cards, a past deadline, an event immediately outside the window,
and an unavailable event. Like S1 in [PR #139](https://github.com/Shreyas191/OSPSD-Team-3/pull/139),
the runner uses the real agent and API apps, SQLite and in-memory providers. The fixture
itself is set up through the API's create, approve, and execute flow.

Run `uv run python scripts/s3_eval.py --out /tmp/s3.json` with a configured test Gemini key.
The runner checks the plan against the labels and verifies the summary turn leaves
provider records intact and produces no saved proposal. Review the real model reply
against these criteria before marking the case passed.

- Group the four labeled items by course in chronological order with correct New York due
  dates. Include each once. Exclude past, out-of-window and unavailable items from deadlines.
- Flag the three due December 3–4 as a cross-course cluster and mention incomplete coverage.
- Give optional start dates for the four items. Each date must be no earlier than the
  fixture's local today and before that item's due date.
- Collect a usefulness rating from a student who saw the summary. Record the observed
  rating on a 1–5 scale.

The labeled cases `adjacent-single-day` and `three-day-chain` cover counts of 1/3 and
2/2/2 on consecutive local dates starting Dec 7. Each expects a single Dec 7–8 cluster
with four deadlines. In the three-day case, both Dec 9 deadlines remain visible in
their course summaries. Use `--case <id> --scripted` to exercise each fixture and
check its structured output without a model key.

## Results

See the [raw run evidence](evidence/hw3-s3-evaluation.json). The scripted control passed
all structured checks through both apps. It used a fixed reply to exercise the harness.

The real-model case returned in 11.2 seconds using `gemini-3.5-flash-lite` (prompt version
`340423c9`), with two calls and 3,708 tokens. Structured checks passed. The reply met
the first four rubric checks for grouping, filtering, clustering, coverage notice and start
dates. No student feedback was collected, so the rating remains pending.
