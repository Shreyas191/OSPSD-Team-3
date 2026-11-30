"""The signed-in smoke check (scripts/smoke_check.py) against the real API and agent apps.

The smoke user is a real Google-signed-in user with a session, whose Dropbox, Trello and
Google Calendar are connected through the API's own connect flow, to in-memory accounts. The
agent runs on a scripted model. Only the interface is a stub: its page is what the check reads.
"""

from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from calendar_contract import CalendarError
from calendar_contract import ErrorCode as CalendarErrorCode
from cloud_storage_service.app import app as api_app
from cloud_storage_service.connections import Connections, TokenBox, find_connections
from cloud_storage_service.connectors import Grant
from cloud_storage_service.database import get_database
from cloud_storage_service.dependencies import get_calendar, get_document_storage, get_issue_tracker
from cloud_storage_service.fake_verticals import (
    InMemoryCalendar,
    InMemoryDocumentStorage,
    InMemoryIssueTracker,
)
from cloud_storage_service.identity import DEV_SIGN_IN_ENV_VAR, create_session
from course_agent_service.model import ModelReply, ScriptedModel
from course_autopilot_store.models import ProviderConnection, User
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, update
from sqlalchemy.pool import StaticPool

from course_agent_service import app as agent_app
from course_autopilot_store import Database
from scripts import smoke_check
from scripts.smoke_check import FAIL, PASS, WARN, SmokeCheck

COURSE = "Smoke Test"


class FailingDeletes(InMemoryCalendar):
    """A calendar that makes events but refuses to delete them."""

    def delete(self, event_id: str) -> None:
        """Refuse."""
        raise CalendarError(CalendarErrorCode.PROVIDER_ERROR, "Google said no.", retryable=False)


class Connector:
    """One provider, granting the smoke user's in-memory account."""

    def __init__(self, provider: str, account: object) -> None:
        """Hold the account every grant reaches."""
        self.provider, self.title, self.account = provider, provider.title(), account

    def authorization_url(self, state: str, code_challenge: str) -> str:
        """Send the browser nowhere real."""
        return f"https://{self.provider}.test/authorize?state={state}"

    def finish(self, code: str, code_verifier: str) -> Grant:
        """Grant the account."""
        return Grant(secret={"token": "t"}, account="smoke", scopes="all")

    def needs_setup(self, _secret: Mapping[str, Any]) -> bool:
        """Need nothing more."""
        return False

    def build(self, _secret: dict[str, Any], _save: Any, _cleanup: ExitStack) -> object:
        """Return the account."""
        return self.account

    def is_auth_failure(self, _error: BaseException) -> bool:
        """Never refuse."""
        return False

    def revoke(self, _secret: Mapping[str, Any]) -> None:
        """Nothing to revoke."""


class World:
    """The API and agent apps, and the smoke user's accounts."""

    def __init__(self, database: Database) -> None:
        """Sign the smoke user in and give them a course folder."""
        self.database = database
        self.storage = InMemoryDocumentStorage()
        self.storage.files[f"/Course Autopilot/{COURSE}/syllabus.md"] = b"Smoke Test syllabus\n"
        self.calendar: InMemoryCalendar = InMemoryCalendar()
        self.issues = InMemoryIssueTracker()
        self.api = TestClient(api_app)
        with database.session() as session:
            user = User(auth_provider="google", auth_subject="google-smoke", display_name="Smoke")
            session.add(user)
            session.flush()
            self.token, _ = create_session(session, user.id)
        self.reply = f"You have one course: {COURSE}."
        self.box = TokenBox(Fernet.generate_key().decode())

    def connections(self) -> Connections:
        """Return the connectors, each reaching the smoke user's current account."""
        accounts = {"dropbox": self.storage, "google_calendar": self.calendar, "trello": self.issues}
        connectors: dict[str, Any] = {p: Connector(p, a) for p, a in accounts.items()}
        return Connections(self.box, connectors)

    def connect(self, *providers: str) -> None:
        """Connect providers through the API's start and finish routes."""
        auth = {"Authorization": f"Bearer {self.token}"}
        for provider in providers:
            url = self.api.post(f"/connections/{provider}/start", headers=auth).json()
            state = parse_qs(urlparse(url["authorization_url"]).query)["state"][0]
            done = self.api.post(
                f"/connections/{provider}/finish",
                json={"state": state, "code": "ok"},
                headers=auth,
            )
            assert done.status_code == 200, done.text

    def check(self, token: str | None = None, *, page: str | None = None) -> SmokeCheck:
        """Return a check of the API, the agent, and an interface showing ``page``."""
        agent_app.app.dependency_overrides[agent_app.get_model] = lambda: ScriptedModel(
            [ModelReply(text=self.reply)],
        )
        agent_app.app.dependency_overrides[agent_app.get_api_http] = lambda: self.api
        shown = page if page is not None else f"<h1>Your courses</h1><td>{COURSE}</td>"
        web = httpx.Client(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=shown)),
            base_url="https://web.test",
        )
        return SmokeCheck(
            self.api,
            token or self.token,
            COURSE,
            agent=TestClient(agent_app.app),
            web=web,
        )


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    """Serve the API app on a migrated in-memory database, with dev sign-in off."""
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    database = Database(engine)
    database.upgrade()
    monkeypatch.delenv(DEV_SIGN_IN_ENV_VAR, raising=False)
    monkeypatch.delenv("K_SERVICE", raising=False)
    w = World(database)
    api_app.dependency_overrides[get_database] = lambda: database
    api_app.dependency_overrides[find_connections] = w.connections
    # The service's own shared accounts, which a signed-in user's requests must never reach.
    api_app.dependency_overrides[get_document_storage] = InMemoryDocumentStorage
    api_app.dependency_overrides[get_issue_tracker] = InMemoryIssueTracker
    api_app.dependency_overrides[get_calendar] = InMemoryCalendar
    yield w
    api_app.dependency_overrides.clear()
    agent_app.app.dependency_overrides.clear()
    engine.dispose()


def statuses(results: list[smoke_check.Result]) -> dict[str, str]:
    """Return each step's status."""
    return {r.step: r.status for r in results}


def make_event(world: World, title: str) -> None:
    """Make an event in the smoke course the way the check does: by an approved proposal."""
    auth = {"Authorization": f"Bearer {world.token}"}
    change = {
        "op": "create_event",
        "course": COURSE,
        "title": title,
        "start": "2026-12-03T15:00:00+00:00",
        "end": "2026-12-03T15:30:00+00:00",
    }
    made = world.api.post("/proposals", json={"changes": [change]}, headers=auth).json()
    world.api.post(
        f"/proposals/{made['id']}/approve",
        json={"changes_hash": made["changes_hash"]},
        headers=auth,
    )
    assert world.api.post(f"/proposals/{made['id']}/execute", headers=auth).json()["status"] == "done"


def test_every_step_passes_and_the_calendar_is_left_as_it_was(world: World) -> None:
    """All five steps pass; the event made is removed, and so is one left by an earlier run."""
    world.connect("dropbox", "google_calendar", "trello")
    make_event(world, "Smoke check left over")

    results = world.check().run()

    assert statuses(results) == {
        "sign-in": PASS,
        "provider access": PASS,
        "interface": PASS,
        "agent turn": PASS,
        "calendar round trip": PASS,
    }
    assert "also removed 1 left by an earlier run" in results[-1].detail
    assert world.calendar._events == {}
    assert all(world.token not in r.detail for r in results)


def test_an_expired_session_is_a_warning_and_nothing_else_runs(world: World) -> None:
    """A session the API no longer accepts warns and says what to renew; it isn't a failure."""
    results = world.check(token="not-a-session").run()

    assert [(r.step, r.status) for r in results] == [("sign-in", WARN)]
    assert "store a new one" in results[0].detail


def test_a_calendar_that_needs_reconnecting_skips_only_the_calendar(world: World) -> None:
    """Testing-mode Calendar tokens lapse weekly: warn and skip the round trip."""
    world.connect("dropbox", "google_calendar", "trello")
    with world.database.session() as session:
        session.execute(
            update(ProviderConnection).where(ProviderConnection.provider == "google_calendar").values(status="needs_attention"),
        )

    results = world.check().run()

    assert statuses(results) == {
        "sign-in": PASS,
        "provider access": WARN,
        "interface": PASS,
        "agent turn": PASS,
    }


def test_a_missing_connection_fails_and_stops(world: World) -> None:
    """Trello not connected is a failure, and the later steps don't run."""
    world.connect("dropbox", "google_calendar")

    results = world.check().run()

    assert [(r.step, r.status) for r in results] == [("sign-in", PASS), ("provider access", FAIL)]
    assert results[1].detail == "trello is not_connected"


@pytest.mark.parametrize(
    ("change", "step", "says"),
    [
        (lambda w: setattr(w, "reply", "You have no courses."), "agent turn", "doesn't name"),
        (lambda w: setattr(w, "calendar", FailingDeletes()), "calendar round trip", "by hand"),
    ],
)
def test_a_wrong_answer_fails_its_step_and_the_rest_still_run(
    world: World,
    change: Callable[[World], None],
    step: str,
    says: str,
) -> None:
    """A reply without the course, or an event that can't be removed, fails that step."""
    change(world)
    world.connect("dropbox", "google_calendar", "trello")

    results = world.check().run()

    assert statuses(results)[step] == FAIL
    assert says in next(r.detail for r in results if r.step == step)
    assert len(results) == 5


def test_the_interface_must_show_the_course(world: World) -> None:
    """A course list without the smoke course fails the interface step."""
    world.connect("dropbox", "google_calendar", "trello")

    results = world.check(page="<h1>Your courses</h1><p>You have no courses yet.</p>").run()

    assert statuses(results)["interface"] == FAIL


def test_without_a_session_the_command_only_warns(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No stored session yet: exit 0 with a warning, so the deploy goes on."""
    monkeypatch.delenv("SMOKE_SESSION", raising=False)

    assert smoke_check.main(["--api", "https://api.test"]) == 0
    assert "signed-in checks skipped" in capsys.readouterr().out
