# Product Brief: Course Autopilot

HW3 Milestone 2, Level 1 (#83). The team wrote this brief in Google Docs before Milestone 2 ("OSPSD Product Brief"); this page carries it into the repository, with the parts the handout asks for that it was missing: the format, the product's name, one concrete problem story, a launch-week outcome per scenario, the status of each open question, and the tracker link. How the product is built is in [DESIGN.md](https://github.com/Shreyas191/OSPSD-Team-3/blob/hw2/DESIGN.md#hw3-milestone-2-course-autopilot).

**Format: a short product requirements document** (about four pages). The product has several requirements that depend on each other (never guess a date, never write without approval, all three verticals in one change set), and a requirements page states each one explicitly, next to the metric that checks it. It is also a form a reader on another team can take in quickly.

**Tracker:** [Team 3 project board](https://github.com/users/Shreyas191/projects/2), with the Milestone 2 issues.

## Problem

Students collect coursework details from syllabi, instructor documents, course sites and their own notes, then re-enter the deadlines into a calendar or to-do list. Keeping every date visible takes effort when several courses have work due at once, and unclear or badly formatted instructions make it harder to know what belongs on the plan.

**An illustrative case,** built from two real syllabi. A student takes several courses. One of them, CS-GY 6923 Machine Learning (Fall 2026), alone has **13 deadlines** in a schedule table: the numbering starts at Assignment 2, the dates have no year, and two items are due on the same day, Dec 1. Another course's syllabus gives "8 homeworks, multiple due dates" and names none. To get all of this into a calendar, the student copies every date by hand, one course at a time, and has to notice which items have no date at all. When two deadlines from different courses land in the same week, the only warning is whatever they remembered to type. (The two syllabi are among the five courses of [assumption test A1](assumption-tests.md), and come from different terms; the student is made up.) One student we spoke with described the same problem: "a bunch of assignments from different classes due at the same time".

**What Course Autopilot changes:** the plan is made from the course documents, not from what the student re-typed. The student puts a syllabus in their course's Dropbox folder; the agent proposes every deadline it can find as a calendar event and a card, plus a course reference document, each to approve; dates the documents don't state are asked about, never guessed.

## User

**For:** a university student taking several courses, who receives assignments and deadlines in syllabi or course documents and wants a dependable overview across classes. This includes students who already use a calendar, to-do list or notes but find keeping them up to date tedious, and students whose course information is hard to extract.

**Not for:**
- work with vague specifications, or flexible or negotiable deadlines, or instructions that need a person to infer what the professor meant: a date that was never set can't be checked, and a guessed one can make a student miss work;
- procrastination, motivation or personal scheduling outside coursework: the product only knows the courses it was given;
- instructors, research and open-ended projects: they have no published, fixed deadlines.

## Evidence

Three exploratory conversations with students showed different planning habits and different feelings about automation:

- **One student** uses Google Calendar and syllabi, and said "a bunch of assignments from different classes due at the same time" makes it hard to keep track. Lists and planners were often too complicated, and automation sounded useful only if they stayed in control.
- **A second student** enters deadlines and project breakpoints in Google Calendar and gets overwhelmed around exams and big club events, but said manual entry helps: "Having to make the calendar assignments is part of what helps me remember it." This is why review and choosing what to add are central, rather than adding every item found.
- **A third student** keeps a synced notepad and is slowed by "professors posting work in a [bad] format or just being unclear about details". They thought an automatic planner could help, while noting that similar programs may already exist.

**What we heard:** deadline overload, inconsistent course materials, and a preference for simple tools. **What we observed:** current tools work for some students, so the product has to fit around existing habits. **What we assume:** reducing re-entry helps if students can inspect, edit and approve each proposed change. Assumption test A2 (#86) checks that last point.

**Is this only our team's problem?** The three students named the same problems, so it isn't only ours. But three conversations are directional, not evidence that most students want automation.

**Notes:** the interview notes, each separating what the person said, what we observed and what we assume, are to be linked here (#84). *Open: the link, and whether all three people are outside the team.*

## Key scenarios

**S1. Set up a course (all three verticals).** The student signs in, connects Dropbox, Trello and Google Calendar, and puts the syllabus in the course's Dropbox folder. They ask the assistant to set up the course. The agent reads the documents, asks about anything it can't date (for example, which time an exam starts), and proposes one change set: an event per deadline in their calendar, a card per assignment on their Trello list, and a course reference document in their Dropbox. The student reviews each change, unchecks any they don't want, and approves; only then does the API service make the changes, and it reports each one's outcome. **Status:** built, except showing each item's source, editing a change and effort estimates (see [Scope](#scope)). The [S1 task evaluation](s1-evaluation.md) went from 0 of 5 to 5 of 5 runs correct with the real model, and a run on `test` through the interface passed on Dec 1 (#95).

**S2. An unclear or revised syllabus.** The student uploads a new version, or asks about an item with an unclear date. The agent points to the source text, says what is missing or changed, and asks. It doesn't guess a deadline or overwrite existing entries. Once the student confirms, it proposes the matching updates to the calendar, board and document, for approval. **Status:** #105.

**S3. Review the upcoming coursework.** The student asks for a summary of the imported deadlines over a period. The agent groups them, points out weeks where several pile up, and suggests a manageable next step. The student chooses whether to add any suggested milestones. It works only from the coursework imported into the product, and never claims to know the student's other commitments. **Status:** #106.

## Scope

**Must** (status on Dec 1, launch eve)
- Read a syllabus and selected course documents: PDFs with a text layer, Markdown and plain text in the first version (from assumption test A1). **Built.**
- Extract assignments and explicit dates. **Built.** Show where each proposed item came from (source text or link). **Not built yet:** a proposal carries no source today.
- Flag missing, conflicting or ambiguous dates for the student to clarify instead of inventing an answer. **Built** as the assistant asking; no date was guessed in A1 or the S1 evaluation.
- Let the student review, select or reject proposed changes before any external write. **Built:** each change can be unchecked, and the rest is reviewed again. Editing a change **isn't built yet.**
- Create approved tasks, calendar entries and a course reference document through the shared service contracts. **Built.**
- Label effort estimates as estimates, and let students change them. **Not built yet:** the product makes no estimates today.

**Should**
- Compare a revised syllabus with the existing course plan and show the proposed changes (S2).
- Suggest project breakpoints and a simple upcoming-work summary, including weeks where deadlines pile up (S3).
- Import one course at a time, so setup isn't an overwhelming bulk action.

**Won't**
- **Guess flexible, negotiable or unclear deadlines.** A wrong date can make a student miss work, and the source may not say enough to decide.
- **Add or change tracker items, calendar events or stored documents without approval.** Students need control, and for some, entering a deadline is how they remember it.
- **Replace a student's calendar, notes app or planning routine.** Current tools work for some students; the product reduces re-entry and gives an overview across courses.
- **Promise accurate effort estimates, or rearrange a student's personal schedule.** Workload and availability depend on information the product doesn't have.

## Success metrics

The clearest outcome for an agent is the **share of setups the student approves**, read from the database at the end of launch week (Dec 2–6) with these rules, fixed before launch data starts:

- **Students only.** Leave out the team's own accounts and the smoke and test users, on every environment.
- **Count conversations, not proposals.** Unchecking a change rejects that proposal and makes a new one in the same conversation, and since #151 a removal starts unchecked. Counting proposals would make "dropped one item, approved the rest" 1 of 2. So the rate is: conversations with at least one row in `approvals` ÷ conversations with at least one proposal.
- **Which scenario.** `proposals` has no scenario column, so it's decided from the changes: a conversation whose proposals only create records, in a course that had no records before, is S1; one that updates or deletes records, or adds to a course that already had them, is S2.

Targets are *proposed*, for the team to confirm; with 30–40 expected users ([readiness record](readiness.md)) they are a first reading, not a statistic.

| Scenario | Launch-week outcome | Proposed target | Guardrails (must never break) |
|---|---|---|---|
| S1 set up a course | Share of S1 conversations approved; and share of explicit dates correct on the labeled syllabi | ≥ 70% approved; ≥ 95% of explicit dates correct (A1: 48 of 48, 16 dates run three times; S1 evaluation: 5 of 5 runs) | No external write before approval. An unclear date is asked about, never filled in. *Target once built:* every proposed item traces to a document. |
| S2 unclear or revised syllabus | Share of S2 conversations approved; every deliberately ambiguous or changed deadline in the S2 cases flagged | ≥ 70% approved; all flagged | No guessed date. No overwrite of an existing entry before approval. *Target once built:* the student can see the source text. |
| S3 upcoming-work review | Share of students who rate the summary accurate and useful; how often suggested breakpoints are edited or rejected | Reported, no target yet (new feature) | Estimates labeled and editable. Never implies knowledge of commitments outside the imported courses. |

Across all three, we also track task completion, errors, time per setup and the model calls it took (the agent's [dashboard](dashboard.md) and the [S1 evaluation](s1-evaluation.md) record these).

## Assumptions and risks

Ranked by the damage a wrong assumption would do:

1. **Highest: extracted dates or details may be wrong or incomplete.** A wrong calendar deadline could make a student miss work. *Mitigation:* show the source for every proposal (not built yet), flag uncertainty, require approval, and test against hand-labeled syllabi before launch. *Tested:* [assumption test A1](assumption-tests.md) (#85) got 48 of 48 explicit dates right (16 dates, three runs each), guessed none of the unclear ones, and flagged 46 of 48 unclear items. *Decision:* keep model extraction with "ask, don't guess". Code requires every proposed event to have a start and end time. The term check A1 recommended (warn when the documents are from an earlier term) **isn't built yet.**
2. **High: students may find bulk automation overwhelming, or prefer manual entry because it helps them remember.** *Mitigation:* one course at a time, every change reviewable and uncheckable. *Test:* A2 (#86), not run yet.
3. **Medium: effort estimates may be wrong** and create false confidence or stress. *Mitigation, once estimates are built:* labeled as rough, editable, ignorable.
4. **Medium: course documents use inconsistent layouts or omit details.** *Mitigation:* supported formats are stated (PDFs with a text layer, Markdown and plain text), representative documents are tested, and missing details go to a "needs clarification" question.
5. **Medium: the shared contracts or other teams' implementations may not support a needed operation.** *Mitigation:* each operation checked against the tagged contracts early; Team 4's per-user Trello credentials arrived in `v1.1.0` (Nov 26).
6. **Lower but real: students may already have a workflow that works, or similar products may meet their needs.** *Mitigation:* position the product as a source-linked, editable course plan across the tools they already use, and measure in launch week whether it's worth adopting.

## Open questions

| # | Question | Owner | Date | Status |
|---|---|---|---|---|
| 1 | Which file types and layouts does the first version read, and how is an unsupported file explained? | John | Nov 26 | **Built this way** (DESIGN.md Q5 still lists it as proposed): PDFs with a text layer, Markdown and plain text. Anything else is refused with what's supported, and a scanned PDF with "Can't read this file: it has no text layer (a scanned PDF?) or is damaged" (A1; DESIGN.md Q5) |
| 2 | Default to one reviewable proposal per course, or also an "add all explicit deadlines" action? | *to name* | Nov 26 | One proposal per course is built; a bulk action isn't planned |
| 3 | What shows a deadline is explicit, and what happens when two course documents conflict? | *to name* | Nov 26 | Explicit = a calendar date in the documents (A1). Conflicts: S2 (#105) |
| 4 | Which tracker, calendar and storage operations do the pinned contracts support, including updating and removing entries? | Shreyas | Nov 26 | **Resolved:** proposals can create, update and delete events and cards through the contracts |
| 5 | How do students give or correct effort estimates, and where do estimates live? | *to name* | Nov 27 | Proposed: our database, shown in the reference document (DESIGN.md Q6) |
| 6 | Are generated project breakpoints useful, and are they optional or in the first release? | Zesan | Nov 27 | S3 (#106) |
| 7 | Link the interview notes, and talk to more students with different planning habits before treating the findings as representative. | *to name* | Nov 28 | #84 |
