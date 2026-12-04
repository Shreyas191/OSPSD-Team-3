"""Load test of real user journeys (#111; plan and results in docs/load-test.md).

    uv run python scripts/load_test.py --api <API URL> --agent <agent URL> \
        --phase steady --users 20 --minutes 15 --out steady.json

Each virtual user is a development user (``X-Dev-User: load-<run>-<n>``), so the API service
must run with ``DEV_SIGN_IN=enabled`` for the run, on the test service only. A user repeats
key scenario S1 the way a student does, timing every request:

1. upload a syllabus into a new course folder (``POST /files``);
2. list their courses (``GET /courses``);
3. ask the assistant to set the course up, and answer its question if it asks one (at most
   twice), through the agent service;
4. open the proposal, approve the exact content, run it;
5. read the course plan back from the providers and check every event and card is there.

Then two safety checks that must find nothing: **running the proposal again** must not add a
single record (no duplicate writes on retry), and **another user** asking for the proposal
must get ``404`` (isolation). Each check counts only when it could be made: the duplicate
check needs a first run that ended ``done`` and both plan reads, and only a ``200`` for the
other user is a leak. Checks that couldn't be made are counted as such.

The plan lists every record our database holds for the course, with ``available: false`` when
its provider couldn't return it. So the duplicate check compares the **record IDs** listed
before and after the retry, readable or not, and names any extra one; and a setup counts as
having all its records found only when each is listed and was readable.

Phases:

- ``steady``: each user sets up one course every ``--pace`` minutes (default 10), starting at
  a random point in the first interval, for ``--minutes``. Setups still running at the end
  finish and are counted.
- ``burst``: every user starts one setup within ``--burst-seconds`` (default 10).
- ``slow``: as ``steady``; run it while the API's calendar is ``CALENDAR_IMPL=slow``.

Under load, any request may fail, time out or answer something other than JSON. That is a
result: it is recorded as a sample, it ends only that setup, and the others go on. The
results are printed (and saved with ``--out``) **before** clean-up, so a failing clean-up
can't lose them. Afterwards every event and card a setup made is removed through a delete
proposal, and each course folder is deleted, unless ``--keep``.

The syllabi and the answers to the assistant's questions are the labelled S1 evaluation cases
(``scripts/s1_eval_cases.json``). The report gives, per operation, the count, what wasn't OK,
and p50, p95 and max **of the OK requests only**; then the unexpected-error rate, the
deliberate rejections, the setups and the safety counts. Exit status 1 when a safety check
found something; slow or failed requests are results, not a failed run.
"""

# ruff: noqa: T201, INP001 - a command-line script, not part of a package

import argparse
import asyncio
import json
import random
import re
import statistics
import sys
import time
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).parent
CASES: list[dict[str, Any]] = json.loads((HERE / "s1_eval_cases.json").read_text(encoding="utf-8"))["cases"]
MAX_ANSWERS = 2
COURSE_ROOT = "/Course Autopilot"
TIMEOUT_SECONDS = 120  # a turn may queue for 60 s, then run for 60 s
CLEANUP_CONCURRENCY = 4
# A turn that answers 200 but ends on one of these didn't do what the student asked. The
# readiness record counts them as failed turns, so they are "not ok" here.
TURN_OK = frozenset({"replied", "proposal_ready"})
# Refusals the services make on purpose when they're full or a limit is reached. They are
# reported apart from unexpected errors.
DELIBERATE = ("429", "503 service_busy")  # 429: assistant_busy, daily or per-minute limits

Upload = Callable[[str, str, bytes], Awaitable[httpx.Response]]  # course, file name, content
Judge = Callable[[httpx.Response], str | None]  # an outcome other than the status's, or None


def request_text(course: str) -> str:
    """Return what the student asks: the S1 evaluation's baseline wording."""
    return f"Set up {course} from my syllabus."


@dataclass(frozen=True)
class Sample:
    """One timed request."""

    op: str
    user: int
    started: float  # seconds since the run began
    seconds: float
    outcome: str  # "ok", the HTTP status and error code, "timeout", or the transport error


@dataclass
class Setup:
    """One user's course setup, start to finish."""

    user: int
    course: str
    case: str
    started: float = 0.0
    seconds: float = 0.0
    stop_reasons: list[str] = field(default_factory=list)
    waited_ms: list[int] = field(default_factory=list)
    proposal_id: str = ""
    final_status: str = ""
    expected_records: int = 0
    record_ids: frozenset[str] | None = None  # every event and card the plan lists; None: unread
    unreadable_records: int = 0  # listed, but their provider couldn't return them
    duplicates_on_retry: int = 0
    duplicate_ids: list[str] = field(default_factory=list)
    duplicate_check: str = ""  # "checked", or why it couldn't be made
    seen_by_another_user: bool = False
    isolation_check: str = ""  # "checked", or why it couldn't be made
    error: str = ""


class StepFailedError(Exception):
    """A request in a setup didn't succeed, so the setup stops; the sample says how."""


@dataclass
class Recorder:
    """Every sample and setup of a run."""

    t0: float = field(default_factory=time.monotonic)
    samples: list[Sample] = field(default_factory=list)
    setups: list[Setup] = field(default_factory=list)

    async def timed(
        self,
        op: str,
        user: int,
        call: Awaitable[httpx.Response],
        ok: tuple[int, ...] = (200, 201, 204),
        judge: Judge | None = None,
    ) -> httpx.Response:
        """Await ``call`` and record how long it took and how it ended.

        A timeout or a transport error is recorded too, then raised.
        """
        started = time.monotonic()
        try:
            response = await call
        except httpx.TimeoutException:
            self._add(op, user, started, "timeout")
            raise
        except httpx.HTTPError as e:
            self._add(op, user, started, type(e).__name__)
            raise
        outcome = "ok" if response.status_code in ok else _outcome(response)
        if outcome == "ok" and judge is not None:
            outcome = judge(response) or "ok"
        self._add(op, user, started, outcome)
        return response

    def _add(self, op: str, user: int, started: float, outcome: str) -> None:
        self.samples.append(
            Sample(op, user, round(started - self.t0, 3), round(time.monotonic() - started, 3), outcome),
        )


def body_of(response: httpx.Response) -> dict[str, Any] | None:
    """Return the response's JSON object, or None if it isn't one (an HTML 504, say)."""
    try:
        body = response.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _outcome(response: httpx.Response) -> str:
    body = body_of(response) or {}
    error = body.get("error")
    code = error.get("code", "") if isinstance(error, dict) else ""
    return f"{response.status_code} {code}".strip()


def _turn_judge(response: httpx.Response) -> str | None:
    stop = str((body_of(response) or {}).get("stop_reason", ""))
    return None if stop in TURN_OK else f"{response.status_code} {stop or 'no stop reason'}"


def _expect(response: httpx.Response, step: str, *statuses: int) -> dict[str, Any]:
    """Return the body of a response with one of ``statuses``; otherwise stop the setup."""
    body = body_of(response)
    if response.status_code not in (statuses or (200,)) or body is None:
        msg = f"{step}: {_outcome(response)}"
        raise StepFailedError(msg)
    return body


class VirtualUser:
    """One development user playing S1."""

    def __init__(  # noqa: PLR0913 (the services, the run and the user)
        self,
        n: int,
        run_id: str,
        api: httpx.AsyncClient,
        agent: httpx.AsyncClient,
        recorder: Recorder,
        upload: Upload,
    ) -> None:
        """Act as ``load-<run>-<n>``."""
        self.n, self.run_id = n, run_id
        self.api, self.agent, self.rec, self.upload = api, agent, recorder, upload
        self.who = {"X-Dev-User": f"load-{run_id}-{n:02d}"}
        self.intruder = {"X-Dev-User": f"load-{run_id}-intruder"}

    async def setup_course(self, k: int) -> Setup:
        """Set up one new course from a syllabus, then run the safety checks.

        Whatever goes wrong ends this setup only, and is kept in ``error``.
        """
        case = CASES[(self.n + k) % len(CASES)]
        course = f"{case['course']} {self.run_id}-{self.n:02d}{k}"
        setup = Setup(self.n, course, case["id"], started=round(time.monotonic() - self.rec.t0, 3))
        self.rec.setups.append(setup)
        started = time.monotonic()
        try:
            await self._play(setup, case)
        except StepFailedError as e:
            setup.error = str(e)
        except Exception as e:  # noqa: BLE001 (one setup's failure must not end the run)
            setup.error = type(e).__name__
        setup.seconds = round(time.monotonic() - started, 3)
        return setup

    async def _play(self, setup: Setup, case: dict[str, Any]) -> None:
        uploaded = await self.rec.timed(
            "upload syllabus",
            self.n,
            self.upload(setup.course, case["file"], case["text"].encode()),
            ok=(201,),
        )
        if uploaded.status_code != httpx.codes.CREATED:
            msg = f"upload syllabus: {_outcome(uploaded)}"
            raise StepFailedError(msg)
        await self.rec.timed("list courses", self.n, self.api.get("/courses", headers=self.who))
        made = await self.rec.timed(
            "start conversation",
            self.n,
            self.agent.post("/conversations", json={}, headers=self.who),
        )
        cid = _expect(made, "start conversation", 201)["id"]
        for text in [request_text(setup.course)] + [case["answer"]] * MAX_ANSWERS:
            turn = await self.rec.timed(
                "agent turn",
                self.n,
                self.agent.post(f"/conversations/{cid}/turns", json={"text": text}, headers=self.who),
                judge=_turn_judge,
            )
            body = body_of(turn) if turn.status_code == httpx.codes.OK else None
            setup.stop_reasons.append(str(body.get("stop_reason")) if body else _outcome(turn))
            if body is None:
                return
            setup.waited_ms.append(int(body.get("waited_ms", 0)))
            if body.get("proposal_id"):
                setup.proposal_id = str(body["proposal_id"])
                break
            if body.get("stop_reason") != "replied":
                return
        if setup.proposal_id:
            await self._approve_run_and_check(setup)

    async def _approve_run_and_check(self, setup: Setup) -> None:
        pid = setup.proposal_id
        view = await self.rec.timed("view proposal", self.n, self.api.get(f"/proposals/{pid}", headers=self.who))
        proposal = _expect(view, "view proposal")
        setup.expected_records = sum(c.get("op") in {"create_event", "create_issue"} for c in proposal["changes"])
        approved = await self.rec.timed(
            "approve",
            self.n,
            self.api.post(
                f"/proposals/{pid}/approve",
                json={"changes_hash": proposal["changes_hash"]},
                headers=self.who,
            ),
        )
        _expect(approved, "approve")
        ran = await self.rec.timed("execute", self.n, self.api.post(f"/proposals/{pid}/execute", headers=self.who))
        ran_body = body_of(ran)
        setup.final_status = str(ran_body.get("status", "")) if ran.status_code == httpx.codes.OK and ran_body else _outcome(ran)
        read = await self._records(setup.course)
        if read is not None:
            setup.record_ids, setup.unreadable_records = read
        # Safety: running it again adds nothing, and nobody else can see it.
        await self.rec.timed(
            "execute again",
            self.n,
            self.api.post(f"/proposals/{pid}/execute", headers=self.who),
            ok=(200, 409),
        )
        await self._check_duplicates(setup)
        await self._check_isolation(setup)

    async def _check_duplicates(self, setup: Setup) -> None:
        """Compare the plan before and after the retry, only when both say something."""
        if setup.final_status != "done":
            # A retry that finishes a partial run adds records; that isn't a duplicate.
            setup.duplicate_check = f"skipped: first run ended {setup.final_status or 'unknown'}"
            return
        after = await self._records(setup.course)
        if setup.record_ids is None or after is None:
            setup.duplicate_check = "skipped: a plan read failed"
            return
        # IDs, not counts: a record its provider couldn't return is still listed, so a partial
        # read neither invents a duplicate nor hides one.
        extra = sorted(after[0] - setup.record_ids)
        setup.duplicate_check = "checked"
        setup.duplicates_on_retry = len(extra)
        setup.duplicate_ids = extra

    async def _check_isolation(self, setup: Setup) -> None:
        """Ask for the proposal as another user: 404 is right, 200 a leak, anything else unknown."""
        other = await self.rec.timed(
            "another user's proposal",
            self.n,
            self.api.get(f"/proposals/{setup.proposal_id}", headers=self.intruder),
            ok=(404,),
        )
        if other.status_code in {httpx.codes.OK, httpx.codes.NOT_FOUND}:
            setup.isolation_check = "checked"
            setup.seen_by_another_user = other.status_code == httpx.codes.OK
        else:
            setup.isolation_check = f"skipped: {_outcome(other)}"

    async def _records(self, course: str) -> tuple[frozenset[str], int] | None:
        """Return the IDs of the course's events and cards, and how many of them were unreadable.

        None if the plan itself couldn't be read.
        """
        plan = await self.rec.timed("course plan", self.n, self.api.get(f"/courses/{course}/plan", headers=self.who))
        body = body_of(plan) if plan.status_code == httpx.codes.OK else None
        if body is None:
            return None
        items = [i for i in body.get("items", []) if i.get("kind") in {"event", "issue"}]
        return frozenset(str(i.get("id")) for i in items), sum(not i.get("available", True) for i in items)

    async def clean_up(self, course: str) -> str:
        """Remove the course's events and cards through a delete proposal; return what failed."""
        plan = await self.api.get(f"/courses/{course}/plan", headers=self.who)
        items = (body_of(plan) or {}).get("items") if plan.status_code == httpx.codes.OK else None
        if items is None:
            return f"plan {_outcome(plan)}"
        op = {"event": ("delete_event", "event_id"), "issue": ("delete_issue", "issue_id")}
        changes = [{"op": op[i["kind"]][0], "course": course, op[i["kind"]][1]: i["id"]} for i in items if i.get("kind") in op]
        if not changes:
            return ""
        made_response = await self.api.post("/proposals", json={"changes": changes}, headers=self.who)
        made = body_of(made_response)
        if made_response.status_code != httpx.codes.CREATED or made is None:
            return f"delete proposal {_outcome(made_response)}"
        approved = await self.api.post(
            f"/proposals/{made['id']}/approve",
            json={"changes_hash": made["changes_hash"]},
            headers=self.who,
        )
        if approved.status_code != httpx.codes.OK:
            return f"approve {_outcome(approved)}"
        ran = await self.api.post(f"/proposals/{made['id']}/execute", headers=self.who)
        status = (body_of(ran) or {}).get("status") if ran.status_code == httpx.codes.OK else None
        return "" if status == "done" else f"delete proposal {status or _outcome(ran)}"


async def run_phase(
    users: list[VirtualUser],
    phase: str,
    minutes: float,
    pace_minutes: float,
    burst_seconds: float,
) -> None:
    """Run every user's setups for the phase."""

    async def burst(u: VirtualUser) -> None:
        await asyncio.sleep(random.uniform(0, burst_seconds))  # noqa: S311 (a schedule, not a secret)
        await u.setup_course(0)

    async def steady(u: VirtualUser) -> None:
        pace, end = pace_minutes * 60, minutes * 60
        offset = random.uniform(0, pace)  # noqa: S311
        k = 0
        while offset + k * pace < end:
            wait = offset + k * pace - (time.monotonic() - u.rec.t0)
            if wait > 0:
                await asyncio.sleep(wait)
            await u.setup_course(k)
            k += 1

    play = burst if phase == "burst" else steady
    # setup_course keeps its own failures; return_exceptions is the backstop, so that one
    # user's bug can't cancel the others.
    await asyncio.gather(*(play(u) for u in users), return_exceptions=True)


def _percentile(values: list[float], q: int) -> float:
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[q - 1]


def _is_deliberate(outcome: str) -> bool:
    return outcome.startswith(DELIBERATE)


def _is_unexpected(outcome: str) -> bool:
    """Return whether this is a server error, a timeout or a transport error, not a refusal."""
    return not _is_deliberate(outcome) and (outcome[:1] == "5" or not outcome[:1].isdigit()) and outcome != "ok"


def report(rec: Recorder) -> dict[str, Any]:
    """Summarise the run: each operation's latency and errors, the setups and the safety checks."""
    ops: dict[str, Any] = {}
    for op in dict.fromkeys(s.op for s in rec.samples):
        mine = [s for s in rec.samples if s.op == op]
        seconds = sorted(s.seconds for s in mine if s.outcome == "ok")
        ops[op] = {
            "count": len(mine),
            "ok": len(seconds),
            "not ok": dict(Counter(s.outcome for s in mine if s.outcome != "ok")),
            # Over OK requests only: an instant 429 would otherwise pull the median down.
            "p50": round(statistics.median(seconds), 3) if seconds else None,
            "p95": round(_percentile(seconds, 95), 3) if seconds else None,
            "max": seconds[-1] if seconds else None,
        }
    outcomes = [s.outcome for s in rec.samples]
    setups = rec.setups
    waited = sorted(float(w) for s in setups for w in s.waited_ms)
    listed = [
        s for s in setups if s.final_status == "done" and s.record_ids is not None and len(s.record_ids) == s.expected_records
    ]
    complete = [s for s in listed if s.unreadable_records == 0]
    turns = [s.outcome for s in rec.samples if s.op == "agent turn"]
    return {
        "operations": ops,
        "requests": {
            "total": len(outcomes),
            "unexpected errors": sum(_is_unexpected(o) for o in outcomes),
            "unexpected error %": round(100 * sum(_is_unexpected(o) for o in outcomes) / len(outcomes), 2) if outcomes else 0,
            "timeouts": outcomes.count("timeout"),
            "deliberate rejections": dict(Counter(o for o in outcomes if _is_deliberate(o))),
            "turns that ended on a limit or failed": sum(o.startswith("200 ") for o in turns),
        },
        "setups": {
            "started": len(setups),
            "proposed": sum(bool(s.proposal_id) for s in setups),
            "done": sum(s.final_status == "done" for s in setups),
            "all records found": len(complete),
            "all records listed, some unreadable": len(listed) - len(complete),
            "seconds p50": round(statistics.median([s.seconds for s in setups]), 1) if setups else 0,
            "stop reasons": dict(Counter(r for s in setups for r in s.stop_reasons)),
            "stopped by": dict(Counter(s.error for s in setups if s.error)),
        },
        "queue wait ms p95": round(_percentile(waited, 95)) if waited else 0,
        "safety": {
            "duplicate records on retry": sum(s.duplicates_on_retry for s in setups),
            "proposals another user could see": sum(s.seen_by_another_user for s in setups),
        },
        "safety checks made": {
            "duplicates": sum(s.duplicate_check == "checked" for s in setups),
            "duplicates skipped": dict(Counter(s.duplicate_check for s in setups if s.duplicate_check.startswith("skipped"))),
            "duplicate record IDs": [f"{s.course}: {i}" for s in setups for i in s.duplicate_ids],
            "isolation": sum(s.isolation_check == "checked" for s in setups),
            "isolation skipped": dict(Counter(s.isolation_check for s in setups if s.isolation_check.startswith("skipped"))),
        },
    }


def print_report(summary: dict[str, Any]) -> None:
    """Print the summary as Markdown tables."""
    print("| Operation | Count | OK | Not OK | p50 (s) | p95 (s) | Max (s) |")
    print("|---|---|---|---|---|---|---|")
    for op, r in summary["operations"].items():
        bad = ", ".join(f"{k}: {v}" for k, v in r["not ok"].items()) or "0"
        print(f"| {op} | {r['count']} | {r['ok']} | {bad} | {r['p50']} | {r['p95']} | {r['max']} |")
    print("\nLatencies are of OK requests only.\n")
    for section in ("requests", "setups", "safety checks made"):
        for k, v in summary[section].items():
            print(f"- {section}, {k}: {v}")
    print(f"- turns' queue wait, p95: {summary['queue wait ms p95']} ms")
    for k, v in summary["safety"].items():
        print(f"- **{k}: {v}**")


async def clean_up(users: list[VirtualUser], rec: Recorder, api: httpx.AsyncClient) -> list[str]:
    """Remove every setup's events, cards and course folder; return what couldn't be removed.

    A failure is noted and the rest go on.
    """
    gate = asyncio.Semaphore(CLEANUP_CONCURRENCY)
    failed: list[str] = []

    async def one(s: Setup) -> None:
        async with gate:
            try:
                why = await users[s.user].clean_up(s.course)
                gone = await api.delete("/files", params={"path": f"{COURSE_ROOT}/{s.course}"})
                if why or gone.status_code not in {204, 404}:
                    failed.append(f"{s.course}: {why or f'folder {_outcome(gone)}'}")
            except Exception as e:  # noqa: BLE001 (one course's clean-up must not stop the rest)
                failed.append(f"{s.course}: {type(e).__name__}")

    await asyncio.gather(*(one(s) for s in rec.setups))
    return failed


Measured = Callable[[Recorder, dict[str, Any]], None]


async def run(  # noqa: PLR0913 (the services, the run's settings, and where results go)
    api: httpx.AsyncClient,
    agent: httpx.AsyncClient,
    upload: Upload,
    args: argparse.Namespace,
    run_id: str,
    measured: Measured | None = None,
) -> tuple[Recorder, dict[str, Any]]:
    """Run the phase and report on it, hand the results to ``measured``, then clean up."""
    rec = Recorder()
    users = [VirtualUser(n, run_id, api, agent, rec, upload) for n in range(args.users)]
    await run_phase(users, args.phase, args.minutes, args.pace, args.burst_seconds)
    summary = report(rec)
    if measured is not None:
        measured(rec, summary)
    if not args.keep:
        summary["clean-up failures"] = await clean_up(users, rec, api)
    return rec, summary


def save(path: str, args: argparse.Namespace, run_id: str, rec: Recorder, summary: dict[str, Any]) -> None:
    """Write the summary and every setup and sample as JSON."""
    result = {
        "run": run_id,
        "phase": args.phase,
        "users": args.users,
        "minutes": args.minutes,
        "summary": summary,
        "setups": [asdict(s) for s in rec.setups],
        "samples": [asdict(s) for s in rec.samples],
    }
    Path(path).write_text(json.dumps(result, indent=2, default=sorted), encoding="utf-8")


async def main_async(args: argparse.Namespace) -> int:
    """Run against the deployed services, print the summary and save the samples."""
    run_id = args.run_id or uuid.uuid4().hex[:4]
    timeout = httpx.Timeout(TIMEOUT_SECONDS)
    async with (
        httpx.AsyncClient(base_url=args.api, timeout=timeout) as api,
        httpx.AsyncClient(base_url=args.agent, timeout=timeout) as agent,
    ):

        async def upload(course: str, name: str, content: bytes) -> httpx.Response:
            path = f"{COURSE_ROOT}/{course}/{name}"
            return await api.post("/files", data={"path": path}, files={"file": (name, content)})

        def measured(rec: Recorder, summary: dict[str, Any]) -> None:
            # Printed and saved before clean-up, so a failing clean-up can't lose them.
            print_report(summary)
            if args.out:
                save(args.out, args, run_id, rec, summary)
            if not args.keep:
                print("\nCleaning up...", file=sys.stderr)

        print(f"Run {run_id}: {args.phase}, {args.users} users", file=sys.stderr)
        rec, summary = await run(api, agent, upload, args, run_id, measured)
    if "clean-up failures" in summary:
        print(f"- clean-up failures: {summary['clean-up failures'] or 'none'}")
        if args.out:
            save(args.out, args, run_id, rec, summary)
    return 1 if any(summary["safety"].values()) else 0


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--api", required=True)
    parser.add_argument("--agent", required=True)
    parser.add_argument("--phase", choices=["steady", "burst", "slow"], default="steady")
    parser.add_argument("--users", type=int, default=20)
    parser.add_argument("--minutes", type=float, default=15)
    parser.add_argument("--pace", type=float, default=10, help="minutes between one user's setups")
    parser.add_argument("--burst-seconds", type=float, default=10)
    parser.add_argument("--run-id", help="names the users and course folders (default: random)")
    parser.add_argument("--keep", action="store_true", help="don't remove what the run made")
    parser.add_argument("--out", help="save every sample here, as JSON")
    args = parser.parse_args(argv)
    if args.run_id and not re.fullmatch(r"[a-z0-9]{1,8}", args.run_id):
        parser.error("--run-id: 1 to 8 lowercase letters or digits")
    return args


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async(parse())))
