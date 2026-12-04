# Course Autopilot: turn course documents into a plan

**Press release and frequently asked questions (FAQ) · December 2, 2026**

Course Autopilot turns supported course documents into a plan students review before the app changes their Dropbox, Google Calendar, or Trello accounts.

## Problem

Students copy due dates and assignment details from syllabi into calendars and task trackers. Several classes can have work due at the same time. Some students value entering work themselves because the routine helps them remember it.

Course Autopilot prepares a course plan from documents in a student’s Dropbox. The student reviews and approves each proposed change before the app writes to Dropbox, Google Calendar, or Trello. The product organizes explicit coursework details. It does not manage personal commitments or promise to reduce procrastination.

## User

Course Autopilot targets students who want coursework beside their existing planning habits and will review proposed changes. They may use calendars, lists, synced notes, or course materials directly. The interviews do not show that every student wants automation.

## Evidence

Three exploratory conversations showed different needs. Interview 1 described overlapping deadlines and said automation “depends on how much control I have over it.” Interview 2 already entered almost every assignment in a calendar and said, “Having to make the calendar assignments is part of what helps me remember it.” Interview 3 used a synced notepad and described course materials as “bad format or just being unclear about details.” That student said their workaround had been fine.

The [discovery notes](discovery-notes.md) separate student statements, observations, and assumptions. Three conversations cannot establish broad demand or show that Course Autopilot outperforms existing tools.

## Key scenarios

### S1 — Set up a course from a syllabus

1. The student signs in and connects Dropbox, Google Calendar, and Trello. The student selects a Trello list and stores a supported syllabus in the Dropbox course folder.
2. The student asks Course Autopilot to set up the course. The assistant lists and reads Portable Document Format (PDF), Markdown, and plain-text files. It asks when a date or time is unclear.
3. The assistant shows a proposal: a list of proposed changes. It includes a calendar event and Trello card for each graded item, plus a Dropbox `course plan.md`. The application programming interface (API) stores the proposal without writing to student accounts.
4. The student reviews the proposal and approves or rejects it. The interface executes approved changes and shows each result. A proposal alone cannot execute changes.

This flow uses Dropbox, Trello, and Google Calendar. It does not promise a source link for every item.

### S3 — Review upcoming coursework

1. The signed-in student asks about upcoming coursework for one course.
2. The assistant reads that student’s saved plan. The plan contains events, cards, and documents created through proposals.
3. The assistant answers in the conversation. The product does not promise a dedicated dashboard, a fixed summary format, or coverage beyond the saved plan.

Student usefulness ratings remain uncollected.

### Security — Keep each student’s coursework private

1. A signed-in student tries to open another student’s course or plan, fetch or approve their proposal, or read their conversation.
2. The service hides records that belong to another student. Course and proposal requests return `not_found`; the service hides the conversation too. It denies unauthorized approval and execution without changing provider records.
3. The student can access their own documents, plan, conversation, and pending proposal. Their changes execute only after approval.

The [security tests](security-tests.md) cover both denial and own-account access.

## Scope

### Must

- Set up one course from supported documents in the student’s Dropbox. Propose calendar events, Trello cards, and a Dropbox course plan.
- Ask when an unclear or missing date or time prevents a valid event proposal. Do not guess.
- Show the exact proposed changes. Require approval before writing to student accounts. Scope reads, proposals, and approvals to the signed-in student.

### Should

- Measure during launch whether students can review proposals and outcomes without coaching.
- Let students ask about saved course plans in conversation. The assistant responds with free text; the product has no dedicated review interface.

### Won’t

- **Unverified syllabus revisions:** Scenario 2 (S2) evaluation covered a moved midterm, a new quiz, and a canceled quiz. The product does not promise safe handling beyond those cases.
- **Automatic writes or scheduling decisions:** students expressed different preferences about automation, so the product requires approval before writes.
- **Guessed dates:** the assistant does not guess flexible, missing, or conflicting deadlines. It asks the student when a date is unclear.
- **Personal planning promises:** the product does not manage every commitment, provide motivation support, or guarantee workload estimates. It sees only imported coursework.
- **Unsupported files:** the product reads PDF, Markdown, and plain-text files with a readable text layer. It may not read other formats or scanned documents.

### Later

- **Source links:** proposals do not promise a source link for every task or event.
- **Term checks:** the product does not promise to detect outdated or unstated course terms.
- **Proposal editing:** students can review, reject, and remove proposed entries. They cannot edit proposal fields in the current flow.

## Success metrics

For launch week, report each count with its denominator. Treat the thresholds as proposed targets and report results after measurement.

| Scenario | Launch-week outcome to measure | Rules that must never break |
|---|---|---|
| **S1** | Count setups started, proposals shown, approvals, executions, and setups completed without coaching. Compare dates with a set labeled by hand; proposed target: ≥95% correct. Assumption test A1’s 48/48 is test evidence, not a launch result. | No guessed dates, unapproved writes, access across student accounts, duplicate writes after retries, or changes to unrelated records. |
| **S3** | Count review attempts and check replies against the saved plan. Collect student usefulness ratings during launch. | No invented work or dates, claims about commitments outside the saved plan, or unauthorized access or writes. |
| **Security** | Verify that the service denies unauthorized access and allows access to the student’s own data. | No exposure of another student’s course, proposal, or conversation. No unauthorized changes to student accounts. Own data stays accessible. |

## Assumptions and risks

Ranked by damage if false:

1. **Deadline extraction and proposal execution.** A wrong date or unintended change can cause missed work. A1 scored 48/48 explicit dates without guesses, but it merged same-date deliverables and missed vague items and missing times. It tested five courses from one school using extraction alone. The separate S1 evaluation passed 5/5 labeled cases after prompt changes. Neither test measures student outcomes.
2. **Account isolation and approval controls.** A failure could expose coursework or allow unauthorized changes. The two-user security suite tests other-user courses, proposals, conversations, approvals, and own-data access. Keep these checks as release guardrails.
3. **Student support for review.** All three participants in assumption test A2 favored review or control before writes. The sample cannot predict broad demand. Track how often students remove proposed items during launch; see [assumption tests](assumption-tests.md).
4. **Student understanding of responses.** A1 found vague items and missing times that could produce incomplete proposals. The product does not provide source links for every item or promise term detection.

## Open questions / FAQ

| Question | Current answer | Owner and date |
|---|---|---|
| Which file types and course-document layouts will the first version support, and how will unsupported files be explained? | Text PDFs, Markdown, and plain text are supported; each read is capped at 20,000 characters. Upload screens list supported types. | John — 12/4/2026 |
| Which issue-tracker, calendar, and cloud-storage operations are available in the pinned shared contracts, including updating or removing previously approved entries? | After approval, the course workflow can create, update, and remove its own calendar events and Trello cards, and create or replace a Markdown course plan in Dropbox. | Shreyas — 12/4/2026 |
| Do students want to review proposed changes before the product writes them to their accounts? | Yes. In A2, all three students favored review or control; keep mandatory review with per-item deselection before writes. | Jing Qian — 12/4/2026 |
| How should the product handle a revised syllabus that changes or cancels existing coursework? | Compare it with the Course Autopilot plan: update changed graded items, add new ones, remove clearly canceled ones, and preserve unrelated records. Show the exact changes for approval before writing them. | Zesan Rahman — 12/4/2026 |

**References:** [discovery notes](discovery-notes.md) · [assumption tests](assumption-tests.md) · [tracker board](https://github.com/users/Shreyas191/projects/2)
