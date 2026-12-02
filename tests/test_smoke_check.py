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
from cloud_storage_service.connectors import Grant, ReconnectNeededError
from cloud_storage_service.database import get_database
from cloud_storage_service.dependencies import get_calendar, get_document_storage, get_issue_tracker
from cloud_storage_service.fake_verticals import (
    InMemoryCalendar,
    InMemoryDocumentStorage,
    InMemoryIssueTracker,
)
from cloud_storage_service.identity import DEV_SIGN_IN_ENV_VAR, create_session
from course_agent_service.model import ModelError, ModelReply, ScriptedModel, ToolCall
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


class UnconfirmedCreates(InMemoryCalendar):
    """A calendar whose creates may or may not have happened."""

    def create(self, request: Any) -> Any:
        """Fail without saying whether it was made."""
        raise CalendarError(CalendarErrorCode.PROVIDER_ERROR, "No answer.", retryable=False)


class Connector:
    """One provider, granting the smoke user's in-memory account."""

    def __init__(self, provider: str, account: object, *, refused: bool = False) -> None:
        """Hold the account every grant reaches; ``refused``: the provider refuses the secret."""
        self.provider, self.title, self.account = provider, provider.title(), account
        self.refused = refused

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
        """Return the account, unless the provider refuses the stored secret."""
        if self.refused:
            raise ReconnectNeededError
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
        self.script: list[ModelReply | ModelError] | None = None  # the model's replies, if not ``reply``
        self.calendar_refused = False  # Google refuses the stored Calendar secret when it's used
        self.box = TokenBox(Fernet.generate_key().decode())

    def connections(self) -> Connections:
        """Return the connectors, each reaching the smoke user's current account."""
        accounts = {"dropbox": self.storage, "google_calendar": self.calendar, "trello": self.issues}
        connectors: dict[str, Any] = {
            p: Connector(p, a, refused=p == "google_calendar" and self.calendar_refused) for p, a in accounts.items()
        }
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
        # One model for every turn, so a retried turn gets the next scripted reply.
        model = ScriptedModel(self.script if self.script is not None else [ModelReply(text=self.reply)])
        agent_app.app.dependency_overrides.setdefault(agent_app.get_model, lambda: model)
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


# ----- States that mustn't block a release: they warn and skip what needs them -----

ALL = ("dropbox", "google_calendar", "trello")


def test_paused_executions_warn_instead_of_failing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """With EXECUTION=disabled the round trip can't run; the release that fixes things must."""
    world.connect(*ALL)
    monkeypatch.setenv("EXECUTION", "disabled")

    results = world.check().run()

    assert statuses(results)["calendar round trip"] == WARN
    assert "executions are paused" in results[-1].detail
    assert all(r.status != FAIL for r in results)


def test_a_calendar_google_refuses_warns_though_it_read_connected(world: World) -> None:
    """The weekly token lapsed: /connections says connected until the event is made."""
    world.connect(*ALL)
    world.calendar_refused = True

    results = world.check().run()

    assert statuses(results)["provider access"] == PASS
    assert statuses(results)["calendar round trip"] == WARN
    assert "reconnect it" in results[-1].detail


def test_the_assistant_turned_off_warns(world: World) -> None:
    """MODEL_PROVIDER=disabled answers 503 assistant_disabled: a warning."""
    world.connect(*ALL)

    def off() -> None:
        code, msg = "assistant_disabled", "The assistant is turned off"
        raise agent_app.ServiceUnavailableError(code, msg)

    agent_app.app.dependency_overrides[agent_app.get_model] = off

    results = world.check().run()

    assert statuses(results)["agent turn"] == WARN
    assert "turned off" in next(r.detail for r in results if r.step == "agent turn")
    assert statuses(results)["calendar round trip"] == PASS


def test_a_full_assistant_warns(world: World) -> None:
    """Every place taken answers 429 assistant_busy: students are busy, not the release broken."""
    world.connect(*ALL)

    def full() -> None:
        raise agent_app.AssistantBusyError

    agent_app.app.dependency_overrides[agent_app.get_model] = full

    results = world.check().run()

    turn = next(r for r in results if r.step == "agent turn")
    assert turn.status == WARN
    assert "assistant_busy" in turn.detail
    assert statuses(results)["calendar round trip"] == PASS


@pytest.mark.parametrize(
    ("script", "status"),
    [
        # Gemini drops the first turn, then answers: the retry passes.
        ([ModelError("down", retryable=True), ModelReply(text=f"You have one course: {COURSE}.")], PASS),
        # Down for both tries: a warning, not a failure.
        ([ModelError("down", retryable=True), ModelError("down", retryable=True)], WARN),
        # Empty replies (the loop already asks twice per turn), both turns: a warning.
        ([ModelReply(text="")] * 4, WARN),
    ],
)
def test_model_trouble_is_retried_once_then_warns(
    world: World,
    script: list[ModelReply | ModelError],
    status: str,
) -> None:
    """A model that's down or replies with nothing doesn't fail the release."""
    world.connect(*ALL)
    world.script = script

    results = world.check().run()

    assert statuses(results)["agent turn"] == status


def test_a_turn_that_ends_on_the_daily_limit_warns(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """One call left today: the turn's second call ends it with daily_limit (HTTP 200)."""
    world.connect(*ALL)
    monkeypatch.setenv("MODEL_CALLS_PER_USER_PER_DAY", "1")
    world.script = [
        ModelReply(tool_calls=(ToolCall(id="t1", name="list_courses", arguments={}),)),
        ModelReply(text=f"You have one course: {COURSE}."),
    ]

    results = world.check().run()

    turn = next(r for r in results if r.step == "agent turn")
    assert turn.status == WARN
    assert "ran out during the turn" in turn.detail


def test_an_uncertain_create_says_to_delete_it_by_hand(world: World) -> None:
    """The event may exist without being recorded, so the plan can't show it: say so."""
    world.calendar = UnconfirmedCreates()
    world.connect(*ALL)

    results = world.check().run()

    assert statuses(results)["calendar round trip"] == FAIL
    assert "by hand" in results[-1].detail
