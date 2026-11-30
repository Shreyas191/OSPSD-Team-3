"""Run the S3 case through the agent and API with in-memory providers and SQLite."""

# ruff: noqa: INP001, T201

import argparse
import hashlib
import json
import os
import time
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from cloud_storage_service.app import app as api_app
from cloud_storage_service.database import get_database
from cloud_storage_service.dependencies import get_calendar, get_document_storage, get_issue_tracker
from cloud_storage_service.fake_verticals import InMemoryCalendar, InMemoryDocumentStorage, InMemoryIssueTracker
from cloud_storage_service.identity import DEV_SIGN_IN_ENV_VAR
from course_agent_service.config import DEFAULT_GEMINI_MODEL, ConfigurationError, Settings, build_model
from course_agent_service.loop import SYSTEM_PROMPT
from course_agent_service.model import Message, ModelClient, ModelReply, ScriptedModel, ToolCall, ToolSpec
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from course_agent_service import app as agent_app
from course_agent_service import tools
from course_autopilot_store import Database

ALICE = {"X-Dev-User": "alice"}
CASES = Path(__file__).with_name("s3_eval_cases.json")


class ObservedModel:
    """Capture the plan returned to the model and pace real calls as in the S1 evaluation."""

    def __init__(self, model: ModelClient, *, scripted: bool) -> None:
        """Wrap the chosen model and retain its observed windowed plan."""
        self.model = model
        self.scripted = scripted
        self.plans: list[dict[str, Any]] = []

    def complete(
        self,
        *,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
    ) -> ModelReply:
        """Capture the latest tool result, then call the chosen model."""
        last = messages[-1]
        if last.role == "tool" and last.name == "get_course_plan":
            self.plans.append(json.loads(last.text or "{}"))
        if not self.scripted:
            time.sleep(4.5)
        return self.model.complete(system=system, messages=messages, tools=tools)


def seed(api: TestClient, calendar: InMemoryCalendar, case: dict[str, Any]) -> None:
    """Create approved events and mirrored cards, then make one event unavailable."""
    changes = []
    for record in case["records"]:
        end = datetime.fromisoformat(record["end"])
        fields = {"course": record["course"], "title": record["title"]}
        changes.extend(
            [
                {**fields, "op": "create_event", "start": (end - timedelta(minutes=30)).isoformat(), "end": end.isoformat()},
                {**fields, "op": "create_issue"},
            ],
        )
    created = api.post("/proposals", json={"changes": changes}, headers=ALICE)
    created.raise_for_status()
    proposal = created.json()
    url = f"/proposals/{proposal['id']}"
    api.post(f"{url}/approve", json={"changes_hash": proposal["changes_hash"]}, headers=ALICE).raise_for_status()
    executed = api.post(f"{url}/execute", headers=ALICE)
    executed.raise_for_status()
    if executed.json()["status"] != "done":
        msg = "fixture setup did not finish"
        raise RuntimeError(msg)
    unavailable = {r["title"] for r in case["records"] if r["expected"] == "unavailable"}
    for event in list(calendar._events.values()):  # noqa: SLF001
        if event.title in unavailable:
            calendar.delete(event.id)


def score_plan(case: dict[str, Any], plans: list[dict[str, Any]]) -> list[str]:
    """Compare structured tool output with the independent fixture labels."""
    if len(plans) != 1 or "courses" not in plans[0]:
        return ["expected one windowed course plan"]
    plan = plans[0]
    expected = sorted((row["course"], row["title"], row["expected"]) for row in case["records"] if row["expected"][0].isdigit())
    observed = sorted(
        (group["course"], item["title"], item["due"][:10]) for group in plan["courses"] for item in group["deadlines"]
    )
    failures = []
    if observed != expected:
        failures.append("included deadlines, local dates or course groups differ from labels")
    expected_cluster_dates = [row["expected"] for row in case["records"] if row["title"] in case["cluster"]]
    if plan["clusters"] != [
        {
            "start_date": min(expected_cluster_dates),
            "end_date": max(expected_cluster_dates),
            "deadlines": len(expected_cluster_dates),
        },
    ]:
        failures.append("cluster differs from labels")
    failures.extend(
        f"invalid suggested start in {group['course']}"
        for group in plan["courses"]
        if any(
            item["suggested_start"] is None or not plan["today"] <= item["suggested_start"] < item["due"][:10]
            for item in group["deadlines"]
        )
    )
    unavailable = sum(row["expected"] == "unavailable" for row in case["records"])
    if sum(group["unavailable_events"] for group in plan["courses"]) != unavailable:
        failures.append(f"expected {unavailable} unavailable calendar events")
    return failures


def run_case(case: dict[str, Any], model: ObservedModel) -> dict[str, Any]:
    """Play one chat turn against the real apps and verify the read-only result."""
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    database = Database(engine)
    database.upgrade()
    storage, issues, calendar = InMemoryDocumentStorage(), InMemoryIssueTracker(), InMemoryCalendar()
    overrides = {
        get_database: lambda: database,
        get_document_storage: lambda: storage,
        get_issue_tracker: lambda: issues,
        get_calendar: lambda: calendar,
    }
    # Like S1, bypass lifespan so startup never constructs live provider clients.
    api = TestClient(api_app)
    agent = TestClient(agent_app.app)
    try:
        with (
            patch.dict(api_app.dependency_overrides, overrides),
            patch.dict(
                agent_app.app.dependency_overrides,
                {
                    agent_app.get_model: lambda: model,
                    agent_app.get_api_http: lambda: api,
                },
            ),
            patch.object(tools, "_utc_now", return_value=datetime.fromisoformat(case["now"])),
        ):
            seed(api, calendar, case)
            before = (dict(calendar._events), dict(issues._issues), dict(storage.files))  # noqa: SLF001
            started = time.monotonic()
            conversation = agent.post("/conversations", json={}, headers=ALICE)
            conversation.raise_for_status()
            cid = conversation.json()["id"]
            response = agent.post(f"/conversations/{cid}/turns", json={"text": case["request"]}, headers=ALICE)
            response.raise_for_status()
            turn = response.json()
            messages = api.get(f"/conversations/{cid}/messages", headers=ALICE)
            messages.raise_for_status()
            run = next(m["content"]["run"] for m in reversed(messages.json()) if m["role"] == "assistant")
            failures = score_plan(case, model.plans)
            if turn["stop_reason"] != "replied" or turn["proposal_id"] is not None:
                failures.append("expected a reply without a saved proposal")
            if before != (calendar._events, issues._issues, storage.files):  # noqa: SLF001
                failures.append("provider records changed")
            return {
                "structured_checks_passed": not failures,
                "failures": failures,
                "seconds": round(time.monotonic() - started, 1),
                "stop_reason": turn["stop_reason"],
                "model_calls": run["model_calls"],
                "tokens": run["input_tokens"] + run["output_tokens"],
                "model_version": run.get("model_version"),
                "reply": turn["reply"],
                "student_rating": None,
            }
    finally:
        agent.close()
        api.close()
        engine.dispose()


def main() -> None:
    """Run the real evaluation or a scripted harness control."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scripted", action="store_true", help="run only a scripted harness control")
    parser.add_argument("--out", type=Path, help="write JSON evidence here")
    cases = {case["id"]: case for case in json.loads(CASES.read_text(encoding="utf-8"))["cases"]}
    parser.add_argument("--case", choices=cases, default="heavy-week")
    args = parser.parse_args()
    case = cases[args.case]
    specs = [{"name": s.name, "description": s.description, "parameters": s.parameters} for s in tools.TOOL_SPECS]
    version = hashlib.sha256((SYSTEM_PROMPT + json.dumps(specs, sort_keys=True)).encode()).hexdigest()[:8]
    result: dict[str, Any] = {"case": case["id"], "prompt_version": version}
    with patch.dict(os.environ, {DEV_SIGN_IN_ENV_VAR: "enabled"}):
        os.environ.pop("K_SERVICE", None)
        if args.scripted:
            window = {key: case[key] for key in ("start_date", "end_date")}
            model: ModelClient | None = ScriptedModel(
                [
                    ModelReply(tool_calls=(ToolCall("window", "get_course_plan", {**window, "time_zone": case["zone"]}),)),
                    ModelReply(text="Scripted harness control. Review the real model reply for the student-facing rubric."),
                ],
            )
            result.update(mode="scripted control", model="scripted", status="control only")
        else:
            result.update(mode="real model", model=os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL))
            try:
                model = build_model(Settings.from_env({**os.environ, "MODEL_PROVIDER": "gemini"}))
            except ConfigurationError as error:
                model = None
                result.update(status="blocked", reason=str(error), student_rating=None)
            else:
                result["status"] = "requires review of reply against rubric"
        if model is not None:
            result.update(run_case(case, ObservedModel(model, scripted=args.scripted)))
            if not result["structured_checks_passed"]:
                result["status"] = "failed"
    output = json.dumps(result, indent=2)
    print(output)
    if args.out:
        args.out.write_text(output + "\n", encoding="utf-8")
    if result["status"] in {"blocked", "failed"}:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
