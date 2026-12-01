"""The load test under failure: what it records when the services fail, time out or refuse.

The services are a small fake (``FakeServices``) behind ``httpx.MockTransport``, so each
failure can be injected exactly. ``tests/test_load_test.py`` runs the same workload against
the real apps.
"""

import argparse
import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from scripts import load_test

Fault = Callable[[httpx.Request], httpx.Response | None]
HTML_504 = "<html><body>Gateway Timeout</body></html>"
BUSY = {"error": {"code": "service_busy"}}


@dataclass
class FakeServices:
    """The API and agent routes the workload calls, with faults to inject by user and step."""

    faults: dict[tuple[str, str], Fault] = field(default_factory=dict)  # (step, user) -> fault
    plans: dict[str, int] = field(default_factory=dict)  # course -> records
    executions: dict[str, int] = field(default_factory=dict)  # proposal -> runs
    first_status: str = "done"
    removed: list[str] = field(default_factory=list)

    def fault(self, step: str, user: int | str, fault: Fault) -> None:
        """Make ``step`` answer with ``fault`` for that user (a number, or "intruder")."""
        who = user if isinstance(user, str) else f"{user:02d}"
        self.faults[step, who] = fault

    def handle(self, request: httpx.Request) -> httpx.Response:
        """Answer one request, unless a fault is set for its step and user."""
        user = request.headers.get("X-Dev-User", "").rsplit("-", 1)[-1]
        step, response = self._route(request)
        fault = self.faults.get((step, user))
        if fault is not None:
            injected = fault(request)
            if injected is not None:
                return injected
        return response()

    def _route(self, request: httpx.Request) -> tuple[str, Callable[[], httpx.Response]]:
        method, path = request.method, request.url.path
        pid = f"p-{request.headers.get('X-Dev-User', '')}"
        found = re.fullmatch(r"/courses/(.+)/plan", path)
        if found:
            course = httpx.URL(request.url).raw_path.decode().split("/")[2]
            items = [{"kind": "issue", "id": f"i{n}", "available": True} for n in range(self.plans.get(course, 0))]
            return "plan", lambda: httpx.Response(200, json={"course": course, "items": items})
        routes: dict[tuple[str, str], tuple[str, Callable[[], httpx.Response]]] = {
            ("GET", "/courses"): ("list", lambda: httpx.Response(200, json=[])),
            ("POST", "/conversations"): ("conversation", lambda: httpx.Response(201, json={"id": "c1"})),
            ("POST", "/conversations/c1/turns"): ("turn", lambda: self._turn(pid)),
            ("POST", "/proposals"): ("clean-up proposal", lambda: httpx.Response(201, json={"id": "d1", "changes_hash": "h"})),
            ("POST", "/proposals/d1/approve"): ("clean-up approve", lambda: httpx.Response(200, json={})),
            ("POST", "/proposals/d1/execute"): ("clean-up execute", lambda: httpx.Response(200, json={"status": "done"})),
            ("DELETE", "/files"): ("folder", lambda: httpx.Response(204)),
        }
        if (method, path) in routes:
            return routes[method, path]
        if path.startswith("/proposals/p-"):
            proposal = path.split("/")[2]
            if method == "GET":
                return "view", lambda: self._view(request, proposal)
            if path.endswith("/approve"):
                return "approve", lambda: httpx.Response(200, json={"status": "approved"})
            return "execute", lambda: self._execute(request, proposal)
        return "unknown", lambda: httpx.Response(404, json={"error": {"code": "not_found"}})

    @staticmethod
    def _turn(pid: str) -> httpx.Response:
        return httpx.Response(200, json={"stop_reason": "proposal_ready", "proposal_id": pid, "waited_ms": 0})

    @staticmethod
    def _view(request: httpx.Request, proposal: str) -> httpx.Response:
        if proposal != f"p-{request.headers.get('X-Dev-User', '')}":
            return httpx.Response(404, json={"error": {"code": "not_found"}})
        change = {"op": "create_issue", "course": "c", "title": "Midterm"}
        return httpx.Response(200, json={"id": proposal, "changes": [change, change], "changes_hash": "h"})

    def _execute(self, request: httpx.Request, proposal: str) -> httpx.Response:
        runs = self.executions[proposal] = self.executions.get(proposal, 0) + 1
        course = next(c for c in self._courses if c.endswith(request.headers["X-Dev-User"].rsplit("-", 1)[-1] + "0"))
        if runs == 1:
            # The first run makes one record, or both when it ends done.
            self.plans[course] = 2 if self.first_status == "done" else 1
            return httpx.Response(200, json={"status": self.first_status})
        self.plans[course] = 2  # a retry finishes the rest
        return httpx.Response(200, json={"status": "done"})

    @property
    def _courses(self) -> list[str]:
        return list(self.plans)


def play(fake: FakeServices, *argv: str) -> tuple[load_test.Recorder, dict[str, Any], list[str]]:
    """Run a burst against the fake; return the samples, the summary and what happened when."""
    args = load_test.parse(["--api", "http://api", "--agent", "http://agent", "--phase", "burst", "--burst-seconds", "0", *argv])
    events: list[str] = []

    async def upload(course: str, name: str, content: bytes) -> httpx.Response:
        # Uploads go to storage directly, not through the API fake; faults are keyed by user.
        user = course.rsplit("-", 1)[-1][:2]
        fault = fake.faults.get(("upload", user))
        injected = fault(httpx.Request("POST", "http://api/files")) if fault is not None else None
        if injected is not None:
            return injected
        fake.plans.setdefault(httpx.URL(f"http://x/{course}").raw_path.decode()[1:], 0)
        return httpx.Response(201)

    def measured(rec: load_test.Recorder, summary: dict[str, Any]) -> None:
        events.append("measured")

    async def go() -> tuple[load_test.Recorder, dict[str, Any]]:
        transport = httpx.MockTransport(fake.handle)
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://api") as api,
            httpx.AsyncClient(transport=transport, base_url="http://agent") as agent,
        ):
            return await load_test.run(api, agent, upload, args, "t1", measured)

    rec, summary = asyncio.run(go())
    if "clean-up failures" in summary:
        events.append("cleaned up")
    return rec, summary, events


def always(status: int, **content: Any) -> Fault:
    """Return a fault that answers this status and content, with a new response each time."""
    return lambda _: httpx.Response(status, **content)


def test_a_503_or_an_html_504_ends_only_that_users_setup() -> None:
    """One user's view gets a 503 and another's execute an HTML 504; the rest finish."""
    fake = FakeServices()
    fake.fault("view", 0, always(503, json=BUSY))
    fake.fault("execute", 1, always(504, text=HTML_504))

    rec, summary, _ = play(fake, "--users", "3")

    by_user = {s.user: s for s in rec.setups}
    assert by_user[0].error == "view proposal: 503 service_busy"
    assert by_user[1].final_status == "504"
    assert by_user[2].final_status == "done"
    assert summary["setups"]["all records found"] == 1
    assert summary["requests"]["deliberate rejections"] == {"503 service_busy": 1}
    assert summary["clean-up failures"] == []


def test_results_are_handed_over_before_a_failing_clean_up() -> None:
    """A 503 and a timeout in clean-up are noted; the results came out first."""
    fake = FakeServices()
    fake.fault("clean-up proposal", 0, always(503, json={"error": {"code": "database_unavailable"}}))

    def second_folder_times_out(request: httpx.Request) -> httpx.Response | None:
        if "t1-010" in request.url.params["path"]:
            msg = "slow"
            raise httpx.ReadTimeout(msg, request=request)
        return None

    fake.fault("folder", "", second_folder_times_out)  # the folder delete is the run's, not a user's

    _, summary, events = play(fake, "--users", "2")

    assert events == ["measured", "cleaned up"]
    assert sorted(f.split(": ", 1)[1] for f in summary["clean-up failures"]) == [
        "ReadTimeout",
        "delete proposal 503 database_unavailable",
    ]


def test_a_retry_that_finishes_a_partial_run_is_not_a_duplicate() -> None:
    """The first run ended failed and the retry made the rest: nothing is compared."""
    fake = FakeServices(first_status="failed")

    rec, summary, _ = play(fake, "--users", "1", "--keep")

    assert rec.setups[0].duplicate_check == "skipped: first run ended failed"
    assert summary["safety"]["duplicate records on retry"] == 0
    assert summary["safety checks made"]["duplicates skipped"] == {"skipped: first run ended failed": 1}


def test_a_failed_plan_read_neither_invents_nor_hides_duplicates() -> None:
    """When either plan read fails, the duplicate check is skipped, not guessed."""
    first = FakeServices()
    first.fault("plan", 0, always(503, json=BUSY))

    rec, summary, _ = play(first, "--users", "1", "--keep")

    assert rec.setups[0].duplicate_check == "skipped: a plan read failed"
    assert summary["safety"]["duplicate records on retry"] == 0


def test_a_real_duplicate_is_counted() -> None:
    """A retry that adds a record after a run that ended done is a duplicate."""
    fake = FakeServices()

    def twice(request: httpx.Request) -> httpx.Response | None:
        if fake.executions.get("p-load-t1-00", 0) >= 1:
            fake.executions["p-load-t1-00"] += 1
            course = next(iter(fake.plans))
            fake.plans[course] += 1
            return httpx.Response(200, json={"status": "done"})
        return None

    fake.fault("execute", 0, twice)

    rec, summary, _ = play(fake, "--users", "1", "--keep")

    assert rec.setups[0].duplicate_check == "checked"
    assert summary["safety"]["duplicate records on retry"] == 1


def test_only_a_200_for_another_user_is_a_leak() -> None:
    """A 503 for the other user is an isolation check that couldn't be made, not a leak."""
    fake = FakeServices()
    fake.fault("view", "intruder", always(503, json=BUSY))

    rec, summary, _ = play(fake, "--users", "1", "--keep")

    assert summary["safety"]["proposals another user could see"] == 0
    assert rec.setups[0].isolation_check == "skipped: 503 service_busy"

    leaky = FakeServices()
    leaky.fault(
        "view",
        "intruder",
        lambda r: FakeServices._view(httpx.Request("GET", r.url, headers={"X-Dev-User": "load-t1-00"}), "p-load-t1-00"),
    )
    _, summary, _ = play(leaky, "--users", "1", "--keep")
    assert summary["safety"]["proposals another user could see"] == 1


def test_a_timeout_is_a_sample_and_ends_the_setup() -> None:
    """A turn that times out is recorded as one, and counts as an unexpected error."""
    fake = FakeServices()

    def timeout(request: httpx.Request) -> httpx.Response:
        msg = "slow"
        raise httpx.ReadTimeout(msg, request=request)

    fake.fault("turn", 0, timeout)

    rec, summary, _ = play(fake, "--users", "2", "--keep")

    assert summary["operations"]["agent turn"]["not ok"] == {"timeout": 1}
    assert summary["requests"]["timeouts"] == 1
    assert summary["requests"]["unexpected errors"] == 1
    assert {s.user: s.error for s in rec.setups}[0] == "ReadTimeout"


def test_a_turn_that_ends_on_a_limit_is_not_ok() -> None:
    """A 200 that stopped on the daily limit counts as a failed turn."""
    fake = FakeServices()
    fake.fault("turn", 0, always(200, json={"stop_reason": "daily_limit", "waited_ms": 0}))

    _, summary, _ = play(fake, "--users", "1", "--keep")

    assert summary["operations"]["agent turn"]["not ok"] == {"200 daily_limit": 1}
    assert summary["requests"]["turns that ended on a limit or failed"] == 1


def test_percentiles_are_over_ok_requests_only() -> None:
    """One 1 s turn and nine instant 429s: the p50 is 1 s, not 0."""
    rec = load_test.Recorder(t0=0.0)
    rec.samples.append(load_test.Sample("agent turn", 0, 0.0, 1.0, "ok"))
    rec.samples += [load_test.Sample("agent turn", n, 0.0, 0.0, "429 daily_limit_reached") for n in range(1, 10)]

    turn = load_test.report(rec)["operations"]["agent turn"]

    assert (turn["count"], turn["ok"], turn["p50"]) == (10, 1, 1.0)
    assert turn["not ok"] == {"429 daily_limit_reached": 9}


def test_parse_still_takes_the_defaults() -> None:
    """The command line is unchanged."""
    assert isinstance(load_test.parse(["--api", "a", "--agent", "b"]), argparse.Namespace)


def plan_reads(*reads: list[tuple[str, bool]]) -> Fault:
    """Answer each plan read in turn with these (record ID, available) items, as the API does."""
    answers = iter(reads)

    def fault(request: httpx.Request) -> httpx.Response:
        items = [{"kind": "issue", "id": rid, "available": ok} for rid, ok in next(answers)]
        return httpx.Response(200, json={"course": "c", "items": items})

    return fault


def test_an_unreadable_record_on_the_first_read_is_not_a_duplicate() -> None:
    """First read: one of two records unreadable; second: both readable. No duplicate."""
    fake = FakeServices()
    fake.fault("plan", 0, plan_reads([("i0", True), ("i1", False)], [("i0", True), ("i1", True)]))

    rec, summary, _ = play(fake, "--users", "1", "--keep")

    assert rec.setups[0].duplicate_check == "checked"
    assert summary["safety"]["duplicate records on retry"] == 0


def test_an_unreadable_extra_record_is_still_a_duplicate() -> None:
    """The retry made a third record its provider can't return right now: it is counted."""
    fake = FakeServices()
    fake.fault("plan", 0, plan_reads([("i0", True), ("i1", True)], [("i0", True), ("i1", True), ("i2", False)]))

    rec, summary, _ = play(fake, "--users", "1", "--keep")

    assert summary["safety"]["duplicate records on retry"] == 1
    assert rec.setups[0].duplicate_ids == ["i2"]
    assert summary["safety checks made"]["duplicate record IDs"] == [f"{rec.setups[0].course}: i2"]


def test_records_listed_but_unreadable_are_not_all_found() -> None:
    """Every record is listed but one couldn't be read back: it isn't counted as found."""
    fake = FakeServices()
    fake.fault("plan", 0, plan_reads([("i0", True), ("i1", False)], [("i0", True), ("i1", False)]))

    _, summary, _ = play(fake, "--users", "1", "--keep")

    assert summary["setups"]["all records found"] == 0
    assert summary["setups"]["all records listed, some unreadable"] == 1


def test_an_upload_that_fails_or_times_out_is_a_sample() -> None:
    """A 503 and a timeout on upload show in the operations, the timeouts and the error rate."""
    fake = FakeServices()
    fake.fault("upload", 0, always(503, json={"error": {"code": "provider_unavailable"}}))

    def slow(request: httpx.Request) -> httpx.Response:
        msg = "slow"
        raise httpx.ReadTimeout(msg, request=request)

    fake.fault("upload", 1, slow)

    rec, summary, _ = play(fake, "--users", "3", "--keep")

    upload = summary["operations"]["upload syllabus"]
    assert (upload["count"], upload["ok"]) == (3, 1)
    assert upload["not ok"] == {"503 provider_unavailable": 1, "timeout": 1}
    assert summary["requests"]["timeouts"] == 1
    assert summary["requests"]["unexpected errors"] == 2
    by_user = {s.user: s.error for s in rec.setups}
    assert by_user[0] == "upload syllabus: 503 provider_unavailable"
    assert by_user[1] == "ReadTimeout"
