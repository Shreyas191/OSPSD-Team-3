"""How a proposal's changes and outcomes read on the page, in the student's terms.

Pure functions, no I/O: the page shows exactly the content the API stored, so what the
student approves is what they read (DESIGN.md, P2). Every value is shown as text and escaped
by the template; nothing here produces markup.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import quote

from course_web.backend import Outcome, Plan

ACTIONS = {
    "create_event": "Add a calendar event",
    "update_event": "Change a calendar event",
    "delete_event": "Remove a calendar event",
    "create_issue": "Add a Trello card",
    "update_issue": "Rename a Trello card",
    "delete_issue": "Remove a Trello card",
    "write_document": "Write a document in your Dropbox",
}

# A created event or card is recorded as ours only with its ID (the API reads it back).
CREATES_A_RECORD = {"create_event", "create_issue"}

# Changes to a record that already exists: its kind in the course plan, and its ID's field.
TARGETS = {
    "update_event": ("event", "event_id"),
    "delete_event": ("event", "event_id"),
    "update_issue": ("issue", "issue_id"),
    "delete_issue": ("issue", "issue_id"),
}
REMOVALS = {"delete_event", "delete_issue"}
EVENT_WRITES = {"create_event", "update_event"}

# Where a done change can be checked (#182). The calendar contract and Trello's don't give a
# record's own link, so an event links to its day in Google Calendar, and a document to its
# course folder: the Dropbox app people connect to keeps its files in Apps/Course Autopilot,
# and the API keeps courses in its "Course Autopilot" folder there.
CALENDAR_DAY = "https://calendar.google.com/calendar/r/day/{year}/{month}/{day}"
DROPBOX_COURSE = "https://www.dropbox.com/home/Apps/Course%20Autopilot/Course%20Autopilot/{course}"

NOT_IN_PLAN = "We couldn't find it among the events and cards we added for this course."
NOT_LOOKED_UP = "We couldn't look up its name right now. Reload this page to try again."

OUTCOMES = {
    "completed": "Done",
    "failed": "Failed",
    "uncertain": "Not sure it happened",
    "started": "In progress",
}

# What the whole proposal's status means for the person, and what they can do next.
STATUSES = {
    "pending": "Waiting for your approval. Nothing has been changed yet.",
    "approved": "Approved. The changes haven't been made yet.",
    "rejected": "You rejected these changes. Nothing was changed.",
    "executing": "The changes are being made. Reload this page in a moment. If it still says "
    "this after a few minutes, the run stopped: run them again, and changes already made "
    "aren't repeated.",
    "failed": "Some changes weren't made. Nothing is undone: changes marked Done stay.",
    "done": "All changes are made.",
}


@dataclass(frozen=True)
class ChangeView:
    """One change as the page shows it."""

    index: int
    action: str
    course: str
    title: str
    when: str
    document: str
    content: str
    record_id: str
    creates_record: bool
    removes: bool
    target: str  # what the changed or removed record is called now, if it was looked up
    target_when: str
    target_note: str  # why there's no name to show
    outcome: str
    outcome_status: str
    detail: str
    link: str  # where to check a done change, or ""
    link_label: str


def when(start: str, end: str) -> str:
    """Return an event's time range, in the time zone the change states.

    For example ``Thu Dec 3, 2026, 11:00 PM to 11:59 PM (UTC-05:00)``. A value that isn't a
    time is shown as written, so the page never hides what was proposed.
    """
    try:
        first, last = datetime.fromisoformat(start), datetime.fromisoformat(end)
    except ValueError:
        return f"{start} to {end}"
    if first.tzinfo and last.tzinfo:
        # The API keeps each time's own offset; show both in the start's, which is the label.
        last = last.astimezone(first.tzinfo)
    offset = first.strftime("%z")
    zone = f"UTC{offset[:3]}:{offset[3:]}" if offset else ""
    day = f"{first:%a %b} {first.day}, {first.year}"
    start_time = f"{first.hour % 12 or 12}:{first:%M %p}"
    end_time = f"{last.hour % 12 or 12}:{last:%M %p}"
    if last.date() != first.date():
        end_time = f"{last:%a %b} {last.day}, {end_time}"
    return (
        f"{day}, {start_time} to {end_time} ({zone})"
        if zone
        else f"{day}, {start_time} to {end_time}"
    )


def check_link(change: dict[str, Any], status: str) -> tuple[str, str]:
    """Return a link to check a done change in the provider, and its label, or two blanks."""
    op = str(change.get("op", ""))
    if status != "completed":
        return "", ""
    if op in EVENT_WRITES:
        try:
            start = datetime.fromisoformat(str(change.get("start", "")))
        except ValueError:
            return "", ""
        url = CALENDAR_DAY.format(year=start.year, month=start.month, day=start.day)
        return url, "Open that day in Google Calendar"
    if op == "write_document":
        course = quote(str(change.get("course", "")), safe="")
        return DROPBOX_COURSE.format(course=course), "Open the course folder in Dropbox"
    return "", ""


def courses_to_look_up(changes: list[dict[str, Any]]) -> list[str]:
    """Return the courses whose records these changes would change or remove."""
    return sorted({str(c.get("course", "")) for c in changes if c.get("op") in TARGETS})


def _target(
    change: dict[str, Any],
    plans: Mapping[str, Plan | None] | None,
) -> tuple[str, str, str]:
    """Return the existing record's title and time now, or why they can't be shown."""
    op = str(change.get("op", ""))
    if plans is None or op not in TARGETS:
        return "", "", ""
    plan = plans.get(str(change.get("course", "")))
    if plan is None:
        return "", "", NOT_LOOKED_UP
    kind, id_field = TARGETS[op]
    record = plan.get((kind, str(change.get(id_field, ""))))
    if record is None:
        return "", "", NOT_IN_PLAN
    if not record.available or not record.title:
        return "", "", NOT_LOOKED_UP
    time = when(record.start, record.end) if record.start and record.end else ""
    return record.title, time, ""


def change_views(
    changes: list[dict[str, Any]],
    outcomes: dict[int, Outcome],
    plans: Mapping[str, Plan | None] | None = None,
) -> list[ChangeView]:
    """Return each change with what happened to it so far.

    ``plans`` holds each course's records, or None for a course that couldn't be looked up, to
    name what a change would change or remove. Without ``plans``, only its ID is shown.
    """
    views = []
    for index, change in enumerate(changes):
        op = str(change.get("op", ""))
        outcome = outcomes.get(index)
        target, target_when, target_note = _target(change, plans)
        is_event = op in EVENT_WRITES
        link, link_label = check_link(change, outcome.status if outcome else "")
        views.append(
            ChangeView(
                index=index,
                action=ACTIONS.get(op, op),
                course=str(change.get("course", "")),
                title=str(change.get("title", "")),
                when=when(str(change["start"]), str(change["end"])) if is_event else "",
                document=str(change.get("name", "")) if op == "write_document" else "",
                content=str(change.get("content", "")) if op == "write_document" else "",
                record_id=str(change.get("event_id") or change.get("issue_id") or ""),
                creates_record=op in CREATES_A_RECORD,
                removes=op in REMOVALS,
                target=target,
                target_when=target_when,
                target_note=target_note,
                outcome=OUTCOMES.get(outcome.status, outcome.status) if outcome else "",
                outcome_status=outcome.status if outcome else "",
                detail=outcome.detail if outcome else "",
                link=link,
                link_label=link_label,
            ),
        )
    return views
