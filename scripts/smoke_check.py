"""The signed-in production smoke check (#113, docs/rollout.md section 3).

    SMOKE_SESSION=<token> uv run --no-project --with httpx python scripts/smoke_check.py \
        --api <API URL> [--agent <agent URL>] [--web <interface URL>] [--course <name>]

It acts as the smoke user, a real Google-signed-in user with its own Dropbox, Trello and
Google Calendar test accounts, whose session token the deploy reads from Secret Manager
(``smoke-session-<env>``). The token comes only from the environment and is never printed.

1. **Sign-in:** the stored session is accepted (``GET /auth/me``), and a request without one
   is refused (``401``). It never signs out, which would end the stored session.
2. **Provider access:** Dropbox, Google Calendar and Trello all read as connected.
3. **Interface** (with ``--web``): the signed-in start page lists the smoke course, which
   reads the course folders from the smoke user's Dropbox through the API.
4. **Agent** (with ``--agent``): one turn, "List my courses.", replies naming the smoke course.
   That is one or two model calls, so only the agent's deploy passes ``--agent``.
5. **S1's write path:** proposes, approves and runs one calendar event in the smoke course,
   finds it in the course plan (read back from Google Calendar), then removes it the same way.
   Events left by an earlier run that stopped halfway are removed too.

Some states are **warnings**, not failures: the check skips what needs them and says why, so
they can't block the release that fixes an incident. They are an expired smoke session; a
Calendar connection that needs reconnecting, whether ``/connections`` says so or Google only
refuses when the event is made; executions paused (``503 execution_disabled``); the assistant
turned off (``503 assistant_disabled``) or full (``429 assistant_busy``); the model unreachable or replying with nothing, after
one retry; and the smoke user's daily model limit, whether the turn is refused (``429``) or
ends on it. Anything else that's wrong is a failure.

Exit status 0 means no failure (warnings may be printed); 1 means a step failed.
"""

# ruff: noqa: T201, INP001 - a command-line script, not part of a package

import argparse
import os
import sys
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from collections.abc import Callable

PASS, WARN, FAIL = "pass", "warn", "FAIL"
TIMEOUT_SECONDS = 90  # a turn may take up to 60 s
SESSION_COOKIE = "ca_session"  # the interface's session cookie
EVENT_PREFIX = "Smoke check"
PROVIDERS = ("dropbox", "google_calendar", "trello")
RENEW = "see docs/rollout.md, section 3"
# A turn that ends on one of these didn't test the release; it is tried once more, then warns.
MODEL_TROUBLE = {
    "model_unavailable": "the model couldn't be reached",
    "empty_reply": "the model replied with nothing",
}
CALENDAR_RECONNECT = "Reconnect Google Calendar"
BY_HAND = f"Delete the {EVENT_PREFIX!r} events from the smoke user's calendar by hand"


@dataclass(frozen=True)
class Ran:
    """How running a proposal ended: done, a state to warn about, or a failure."""

    done: bool
    why: str = ""
    warning: str = ""  # set when it didn't run for a reason that isn't the release's fault
    uncertain: bool = False  # a change may have happened without being recorded


@dataclass(frozen=True)
class Result:
    """What one step found."""

    step: str
    status: str
    detail: str


def _code(response: httpx.Response) -> str:
    """Return the API's error code, or "" if the body has none."""
    try:
        body = response.json()
    except ValueError:
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    return str(error.get("code", "")) if isinstance(error, dict) else ""


def _said(response: httpx.Response) -> str:
    """Return the status and the API's error code and message, never more of the body."""
    try:
        body = response.json()
    except ValueError:
        return str(response.status_code)
    if isinstance(body, dict) and "error" in body:
        error = body["error"]
        return f"{response.status_code} {error.get('code', '')}: {error.get('message', '')}"
    return str(response.status_code)


@dataclass
class SmokeCheck:
    """The smoke user's checks against one environment."""

    api: httpx.Client
    token: str
    course: str
    agent: httpx.Client | None = None
    web: httpx.Client | None = None
    results: list[Result] = field(default_factory=list)
    calendar_connected: bool = False

    def _note(self, step: str, status: str, detail: str) -> None:
        self.results.append(Result(step, status, detail))

    @property
    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def run(self) -> list[Result]:
        """Run every step that applies; a step that can't run says why."""
        steps: list[tuple[str, Callable[[], bool]]] = [
            ("sign-in", self.sign_in),
            ("provider access", self.connections),
        ]
        if self.web is not None:
            steps.append(("interface", self.interface))
        if self.agent is not None:
            steps.append(("agent turn", self.turn))
        steps.append(("calendar round trip", self.calendar_round_trip))
        for name, step in steps:
            try:
                go_on = step()
            except httpx.HTTPError as e:
                self._note(name, FAIL, f"couldn't reach the service ({type(e).__name__})")
                go_on = name not in {"sign-in", "provider access"}
            if not go_on:
                break
        return self.results

    def sign_in(self) -> bool:
        """Check the stored session is accepted, and that no session is refused."""
        anonymous = self.api.get("/auth/me")
        if anonymous.status_code != httpx.codes.UNAUTHORIZED:
            self._note("sign-in", FAIL, f"a request without a session got {_said(anonymous)}")
            return False
        me = self.api.get("/auth/me", headers=self._auth)
        if me.status_code == httpx.codes.UNAUTHORIZED:
            self._note(
                "sign-in",
                WARN,
                "the smoke session has expired or ended; sign in as the smoke user and store "
                f"a new one ({RENEW}). Skipped the signed-in steps",
            )
            return False
        if me.status_code != httpx.codes.OK or me.json().get("scope") != "session":
            self._note("sign-in", FAIL, f"GET /auth/me with the session got {_said(me)}")
            return False
        self._note("sign-in", PASS, "session accepted; a request without one is refused")
        return True

    def connections(self) -> bool:
        """Every provider reads as connected; a lapsed Calendar is only a warning."""
        response = self.api.get("/connections", headers=self._auth)
        if response.status_code != httpx.codes.OK:
            self._note("provider access", FAIL, f"GET /connections got {_said(response)}")
            return False
        status = {c["provider"]: c["status"] for c in response.json()}
        wrong = {p: status.get(p, "missing") for p in PROVIDERS if status.get(p) != "connected"}
        self.calendar_connected = "google_calendar" not in wrong
        if wrong == {"google_calendar": "needs_attention"}:
            self._note(
                "provider access",
                WARN,
                "Google Calendar needs reconnecting (Testing-mode refresh tokens last 7 days); "
                f"sign in as the smoke user and reconnect it ({RENEW}). Skipped the calendar step",
            )
            return True
        if wrong:
            listed = ", ".join(f"{p} is {s}" for p, s in sorted(wrong.items()))
            self._note("provider access", FAIL, listed)
            return False
        self._note("provider access", PASS, "Dropbox, Google Calendar and Trello connected")
        return True

    def interface(self) -> bool:
        """Check the signed-in start page lists the smoke course."""
        assert self.web is not None
        page = self.web.get("/", cookies={SESSION_COOKIE: self.token})
        if page.status_code != httpx.codes.OK or "Your courses" not in page.text:
            self._note("interface", FAIL, f"GET / signed in got {page.status_code}, not the list")
        elif self.course not in page.text:
            self._note("interface", FAIL, f"the course list doesn't show {self.course!r}")
        else:
            self._note("interface", PASS, f"the signed-in course list shows {self.course!r}")
        return True

    def turn(self) -> bool:
        """One turn lists the smoke user's courses."""
        assert self.agent is not None
        step = "agent turn"
        made = self.api.post("/auth/agent-token", headers=self._auth)
        if made.status_code != httpx.codes.OK:
            self._note(step, FAIL, f"POST /auth/agent-token got {_said(made)}")
            return True
        agent_auth = {"Authorization": f"Bearer {made.json()['token']}"}
        started = self.agent.post("/conversations", json={"title": EVENT_PREFIX}, headers=agent_auth)
        if started.status_code != httpx.codes.CREATED:
            self._note(step, FAIL, f"starting a conversation got {_said(started)}")
            return True
        path = f"/conversations/{started.json()['id']}/turns"
        turn = self.agent.post(path, json={"text": "List my courses."}, headers=agent_auth)
        if turn.status_code == httpx.codes.OK and turn.json().get("stop_reason") in MODEL_TROUBLE:
            turn = self.agent.post(path, json={"text": "List my courses."}, headers=agent_auth)
        self._judge_turn(turn)
        return True

    def _judge_turn(self, turn: httpx.Response) -> None:
        step = "agent turn"
        code = _code(turn)
        if code == "assistant_disabled":
            self._note(step, WARN, "the assistant is turned off on this service (MODEL_PROVIDER); skipped")
            return
        if turn.status_code == httpx.codes.TOO_MANY_REQUESTS and code == "assistant_busy":
            self._note(step, WARN, "the assistant is full (429 assistant_busy: every place taken); skipped")
            return
        if turn.status_code == httpx.codes.TOO_MANY_REQUESTS and "daily_limit" in code:
            self._note(step, WARN, "the smoke user's daily model limit is used up; skipped")
            return
        if turn.status_code != httpx.codes.OK:
            self._note(step, FAIL, f"the turn got {_said(turn)}")
            return
        body = turn.json()
        stop = body.get("stop_reason")
        if stop in MODEL_TROUBLE:
            self._note(step, WARN, f"{MODEL_TROUBLE[stop]}, twice ({stop}); the release wasn't tested by a turn")
        elif stop == "daily_limit":
            self._note(step, WARN, "the smoke user's daily model limit ran out during the turn; skipped")
        elif stop != "replied":
            self._note(step, FAIL, f"the turn ended {stop}")
        elif self.course.casefold() not in body["reply"].casefold():
            self._note(step, FAIL, f"the reply doesn't name {self.course!r}")
        else:
            self._note(step, PASS, f"replied, naming {self.course!r}")

    def _run_proposal(self, changes: list[dict[str, Any]]) -> Ran:  # noqa: PLR0911 (each way a run can end)
        """Propose, approve and execute ``changes``, and say how it ended."""
        made = self.api.post("/proposals", json={"changes": changes}, headers=self._auth)
        if made.status_code != httpx.codes.CREATED:
            return Ran(done=False, why=f"proposing got {_said(made)}")
        proposal = made.json()
        approved = self.api.post(
            f"/proposals/{proposal['id']}/approve",
            json={"changes_hash": proposal["changes_hash"]},
            headers=self._auth,
        )
        if approved.status_code != httpx.codes.OK:
            return Ran(done=False, why=f"approving got {_said(approved)}")
        ran = self.api.post(f"/proposals/{proposal['id']}/execute", headers=self._auth)
        if _code(ran) == "execution_disabled":
            return Ran(
                done=False,
                why="executions are paused",
                warning="executions are paused on this service (EXECUTION=disabled); skipped. "
                "The smoke proposal stays approved and unrun",
            )
        if ran.status_code != httpx.codes.OK:
            return Ran(done=False, why=f"running it got {_said(ran)}")
        body = ran.json()
        if body["status"] == "done":
            return Ran(done=True)
        outcomes = body.get("outcomes", [])
        unfinished = [o for o in outcomes if o["status"] != "completed"]
        if unfinished and all(o["status"] == "failed" and o["detail"].startswith(CALENDAR_RECONNECT) for o in unfinished):
            return Ran(
                done=False,
                why="Google Calendar needs reconnecting",
                warning="Google refused the smoke user's Calendar access, though /connections "
                "read connected (Testing-mode refresh tokens last 7 days); sign in as the smoke "
                f"user and reconnect it ({RENEW}). Skipped the rest of the calendar step",
            )
        listed = "; ".join(f"{o['status']}: {o['detail']}" for o in outcomes)
        return Ran(
            done=False,
            why=f"the proposal ended {body['status']} ({listed})",
            uncertain=any(o["status"] == "uncertain" for o in outcomes),
        )

    def _smoke_events(self) -> list[dict[str, Any]] | None:
        plan = self.api.get(f"/courses/{self.course}/plan", headers=self._auth)
        if plan.status_code != httpx.codes.OK:
            return None
        return [item for item in plan.json()["items"] if item["kind"] == "event" and item["title"].startswith(EVENT_PREFIX)]

    def calendar_round_trip(self) -> bool:
        """Make one event through a proposal, read it back, then remove it the same way."""
        step = "calendar round trip"
        if not self.calendar_connected:
            return True
        title = f"{EVENT_PREFIX} {uuid.uuid4().hex[:8]}"
        start = (datetime.now(UTC) + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
        made = self._run_proposal(
            [
                {
                    "op": "create_event",
                    "course": self.course,
                    "title": title,
                    "start": start.isoformat(),
                    "end": (start + timedelta(minutes=30)).isoformat(),
                },
            ],
        )
        if made.warning:
            self._note(step, WARN, made.warning)
            return True
        if not made.done:
            # An uncertain create may have left an event that the plan can't show.
            by_hand = f". {BY_HAND}" if made.uncertain else ""
            self._note(step, FAIL, f"making the event: {made.why}{by_hand}")
            return True
        events = self._smoke_events()
        if events is None or not any(e["title"] == title and e["available"] for e in events):
            self._note(step, FAIL, f"{title!r} was made but the course plan doesn't show it. {BY_HAND}")
            return True
        removed = self._run_proposal(
            [{"op": "delete_event", "course": self.course, "event_id": e["id"]} for e in events],
        )
        if not removed.done:
            self._note(step, FAIL, f"removing it: {removed.why}. {BY_HAND}")
            return True
        extra = len(events) - 1
        left = f"; also removed {extra} left by an earlier run" if extra else ""
        self._note(step, PASS, f"made, read back and removed {title!r}{left}")
        return True


def main(argv: list[str] | None = None) -> int:
    """Run the check against the given services; exit 1 if any step failed."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--api", required=True, help="the API service URL")
    parser.add_argument("--agent", help="the agent service URL: also send one turn")
    parser.add_argument("--web", help="the interface URL: also load the signed-in course list")
    parser.add_argument("--course", default=os.environ.get("SMOKE_COURSE", "Smoke Test"))
    args = parser.parse_args(argv)
    token = os.environ.get("SMOKE_SESSION", "")
    if not token:
        print(f"[{WARN}] no smoke session (SMOKE_SESSION is empty): signed-in checks skipped")
        return 0

    def client(url: str | None) -> httpx.Client | None:
        return httpx.Client(base_url=url, timeout=TIMEOUT_SECONDS) if url else None

    api, agent, web = client(args.api), client(args.agent), client(args.web)
    assert api is not None
    try:
        results = SmokeCheck(api, token, args.course, agent=agent, web=web).run()
    finally:
        for c in (api, agent, web):
            if c is not None:
                c.close()
    for r in results:
        print(f"[{r.status}] {r.step}: {r.detail}")
    return 1 if any(r.status == FAIL for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
