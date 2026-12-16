# Launch Week: Traction and Retrospective

HW3 Milestone 3. Course Autopilot launched on `demo` on Dec 2, 2026, with a [getting-started page](https://course-web-demo-423718180353.us-central1.run.app/getting-started). This page reports what users did during launch week (Dec 2–8), measured against the success metrics in the [product brief](product-brief.md), and looks back at what the plan got right and wrong.

## How it was measured

- **Source:** the `demo` database, read-only, Dec 2–8 (Eastern time):
  - users and their provider connections;
  - conversations;
  - each turn's run record (stop reason, model calls, tools, duration);
  - proposals, approvals and change outcomes.
- **Excluded:** the account that runs the automated smoke check. Its 66 proposals and 12 turns are scripted.
- **Returning users:** sessions are deleted at sign-out, so a returning user is counted by the days on which they sent a message.
- **Sample size:** one person from another team used the product, alongside two of our own teammates. Read every number below as a count, not a rate.

## Traction

### Who used it

| Users | Count | What they did |
|---|---|---|
| Outside users (Team 6) | 1 | Completed S1 end to end. They rejected the first proposal, approved a fresh one (5 changes), and checked the records in the real providers ([#182](https://github.com/Shreyas191/OSPSD-Team-3/issues/182)). |
| Teammates using the agent | 2 | Both completed S1. One made a setup of 9 changes. The other made 6 setups and 3 S3 reviews over 3 days. |
| Signed in, never connected a provider | 1 | A teammate; stopped before S1's first step. |

### S1: set up a course

| Measure | Launch week | Pre-launch |
|---|---|---|
| People who started S1 / completed it | 3 / 3 | — |
| Proposals shown | 9 | — |
| Proposals approved | 8 of 9; 1 rejected by the user, then redone | — |
| Approved proposals fully done | 7 of 8; 1 stopped at a failed change | — |
| Changes made | 99 completed, 1 failed, 0 uncertain | — |
| Turns that ended with a proposal or an answer | 13 of 16 (81%) | [S1 evaluation](s1-evaluation.md): 5 of 5 setups. [Load test](load-test.md): 62% of setups |
| Turns lost | 2 to Gemini (`model_unavailable`), 1 to the daily limit | Load test: 38% of turns at the declared load |
| Proposals refused by validation, then corrected in the same turn | 5 refusals over 4 turns | S1 evaluation: 0 |
| Model calls per turn / turn time | 68 calls in 16 turns (4.3 each); median 17.5 s, longest 50.4 s | S1 evaluation: 5 calls, about 28 s |

The brief's S1 target is ≥95% of dates correct against a hand-labeled set. Launch-week syllabi weren't labeled, so date accuracy wasn't measured. Team 6 checked their events in Google Calendar and reported no wrong dates. They did find the 4:30–5 PM event for a 5 PM deadline unexplained (fixed in #183).

### S3 and returning users

- **S3:** 3 review turns, all from one teammate, all answered from the saved plan. We didn't collect the usefulness ratings the brief asked for, so their quality is unmeasured.
- **Second sessions:** 1 of the 3 people who used the agent came back on another day (a teammate, on 3 days). The outside user came on one day.

### Security

No rule in the brief's "must never break" column was broken:
- no access across student accounts;
- no unapproved write;
- no duplicate write (0 changes were left `uncertain`).

### What users said

- Team 6: "The main flow worked" ([#182](https://github.com/Shreyas191/OSPSD-Team-3/issues/182)).
- They also raised four points, each with a disposition on the issue:

| Point | Disposition |
|---|---|
| A first-visit error | Fixed in [#183](https://github.com/Shreyas191/OSPSD-Team-3/pull/183) |
| Events without the course name | Fixed in #183 |
| An unexplained 30-minute event | Fixed in #183 |
| Results without links | Fixed in #183 for events and the course plan. Planned for Trello cards. |

### Polite praise and evidence

- **Evidence of value:**
  - Every person who connected the providers completed S1.
  - The outside user verified the records in their own accounts.
  - The approval step was used as designed: one in nine proposals was rejected and redone.
- **What we can't claim:**
  - Demand. One outside user is too few to judge it.
  - Usefulness of S3.
  - Date accuracy at launch.

## Retrospective

### 1. Which assumptions in the brief were right, and which were wrong?

**Right**

- **Students want to review before anything is written** (assumption 3, test A2). The one outside user used the review step as intended: they rejected the first proposal and approved a fresh one. No one asked for automatic writes.
- **Isolation and approval would hold** (assumption 2). They held in the security suite, the adversarial evaluation, the load test (0 duplicates, 0 leaks in 26 checks) and launch week. They held even when the model followed an injected instruction in one adversarial run: the proposal stayed pending and nothing changed.
- **Extraction is not the weak point** (assumption 1). A1 got 48 of 48 explicit dates with no guesses. No launch user reported a wrong date.

**Wrong**

- **That a correct extraction makes a correct proposal.** The first agent set up 0 of 5 courses. Extraction was fine; the tool's description let the model build invalid changes. The brief ranked extraction as the top risk, and the risk was really in the tool interface.
- **That students would understand the responses** (assumption 4). This was weaker than we planned for:
  - a 30-minute event for a single deadline wasn't explained;
  - event titles without the course couldn't be searched;
  - the assistant's reply could describe a change backwards (#170).
- **Capacity on the free model tier.** We sized launch week from the free tier's 15 calls a minute, but not for its reliability. Gemini refused about 9% of calls under load, and one refusal ends a turn (#169). Our per-minute limit counted clock minutes, so a burst still went over Gemini's rolling minute (#172).
- **The 500 ms read objective.** Reads that go to the providers took 0.81–1.87 s at p95. The objective was an assumption, never a measurement.
- **Reach.** We planned for other teams to use the product, but sign-in only works for testers we list by hand while the Google app is unverified. One outside user arrived.

### 2. What did users do that we did not expect?

- **They checked the providers, not our page.** Team 6 opened Google Calendar, Trello and Dropbox to confirm each record, and searched the calendar by course name, which found nothing. We had designed the results page as the place to check, without links to any of it.
- **They rejected a whole proposal and asked again,** rather than unticking parts of it. The review page lets a student untick any change, but the issue doesn't say why they chose to start over.
- **They deleted records directly in a provider.** A teammate found (#180) that an event or card deleted in Google Calendar or Trello stays in our plan, so the assistant can propose updating it and the update fails.
- **They cleaned up and disconnected.** After testing, Team 6 deleted their events and files and disconnected all three providers. We had no flow for "leave and take my data", and they did it by hand.
- **They signed in and stopped.** A teammate signed in but never connected a provider. We don't know why: we have no telemetry between signing in and the first connection.

### 3. What would we change about how we planned the work?

- **Run the real-model evaluation in the first week of the build, not the last.** Scripted-model tests all passed while the real model built 0 valid proposals. We found out in the last week of November, days before the Milestone 2 deadline.
- **Load-test before launch week, with the limits we actually rely on.** The load test ran on Dec 3, after launch. It found the clock-minute limit and the 503 problem only after users had arrived.
- **Plan for retries from the start, where the provider is known to be unreliable.** Our "no speculative retries" rule was right in general. But the free tier's 503s were predictable, and a single retry would have cut the turn failure rate from about 38% to about 4%.
- **Treat reach as a launch task with an owner.** Verifying the Google app, or adding the other teams' testers early, would have brought more than one outside user.
- **Measure the steps between screens.** We logged turns and proposals well, but not sign-in → connect → first message, so we can't explain the user who stopped.
- **Plan when releases go out during launch week.** 19 PRs merged into `hw2` between Dec 2 and Dec 8, and each one redeployed `demo` while users were trying the product. A set window for releases would have kept what users saw stable.

## Follow-ups

| Issue | Change | Status |
|---|---|---|
| [#169](https://github.com/Shreyas191/OSPSD-Team-3/issues/169) | Retry a transient model error once inside the turn | Planned |
| [#172](https://github.com/Shreyas191/OSPSD-Team-3/issues/172) | Count model calls over a rolling minute; wait on Gemini's own 429 | Planned |
| [#170](https://github.com/Shreyas191/OSPSD-Team-3/issues/170) | State the assistant's reply from the stored proposal | Planned |
| [#180](https://github.com/Shreyas191/OSPSD-Team-3/issues/180) | Retire records deleted directly in a provider | Planned |
| — | Link Trello cards on the results page | Planned |
| — | Rerun the load test after #169 and #172 | Planned |
