"""The load test's workload (scripts/load_test.py) against the real API and agent apps.

Both apps run in this process on an in-memory database and providers, reached over ASGI so
the virtual users really run concurrently. The model is a stand-in student-facing assistant:
it asks one question, then proposes an event and a card for the course it was asked about.
This checks the harness (timing, the safety checks, clean-up), not the model.
"""

import argparse
import asyncio
import json
import re
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest
from cloud_storage_service.app import app as api_app
from cloud_storage_service.database import get_database
from cloud_storage_service.dependencies import (
    get_calendar,
    get_document_storage,
    get_issue_tracker,
    get_storage_client,
)
from cloud_storage_service.fake_verticals import (
    InMemoryCalendar,
    InMemoryDocumentStorage,
    InMemoryIssueTracker,
)
from cloud_storage_service.identity import DEV_SIGN_IN_ENV_VAR
from course_agent_service.model import Message, ModelReply, ToolCall
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from course_agent_service import app as agent_app
from course_autopilot_store import Database
from scripts import load_test
from tests.memory_client import InMemoryClient


class Assistant:
    """Asks for the time zone once, then proposes; stateless, so users can share it."""

    def complete(self, *, system: str, messages: Sequence[Message], tools: Sequence[Any]) -> ModelReply:
        """Answer the conversation so far."""
        if messages[-1].role == "tool":
            return ModelReply(text="The changes are ready for your review.")
        asked = [m for m in messages if m.role == "user"]
        if len(asked) == 1:
            return ModelReply(text="Which time zone are the times in?")
        found = re.search(r"Set up (.+) from my syllabus", asked[0].text)
        assert found is not None
        changes = [
            {"op": "create_event", "title": "Midterm", "start": "2027-03-10T10:00:00", "end": "2027-03-10T11:00:00"},
            {"op": "create_issue", "title": "Midterm"},
        ]
        arguments = {"course": found.group(1), "time_zone": "America/New_York", "changes": changes}
        return ModelReply(tool_calls=(ToolCall(id=uuid.uuid4().hex, name="propose_changes", arguments=arguments),))


class World:
    """The shared test accounts every development user runs on."""

    def __init__(self) -> None:
        """Start empty."""
        self.storage = InMemoryDocumentStorage()
        self.calendar = InMemoryCalendar()
        self.issues = InMemoryIssueTracker()

    async def upload(self, course: str, name: str, content: bytes) -> httpx.Response:
        """Put a syllabus in the course's folder."""
        self.storage.files[f"{load_test.COURSE_ROOT}/{course}/{name}"] = content
        return httpx.Response(201)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[World]:
    """Serve both apps on a SQLite file, with development sign-in on.

    A file, not ``sqlite://``: the users run concurrently, and an in-memory database shares
    one connection between threads.
    """
    engine = create_engine(
        f"sqlite:///{tmp_path / 'load.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    database = Database(engine)
    database.upgrade()
    monkeypatch.setenv(DEV_SIGN_IN_ENV_VAR, "enabled")
    monkeypatch.delenv("K_SERVICE", raising=False)
    w = World()
    api_app.dependency_overrides[get_database] = lambda: database
    api_app.dependency_overrides[get_document_storage] = lambda: w.storage
    api_app.dependency_overrides[get_issue_tracker] = lambda: w.issues
    api_app.dependency_overrides[get_calendar] = lambda: w.calendar
    api_app.dependency_overrides[get_storage_client] = InMemoryClient
    api = TestClient(api_app)
    agent_app.app.dependency_overrides[agent_app.get_model] = Assistant
    agent_app.app.dependency_overrides[agent_app.get_api_http] = lambda: api
    yield w
    api_app.dependency_overrides.clear()
    agent_app.app.dependency_overrides.clear()
    engine.dispose()


def play(world: World, *argv: str) -> dict[str, Any]:
    """Run the workload with these arguments; return its summary."""
    args = load_test.parse(["--api", "http://api", "--agent", "http://agent", *argv])

    async def go() -> dict[str, Any]:
        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(api_app), base_url="http://api") as api,
            httpx.AsyncClient(transport=httpx.ASGITransport(agent_app.app), base_url="http://agent") as agent,
        ):
            _, summary = await load_test.run(api, agent, world.upload, args, "t1")
            return summary

    return asyncio.run(go())


def test_a_burst_sets_up_every_course_and_cleans_up_after(world: World) -> None:
    """Every user's setup is proposed, run and read back; nothing is duplicated or leaked."""
    summary = play(world, "--phase", "burst", "--users", "4", "--burst-seconds", "0.2")

    assert summary["setups"]["started"] == 4
    assert summary["setups"]["all records found"] == 4
    assert summary["setups"]["stop reasons"] == {"replied": 4, "proposal_ready": 4}
    assert summary["safety"] == {"duplicate records on retry": 0, "proposals another user could see": 0}
    assert summary["clean-up failures"] == []
    ops = summary["operations"]
    assert ops["agent turn"]["count"] == 8
    assert ops["execute"]["not ok"] == {}
    assert ops["another user's proposal"]["not ok"] == {}
    # Clean-up removed every event and card the run made.
    assert world.calendar._events == {}
    assert world.issues.list_issues(limit=100) == []


def test_steady_repeats_setups_at_the_pace_with_a_new_course_each_time(world: World) -> None:
    """Each user starts a setup every interval until the window ends.

    Two users, two setups each, three model calls a setup: 12 calls, under the API's 15 a
    minute. More would queue for the next minute, as a real run does.
    """
    summary = play(world, "--phase", "steady", "--users", "2", "--minutes", "0.02", "--pace", "0.01", "--keep")

    assert summary["setups"]["started"] == 4
    assert summary["setups"]["all records found"] == summary["setups"]["started"]
    assert "clean-up failures" not in summary
    assert len(world.calendar._events) == summary["setups"]["started"]


def test_the_saved_results_list_each_setups_record_ids(world: World, tmp_path: Path) -> None:
    """``--out`` saves a run whose setups were read back, record IDs and all, as JSON."""
    args = load_test.parse(["--api", "http://api", "--agent", "http://agent", "--phase", "burst", "--users", "2"])
    args.burst_seconds = 0.2
    out = tmp_path / "run.json"

    def save(rec: load_test.Recorder, summary: dict[str, Any]) -> None:
        load_test.save(str(out), args, "t1", rec, summary)

    async def go() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(api_app), base_url="http://api") as api,
            httpx.AsyncClient(transport=httpx.ASGITransport(agent_app.app), base_url="http://agent") as agent,
        ):
            await load_test.run(api, agent, world.upload, args, "t1", save)

    asyncio.run(go())

    saved = json.loads(out.read_text(encoding="utf-8"))
    ids = [s["record_ids"] for s in saved["setups"]]
    assert len(ids) == 2
    assert all(isinstance(i, list) and len(i) == 2 and i == sorted(i) for i in ids)


def test_a_bad_run_id_is_refused() -> None:
    """The run ID names folders and users, so it is kept to plain letters and digits."""
    with pytest.raises(SystemExit):
        load_test.parse(["--api", "a", "--agent", "b", "--run-id", "../x"])
    assert isinstance(load_test.parse(["--api", "a", "--agent", "b"]), argparse.Namespace)
