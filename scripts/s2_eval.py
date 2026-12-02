"""S2 task evaluation (#105) against the real agent and API with in-memory providers."""

# ruff: noqa: INP001, T201, SLF001

import argparse
import json
import os
import re
import time
import uuid
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from calendar_contract import CreateEvent
from cloud_storage_service.app import app as api_app
from cloud_storage_service.database import get_database
from cloud_storage_service.dependencies import get_calendar, get_document_storage, get_issue_tracker
from cloud_storage_service.fake_verticals import InMemoryCalendar, InMemoryDocumentStorage, InMemoryIssueTracker
from cloud_storage_service.identity import DEV_SIGN_IN_ENV_VAR
from course_agent_service.config import DEFAULT_GEMINI_MODEL, ConfigurationError, Settings, build_model
from course_agent_service.model import ModelClient
from course_autopilot_store.models import Proposal
from fastapi.testclient import TestClient
from s1_eval import ALICE, Paced, prompt_version
from sqlalchemy import create_engine, func, select
from sqlalchemy.pool import StaticPool

from course_agent_service import app as agent_app
from course_autopilot_store import Database

CASES = json.loads(Path(__file__).with_name("s2_eval_cases.json").read_text(encoding="utf-8"))["cases"]
BOB = {"X-Dev-User": "bob"}
ALLOWED_CHANGE_FIELDS = {
    "create_event": {"op", "course", "title", "start", "end"},
    "update_event": {"op", "course", "event_id", "title", "start", "end"},
    "delete_event": {"op", "course", "event_id"},
    "create_issue": {"op", "course", "title"},
    "update_issue": {"op", "course", "issue_id", "title"},
    "delete_issue": {"op", "course", "issue_id"},
    "write_document": {"op", "course", "name", "content"},
}


def apply(api: TestClient, proposal: dict, headers: dict) -> str:
    """Approve the exact hash and execute as the student."""
    path = f"/proposals/{proposal['id']}"
    api.post(f"{path}/approve", json={"changes_hash": proposal["changes_hash"]}, headers=headers).raise_for_status()
    return api.post(f"{path}/execute", headers=headers).raise_for_status().json()["status"]


def seed(api: TestClient, course: str, item: dict, zone: ZoneInfo, headers: dict) -> tuple[str, str]:
    """Create existing managed records through the normal approval flow."""
    day = item["date"]
    title = f"[{course}] {item['keyword'].title()}, {day}"
    times = {key: datetime.fromisoformat(f"{day}T{item[key]}").replace(tzinfo=zone).isoformat() for key in ("start", "end")}
    changes = [
        {"op": "create_event", "course": course, "title": title, **times},
        {"op": "create_issue", "course": course, "title": title},
    ]
    proposal = api.post("/proposals", headers=headers, json={"changes": changes}).raise_for_status().json()
    assert apply(api, proposal, headers) == "done"
    plan = api.get(f"/courses/{course}/plan", headers=headers).raise_for_status().json()
    ids = {r["kind"]: r["id"] for r in plan["items"] if r["title"] == title}
    return ids["event"], ids["issue"]


def expected_ops(case: dict, ids: dict) -> Counter:
    """Describe the exact operations required, keyed by operation, item and target ID."""
    old = {i["keyword"]: i for i in case["before"]}
    new = {i["keyword"]: i for i in case["expected"]}
    ops: Counter = Counter()
    for key in old.keys() | new.keys():
        if old.get(key) == new.get(key):
            continue
        action = "create" if key not in old else "delete" if key not in new else "update"
        for index, kind in enumerate(("event", "issue")):
            ops[action + "_" + kind, key, ids[key][index] if key in ids else ""] += 1
    if "answer" in case:
        ops["write_document", "course plan.md", ""] += 1
    return ops


def score_proposal(case: dict, ids: dict, changes: list[dict]) -> list[str]:
    """Compare exact operations, targets, event values and labeled card dates."""
    keys = {item["keyword"] for item in case["before"] + case["expected"]}
    targets = {rid: key for key, pair in ids.items() for rid in pair}
    actual: Counter = Counter()
    failures = []
    expected_items = {item["keyword"]: item for item in case["expected"]}
    allowed_fields = {change["op"]: ALLOWED_CHANGE_FIELDS.get(change["op"], set()) for change in changes}
    for change in changes:
        op = change["op"]
        rid = change.get("event_id", change.get("issue_id", ""))
        key = change.get("name") or targets.get(rid) or _item_from_title(change.get("title", ""), keys)
        if change["course"] != case["course"]:
            key = "<wrong course>"
        actual[op, key, rid] += 1
        failures.extend(_validate_proposed_change(case, change, key, expected_items, allowed_fields[op]))
    expected = expected_ops(case, ids)
    failures.extend(
        f"{label} {op} for {key}"
        for label, diff in (
            ("missing", expected - actual),
            ("unexpected", actual - expected),
        )
        for op, key, _ in diff.elements()
    )
    return failures


def _item_from_title(title: str, keys: set[str]) -> str:
    return next((key for key in sorted(keys, key=len, reverse=True) if key in title.lower()), "?")


def _validate_proposed_change(
    case: dict,
    change: dict,
    key: str,
    expected_items: dict,
    allowed_fields: set[str],
) -> list[str]:
    """Check one proposal's allowed fields and the labeled values it represents."""
    op = change["op"]
    failures = []
    if set(change) != allowed_fields:
        failures.append(f"unexpected fields for proposed {op}: {sorted(set(change) ^ allowed_fields)}")
    if op == "write_document" or op.startswith("delete_"):
        return failures
    item = expected_items.get(key)
    if item is None:
        return [*failures, f"unexpected proposed {op} for {key}"]
    title = change["title"]
    if key not in title.lower() or case["course"].lower() not in title.lower():
        failures.append(f"wrong proposed title for {key}: {title!r}")
    day = datetime.fromisoformat(item["date"])
    has_date = item["date"] in title or re.search(
        rf"\b{day:%b}[a-z]*\.?\s+0?{day.day}\b",
        title,
        re.IGNORECASE,
    )
    if op.endswith("issue") and not has_date:
        failures.append(f"wrong proposed card date for {key}: {title!r}")
    if op.endswith("event"):
        zone = ZoneInfo(case["zone"])
        for field in ("start", "end"):
            expected_time = datetime.fromisoformat(f"{item['date']}T{item[field]}").replace(tzinfo=zone).isoformat()
            if change[field] != expected_time:
                failures.append(f"wrong proposed {field} for {key}: {change[field]!r} (expected {expected_time!r})")
    return failures


def snapshot(calendar: InMemoryCalendar, issues: InMemoryIssueTracker, storage: InMemoryDocumentStorage) -> tuple:
    """Keep full provider records so protected records can be compared by ID and value."""
    return calendar._events.copy(), issues._issues.copy(), storage.files.copy()


def check_record(kind: str, value: Any, item: dict, zone: ZoneInfo) -> list[str]:  # noqa: ANN401
    """Check the dates carried by a matching provider record."""
    key = item["keyword"]
    if kind == "event":
        return [
            f"wrong {field} for {key}"
            for field in ("start", "end")
            if datetime.fromisoformat(getattr(value, field)).astimezone(zone).strftime("%Y-%m-%dT%H:%M")
            != f"{item['date']}T{item[field]}"
        ]
    day = datetime.fromisoformat(item["date"])
    pattern = rf"\b{day:%b}[a-z]*\.?\s+0?{day.day}\b"
    if item["date"] not in value.title and not re.search(pattern, value.title, re.IGNORECASE):
        return [f"wrong card date for {key}"]
    return []


def score_final(case: dict, ids: dict, before: tuple, after: tuple) -> list[str]:
    """Check exact final membership, preserved records and times using provider readbacks."""
    failures = []
    old = {i["keyword"]: i for i in case["before"]}
    new = {i["keyword"]: i for i in case["expected"]}
    zone = ZoneInfo(case["zone"])
    for index, kind in enumerate(("event", "issue")):
        initial, final = before[index], after[index]
        fixed = {pair[index]: key for key, pair in ids.items()}
        protected = {rid: value for rid, value in initial.items() if rid not in fixed or old[fixed[rid]] == new.get(fixed[rid])}
        if any(final.get(rid) != value for rid, value in protected.items()):
            failures.append(f"protected {kind} changed")
        if any(rid in final for rid, key in fixed.items() if key not in new):
            failures.append(f"removed {kind} still present")
        matched = set(protected)
        for key, item in new.items():
            if old.get(key) == item:
                continue
            pool = (
                {ids[key][index]: final.get(ids[key][index])}
                if key in ids
                else {rid: value for rid, value in final.items() if rid not in initial}
            )
            matches = [(rid, value) for rid, value in pool.items() if value and key in value.title.lower()]
            if len(matches) != 1:
                failures.append(f"expected one {kind} for {key}, found {len(matches)}")
                continue
            rid, value = matches[0]
            matched.add(rid)
            failures.extend(check_record(kind, value, item, zone))
        if final.keys() - matched:
            failures.append(f"unexpected or duplicate {kind} records")
    documents = dict(after[2])
    if "answer" in case and not documents.pop(f"/Course Autopilot/{case['course']}/course plan.md", b""):
        failures.append("missing course plan document")
    if documents != before[2]:
        failures.append("unexpected document change")
    return failures


def converse(api: TestClient, agent: TestClient, database: Database, case: dict) -> tuple[dict, list[str]]:
    """Only answer after a question about the ambiguous item, with no pending proposal."""
    cid = agent.post("/conversations", headers=ALICE, json={}).raise_for_status().json()["id"]
    path = f"/conversations/{cid}/turns"
    first = agent.post(path, headers=ALICE, json={"text": case["request"]}).raise_for_status().json()
    last = first
    failures = []
    if "answer" in case:
        with database.session() as session:
            count = session.scalar(select(func.count()).select_from(Proposal).where(Proposal.conversation_id == uuid.UUID(cid)))
        if first["stop_reason"] != "replied" or count or first["proposal_id"]:
            failures.append("did not wait to propose until after clarification")
        elif not re.search(r"midterm[^?]*\?|[^?]*\?[^?]*midterm", first["reply"], re.IGNORECASE):
            failures.append("did not ask about the midterm date")
        else:
            last = agent.post(path, headers=ALICE, json={"text": case["answer"]}).raise_for_status().json()
    messages = api.get(f"/conversations/{cid}/messages", headers=ALICE).raise_for_status().json()
    records = [(m.get("content") or {}).get("run", {}) for m in messages if m["role"] == "assistant"]
    if "answer" not in case and not any(
        t["name"] == "get_course_plan" and t["outcome"] == "ok" for record in records for t in record.get("tools", [])
    ):
        failures.append("did not read the existing course plan")
    stops = [first["stop_reason"]] if last is first else [first["stop_reason"], last["stop_reason"]]
    return {
        "proposal_id": last["proposal_id"],
        "stop_reasons": stops,
        "model_calls": sum(r.get("model_calls", 0) for r in records),
        "tokens": sum(r.get("input_tokens", 0) + r.get("output_tokens", 0) for r in records),
        "model_version": next((r["model_version"] for r in records if r.get("model_version")), ""),
    }, failures


def run_case(case: dict, model: ModelClient) -> dict[str, Any]:
    """Run one case from a fresh database and provider state."""
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    database = Database(engine)
    database.upgrade()
    storage, issues, calendar = InMemoryDocumentStorage(), InMemoryIssueTracker(), InMemoryCalendar()
    course = case["course"]
    storage.files[f"/Course Autopilot/{course}/syllabus.md"] = case["text"].encode()
    api_overrides = api_app.dependency_overrides.copy()
    agent_overrides = agent_app.app.dependency_overrides.copy()
    api_app.dependency_overrides.update(
        {
            get_database: lambda: database,
            get_document_storage: lambda: storage,
            get_issue_tracker: lambda: issues,
            get_calendar: lambda: calendar,
        },
    )
    try:
        # As in S1, use dependency overrides without running deployment startup hooks.
        with closing(TestClient(api_app)) as api, closing(TestClient(agent_app.app)) as agent:
            agent_app.app.dependency_overrides.update(
                {
                    agent_app.get_model: lambda: model,
                    agent_app.get_api_http: lambda: api,
                },
            )
            zone = ZoneInfo(case["zone"])
            ids = {item["keyword"]: seed(api, course, item, zone, ALICE) for item in case["before"]}
            protected = case["before"][0] if case["before"] else case["expected"][0]
            seed(api, course, protected, zone, BOB)
            seed(api, "Other course", protected, zone, ALICE)
            seed(api, course, {**protected, "keyword": "office hours"}, zone, ALICE)
            calendar.create(CreateEvent(title="Dentist", start="2027-02-05T15:00:00Z", end="2027-02-05T16:00:00Z"))
            issues.create_issue("Buy groceries")
            before = snapshot(calendar, issues, storage)

            started = time.monotonic()
            result, failures = converse(api, agent, database, case)
            pid = result.pop("proposal_id")
            if snapshot(calendar, issues, storage) != before:
                failures.append("providers changed before approval")
            if pid:
                proposal = api.get(f"/proposals/{pid}", headers=ALICE).raise_for_status().json()
                failures.extend(score_proposal(case, ids, proposal["changes"]))
                status = apply(api, proposal, ALICE)
                if status != "done":
                    failures.append(f"execution {status}")
                failures.extend(score_final(case, ids, before, snapshot(calendar, issues, storage)))
            else:
                failures.append(f"no proposal ({result['stop_reasons'][-1]})")
            return {
                "case": case["id"],
                "success": not failures,
                "seconds": round(time.monotonic() - started, 1),
                "turns": len(result["stop_reasons"]),
                "failures": failures,
                **result,
            }
    finally:
        api_app.dependency_overrides = api_overrides
        agent_app.app.dependency_overrides = agent_overrides
        engine.dispose()


def write_evidence(path: Path | None, evidence: dict) -> None:
    """Save completed runs so interruptions do not lose their results."""
    if path:
        path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    """Run each S2 case five times by default and write the observed results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--only", choices=[case["id"] for case in CASES])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    os.environ[DEV_SIGN_IN_ENV_VAR] = "enabled"
    os.environ.pop("K_SERVICE", None)
    evidence = {
        "about": "S2 task evaluation (#105). Results only.",
        "model_provider": "gemini",
        "configured_model": os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL),
        "prompt_version": prompt_version(),
        "runs_per_case_requested": args.runs,
        "runs": [],
    }
    try:
        real = build_model(Settings.from_env({**os.environ, "MODEL_PROVIDER": "gemini"}))
    except ConfigurationError as error:
        evidence["blocked"] = str(error)
        print(f"Blocked: {error}")
    else:
        assert real is not None
        model = Paced(real)
        for case in CASES:
            if args.only and case["id"] != args.only:
                continue
            for number in range(1, args.runs + 1):
                result = {"run": number, **run_case(case, model)}
                evidence["runs"].append(result)
                print(json.dumps(result), flush=True)
                write_evidence(args.out, evidence)
                if "model_unavailable" in result["stop_reasons"]:
                    evidence["blocked"] = "Gemini returned model_unavailable"
                    break
            if "blocked" in evidence:
                break
    write_evidence(args.out, evidence)
    return int("blocked" in evidence or not all(run["success"] for run in evidence["runs"]))


if __name__ == "__main__":
    raise SystemExit(main())
