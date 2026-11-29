# Course Autopilot

**Product brief — working-backwards draft**  
**Launch window:** December 2–6, 2026  
**Team:** OSPSD Team 3, Document Storage vertical  
**Status:** Draft for team review. **Course Autopilot** is the product name currently used by Shreyas and John in the repository. The announcement below describes the intended launch, not a claim that every launch criterion has already passed.

### Course Autopilot helps students turn course documents into a plan they control

**New York, December 2, 2026** — Students often have to collect due dates and assignment details from syllabi and course documents, then enter them again into calendars and task trackers. When several classes become busy at once, that re-entry takes time. Some students also prefer entering work themselves because the process helps them remember it.

Course Autopilot is a student-focused assistant for setting up coursework across existing tools. A student connects their own Dropbox, Google Calendar, and Trello, then asks the assistant to prepare a plan from course documents already stored in Dropbox. The assistant proposes source-linked coursework tasks, calendar deadlines, and a course reference document. The student can inspect, edit, remove, or reject proposals before anything is written. Unclear dates are brought back to the student for clarification instead of being guessed.

The first release is designed for coursework with explicit, documentable deadlines. It is not a general-purpose planner, does not promise to solve procrastination, and does not automatically rearrange a student’s personal calendar. Effort estimates and project-breakpoint suggestions are optional planning aids, not guarantees.

During launch week, Team 3 will invite students from other teams to try course setup and upcoming-work review. The team will measure whether users can finish without coaching, whether proposed dates match their sources, how often students approve or edit proposals, and whether any change is made without approval. The goal is to reduce repetitive entry while preserving the student’s control over their own planning routine.

## Customer questions

### Who is this for?

University students taking several courses whose assignments and deadlines are spread across syllabi and course documents. It may help students who already use calendars, notes, or to-do lists but find copying course details into them tedious. It is not aimed at students who want an automatic system to make every scheduling decision for them.

### What does it do?

For a course, the assistant reads supported documents already in the student’s Dropbox course folder, identifies coursework and explicit dates, and prepares a proposal. The proposal can include Trello tasks, Google Calendar deadlines, and a Dropbox course reference document with useful source links. The student reviews the exact changes and chooses what to approve.

### What if the syllabus is unclear or two documents disagree?

The assistant should point to the relevant source and ask the student what to do. It must not invent a date, silently overwrite an existing entry, or write a change before approval. The student remains responsible for confirming what the instructor intended.

### Does it add everything automatically?

No. The assistant can prepare a set of changes, but the student reviews and approves the exact proposal. If the student removes items, the remaining changes are presented as a new proposal for review. The system records outcomes for each approved change and does not silently retry an uncertain provider write.

### What documents and planning information does it use?

The current implementation reads documents already in the student’s Dropbox course folder. The repository documents text PDFs and plain text as the first supported formats; a document-upload route is not part of the current interface PR. The first version reads coursework imported into the product and does not claim to know every personal commitment or calendar conflict.

### What does it not promise?

It does not interpret vague or flexible deadlines, guarantee effort estimates, prevent procrastination, or replace a student’s existing calendar or notes app. A revised-syllabus comparison and automatic time blocking are not launch promises unless the team verifies that the shipped build supports them.

### How can I trust it with my accounts?

Each student connects their own Dropbox, Google Calendar, and Trello accounts. The API service scopes records to that signed-in student. The model can read course information and propose changes, but only the API service can approve and execute them after the student’s confirmation. Provider credentials are kept out of the model context.

## Evidence from discovery

The three student conversations show different planning habits and different views on automation. See the individual notes: [Interview 1: Calendar and syllabi](interviews.md#interview-1-calendar-and-syllabi), [Interview 2: Calendar, project breakpoints, and follow-through](interviews.md#interview-2-calendar-project-breakpoints-and-follow-through), and [Interview 3: Synced notes and unclear course materials](interviews.md#interview-3-synced-notes-and-unclear-course-materials). The small sample suggests related coursework-planning friction beyond one person’s experience, but does not establish how common it is or that students generally want automation.

## Engineer questions

### What is the system and how does it use the three verticals?

The browser interface calls Team 3’s stateless API and agent services. The agent reads course documents and the current course plan through API tools, then proposes changes. The API validates ownership and proposal content, stores state in Neon, and performs approved provider operations through the shared contracts: Team 3’s Dropbox implementation, Team 4’s Trello implementation, and Team 5’s Google Calendar implementation. The interface does not call providers directly.

An approval is bound to the hash of the exact proposal the student saw. Execution verifies the approval, writes changes, reads them back where supported, and records each result as completed, failed, or uncertain. A delegated agent token permits reading and proposing; approval, execution, and resolving uncertain writes require the student’s session.

### What are the launch scenarios and their outcomes?

The measures below are proposed launch-week outcomes. Report counts and denominators alongside percentages because the launch sample will be small. The readiness record sets the system-level targets; this table makes them observable for the product scenarios.

| Scenario | Intended customer outcome | Launch-week measures and guardrails |
|---|---|---|
| **1. Set up a course** | A student turns a supported syllabus into a source-linked proposal and, after review, a course plan across their task tracker, calendar, and Dropbox. | **Accuracy:** at least 95% of explicit dates match a hand-labeled source set. **Completion:** record starts, proposals shown, proposals approved, executions completed, and setups finished without team help. **Approval share:** report proposals approved as-is, approved after editing/removing items, and rejected ÷ all proposals shown; treat this as a learning metric, not a target to maximize. **Safety:** zero provider changes without approval for the exact proposal hash; zero cross-user access; zero duplicate writes after retries. The readiness record also targets agent-turn p95 ≤45 seconds, execution p95 ≤30 seconds, unexpected errors <1%, and 99% availability over the launch window. |
| **2. Resolve an unclear or changed deadline** | A student sees what information is missing or changed, supplies clarification, and reviews any resulting update before it is written. | In the scripted ambiguous-date cases, target **zero guessed dates** and **zero unapproved overwrites**. During launch, record how many unclear items are flagged, how many students resolve them, and whether the final approved date matches the source or the student’s clarification. Revised-syllabus comparison is not yet evidenced as a complete shipped flow; test it as exploratory feedback unless the team verifies it before launch. |
| **3. Review upcoming coursework** | A student asks what imported coursework is coming up and receives a concise summary grounded in their saved course plan. | Record scenario attempts, whether the summary matches the student’s imported plan, and the student’s usefulness rating. Proposed initial target: at least **4/5 average usefulness** among users who complete the scenario. Guardrails: no invented dates or assignments, no claim to account for commitments outside imported coursework, and any effort estimate is visibly labeled as an estimate and can be ignored or corrected. If effort estimates or breakpoint suggestions are not present in the launch build, report them as deferred rather than implying they shipped. |

### What evidence exists today, and what remains open?

- The A1 assumption test in merged PR [#118](https://github.com/Shreyas191/OSPSD-Team-3/pull/118) scored **48/48 explicit dates correct** across three runs of five course examples, with zero guessed dates. It also found weaknesses: some vague-course items were not surfaced well, missing times were not consistently queried, and two deliverables with the same date were combined.
- Open PR [#139](https://github.com/Shreyas191/OSPSD-Team-3/pull/139) reports that the end-to-end S1 evaluation moved from 0/5 to 5/5 on its five labeled syllabus cases after prompt/tool guidance changes. It remains an open PR in the reviewed snapshot, so treat that result as evaluation evidence awaiting merge, not as a released guarantee. Open PR [#140](https://github.com/Shreyas191/OSPSD-Team-3/pull/140) adds a bounded retry for empty model replies.
- Core proposal execution, the agent loop, Google sign-in, per-user provider connections, and launch-readiness planning have merged. The interface’s conversation/proposal flow is in open PR [#131](https://github.com/Shreyas191/OSPSD-Team-3/pull/131). The security and adversarial evaluation suites are in open PRs [#134](https://github.com/Shreyas191/OSPSD-Team-3/pull/134) and [#138](https://github.com/Shreyas191/OSPSD-Team-3/pull/138). Launch readiness therefore depends on merging, deploying, and verifying these pieces plus the remaining drills and load test.
- The readiness record expects a staged rollout: Team 3 on Nov 30, two Team 5 users on Dec 1, then class and course staff Dec 2–6. Its proposed capacity promise is 20 simultaneous users. These dates and capacity are plans, not proof that the drills have passed.

### What should be measured across the whole launch?

Use the existing agent-run and proposal-execution telemetry to report task completion and stop reasons, full-turn latency, errors, and completed/failed/uncertain changes. For each scenario, also collect user-reported usefulness and whether the student needed coaching. Keep denominator counts, model version, and scenario version with the report. File each actionable issue from a user session and record whether it was fixed, deferred, or rejected before Milestone 3.

Safety is a release gate, not an average: no writes without approval, no cross-user data access, and no duplicate external changes after recovery. If an execution outcome is uncertain, the system must show that uncertainty and have the student reconcile it; it must not describe the change as completed without evidence.

### Which work is out of scope for this launch?

- Automatically guessing flexible, negotiable, missing, or conflicting deadlines.
- Automatically writing or updating provider records without the student’s approval.
- Reading personal commitments outside coursework imported into the product or automatically rearranging a student’s full calendar.
- Promising accurate workload estimates, motivation support, or a complete study plan.
- Treating automatic revised-syllabus comparison, effort estimates, or project breakpoints as shipped until the team verifies them in the release.

## Proposed owners

These names and responsibilities are inferred from the team roster and the HW3 work visible in GitHub. They are proposed working owners, not a claim that GitHub currently assigns every item to them; the team should confirm them in its tracker.

| Work area | Proposed owner | Basis in repository work |
|---|---|---|
| Customer evidence, scenario validation, and user-facing flow | **Ashik John** | Authored the A1 assumption-test work (#118), launch-readiness record (#117), and interface slices (#121–#131). |
| Agent/API behavior, provider integrations, approval policy, and security/evaluation evidence | **Shreyas Kaldate** | Authored the proposal/execution and agent/authentication/provider-connection work (#116, #124–#127), plus the open S1, security, and adversarial evaluation PRs (#132, #134, #138–#140). |
| Product brief and course-document/storage workflow | **Zesan Rahman** | Team 3 owns the Document Storage vertical; Zesan’s earlier repository work includes the storage Create operations (issue #10). The student interviews and product direction were supplied for this brief. |

**Before submission:** use Course Autopilot consistently in the product brief and release; link the interview notes and A1 results; confirm the owners in the tracker; and revise the scenario promises to match the release that actually passes the launch gates.

## Source links

- [HW3 assignment](https://docs.google.com/document/d/195B0232aaSJxUMrisQPz5tAJHFj4yEOWiC5v1kMdov0)
- [Current OSPSD Product Brief draft](https://docs.google.com/document/d/1heYeUlBKlj4XcD5Qa5Yf4nnoRf5bSN8NBAvyBSf9LVc/edit)
- [Interview notes](interviews.md)
- [Team 3 repository](https://github.com/Shreyas191/OSPSD-Team-3)
- [Launch readiness record](https://github.com/Shreyas191/OSPSD-Team-3/blob/hw2/docs/readiness.md)
- [Assumption test results](https://github.com/Shreyas191/OSPSD-Team-3/blob/hw2/docs/assumption-tests.md)
- [Current S1 interface PR](https://github.com/Shreyas191/OSPSD-Team-3/pull/131)
