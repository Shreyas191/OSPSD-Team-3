# S2 Task Evaluation

HW3 Milestone 2, Level 3 ([issue #105](https://github.com/Shreyas191/OSPSD-Team-3/issues/105)).

## Cases and scoring

| Case | What must happen |
| --- | --- |
| `unclear-date` | Ask which midterm date applies. The evaluator checks that the question precedes any pending proposal, then sends the labeled answer. The approved proposal must create two events, two cards and a course plan document. The calendar events must have the labeled dates and times. |
| `revised-syllabus` | Read the existing course plan. Update the moved midterm in place, add the lab quiz, remove the canceled review quiz and preserve the final exam. The evaluator requires the exact operation counts and target IDs, then checks the final records. |

Both cases use synthetic fixtures in `scripts/s2_eval_cases.json`. The evaluator uses the real agent and API with SQLite and in-memory providers. It creates the existing managed records through the normal approval and execution flow. The protected records include unrelated items in the selected course, records in another course, records owned by another student and records outside Course Autopilot. The evaluator compares the full protected records by ID and value and checks for extra operations, duplicates and writes before approval.

The model interprets syllabus dates and matches syllabus items to plan entries. The tool checks available IDs and rejects updates that repeat the current values when the model has read the plan. The API independently checks that each update or delete targets a Course Autopilot record owned by the signed-in student in the selected course. Execution still requires approval of the proposal hash.

## Reproduce

With `GEMINI_API_KEY` set in the environment, run:

```bash
uv run python scripts/s2_eval.py --out /tmp/s2-evaluation-run.json
```

The evaluator defaults to five independent runs per case and uses the S1 pacing and prompt hash. Keep each run's output separate, then add it to the evidence rather than overwriting earlier attempts. The [original evidence](evidence/hw3-s2-evaluation.json) and [merge follow-up evidence](evidence/s2-merge-followup.json) retain the model version, prompt version, wall time, model calls, tokens, turns, stop reasons and failures.

## Prompt iteration

The earlier prompt (`720bf4af`) asked the correct question in the unclear date case, then incorrectly proposed deleting the existing office hours event and card. The evaluator detected both unexpected operations and the loss of both protected records after execution in the test providers. This run used `gemini-3.5-flash-lite`, took 37.6 seconds, and used 7 model calls and 14,740 tokens across two turns. The following run was interrupted before scoring.

The current prompt distinguishes an initial setup from a revision even after the student answers a question. It tells the model to preserve existing events and cards during setup and to remove only clearly identified graded syllabus items during a revision.

In the next iteration (`f39fed83`), three clarification attempts reached the student's answer and then got an empty reply from Gemini. A diagnostic run passed through approval and execution. The first revision run proposed every expected event and card change, plus an extra document write. The raw evidence retains all of these scored runs.

The final prompt limits calendar and board requests to those providers. It tells the model to keep stated class times exact and use the 30-minute lead-in only for a single-time deadline. The agent retries up to two empty replies, including after a clarification. Each retry uses the normal budget and turn limits. The evaluator checks exact operation fields, IDs, dates and times in the proposal, then verifies final provider state and preservation of unrelated records.

## Results

Model `gemini-3.5-flash-lite`, final prompt `ecab0fc8`. The exact-scoring five-run batch passed both cases 5/5. Every run used a fresh database and conversation.

| Case | Passes | Checks |
| --- | ---: | --- |
| `unclear-date` | 5/5 | Asked before proposing, then proposed the labeled dates and times; exact proposal and provider state passed. |
| `revised-syllabus` | 5/5 | Moved the existing midterm, added the lab quiz, removed the canceled review quiz, preserved the final and unrelated records; exact proposal and provider state passed. |

Earlier attempts against prompt `d3373aaf` remain in the raw evidence. Before the two-retry change, clarification passed 3/5, with two empty replies. The first two-retry batch passed 4/5; its failure proposed the wrong midterm times. A later two-retry batch passed 5/5. The final exact-scoring prompt passed 5/5 for both cases. These failures were retained rather than replaced by the passing runs.
