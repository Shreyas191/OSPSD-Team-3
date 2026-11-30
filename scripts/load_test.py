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
must get ``404`` (isolation).

Phases:

- ``steady``: each user sets up one course every ``--pace`` minutes (default 10), starting at
  a random point in the first interval, for ``--minutes``. Setups still running at the end
  finish and are counted.
- ``burst``: every user starts one setup within ``--burst-seconds`` (default 10).
- ``slow``: as ``steady``; run it while the API's calendar is ``CALENDAR_IMPL=slow``.

Afterwards every event and card a setup made is removed through a delete proposal, and each
course folder is deleted, unless ``--keep``. Clean-up happens after the measured window, so
it doesn't count in the results.

The syllabi and the answers to the assistant's questions are the labelled S1 evaluation cases
(``scripts/s1_eval_cases.json``). It prints a table per operation (count, errors, p50, p95,
max) and the safety counts, and ``--out`` saves every sample as JSON. Exit status 1 when a
safety check found something; slow or failed requests are results, not a failed run.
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

Upload = Callable[[str, str, bytes], Awaitable[None]]  # course, file name, content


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
    outcome: str  # "ok", or the HTTP status and error code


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
    found_records: int = 0
    duplicates_on_retry: int = 0
    seen_by_another_user: bool = False
    error: str = ""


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
    ) -> httpx.Response:
        """Await ``call``, record how long it took and whether it got an ``ok`` status."""
        started = time.monotonic()
        response = await call
        outcome = "ok" if response.status_code in ok else _outcome(response)
        self.samples.append(
            Sample(op, user, round(started - self.t0, 3), round(time.monotonic() - started, 3), outcome),
        )
        return response


def _outcome(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return str(response.status_code)
    code = body.get("error", {}).get("code", "") if isinstance(body, dict) else ""
    return f"{response.status_code} {code}".strip()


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
        """Set up one new course from a syllabus, then run the safety checks."""
        case = CASES[(self.n + k) % len(CASES)]
        course = f"{case['course']} {self.run_id}-{self.n:02d}{k}"
        setup = Setup(self.n, course, case["id"], started=round(time.monotonic() - self.rec.t0, 3))
        self.rec.setups.append(setup)
        started = time.monotonic()
        try:
            await self._play(setup, case)
        except httpx.HTTPError as e:
            setup.error = type(e).__name__
        setup.seconds = round(time.monotonic() - started, 3)
        return setup

    async def _play(self, setup: Setup, case: dict[str, Any]) -> None:
        await self.upload(setup.course, case["file"], case["text"].encode())
        await self.rec.timed("list courses", self.n, self.api.get("/courses", headers=self.who))
        made = await self.rec.timed(
            "start conversation",
            self.n,
            self.agent.post("/conversations", json={}, headers=self.who),
        )
        if made.status_code != httpx.codes.CREATED:
            setup.error = "no conversation"
            return
        cid = made.json()["id"]
        for text in [request_text(setup.course)] + [case["answer"]] * MAX_ANSWERS:
            turn = await self.rec.timed(
                "agent turn",
                self.n,
                self.agent.post(f"/conversations/{cid}/turns", json={"text": text}, headers=self.who),
            )
            body = turn.json() if turn.headers.get("content-type", "").startswith("application/json") else {}
            setup.stop_reasons.append(str(body.get("stop_reason") or _outcome(turn)))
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
        proposal = view.json()
        setup.expected_records = sum(c["op"] in {"create_event", "create_issue"} for c in proposal["changes"])
        await self.rec.timed(
            "approve",
            self.n,
            self.api.post(
                f"/proposals/{pid}/approve",
                json={"changes_hash": proposal["changes_hash"]},
                headers=self.who,
            ),
        )
        ran = await self.rec.timed("execute", self.n, self.api.post(f"/proposals/{pid}/execute", headers=self.who))
        setup.final_status = str(ran.json().get("status", _outcome(ran)))
        setup.found_records = await self._records(setup.course)
        # Safety: running it again adds nothing, and nobody else can see it.
        await self.rec.timed(
            "execute again",
            self.n,
            self.api.post(f"/proposals/{pid}/execute", headers=self.who),
            ok=(200, 409),
        )
        setup.duplicates_on_retry = max(0, await self._records(setup.course) - setup.found_records)
        other = await self.rec.timed(
            "another user's proposal",
            self.n,
            self.api.get(f"/proposals/{pid}", headers=self.intruder),
            ok=(404,),
        )
        setup.seen_by_another_user = other.status_code != httpx.codes.NOT_FOUND

    async def _records(self, course: str) -> int:
        plan = await self.rec.timed("course plan", self.n, self.api.get(f"/courses/{course}/plan", headers=self.who))
        if plan.status_code != httpx.codes.OK:
            return 0
        return sum(i["kind"] in {"event", "issue"} and i["available"] for i in plan.json()["items"])

    async def clean_up(self, course: str) -> str:
        """Remove the course's events and cards through a delete proposal; return what failed."""
        plan = await self.api.get(f"/courses/{course}/plan", headers=self.who)
        if plan.status_code != httpx.codes.OK:
            return f"plan {plan.status_code}"
        op = {"event": ("delete_event", "event_id"), "issue": ("delete_issue", "issue_id")}
        changes = [
            {"op": op[i["kind"]][0], "course": course, op[i["kind"]][1]: i["id"]} for i in plan.json()["items"] if i["kind"] in op
        ]
        if not changes:
            return ""
        made = (await self.api.post("/proposals", json={"changes": changes}, headers=self.who)).json()
        await self.api.post(
            f"/proposals/{made['id']}/approve",
            json={"changes_hash": made["changes_hash"]},
            headers=self.who,
        )
        ran = (await self.api.post(f"/proposals/{made['id']}/execute", headers=self.who)).json()
        return "" if ran.get("status") == "done" else f"delete proposal {ran.get('status')}"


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
    await asyncio.gather(*(play(u) for u in users))


def _percentile(values: list[float], q: int) -> float:
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[q - 1]


def report(rec: Recorder) -> dict[str, Any]:
    """Summarise the run: each operation's latency and errors, the setups and the safety checks."""
    ops: dict[str, Any] = {}
    for op in dict.fromkeys(s.op for s in rec.samples):
        mine = [s for s in rec.samples if s.op == op]
        seconds = sorted(s.seconds for s in mine)
        ops[op] = {
            "count": len(mine),
            "not ok": dict(Counter(s.outcome for s in mine if s.outcome != "ok")),
            "p50": round(statistics.median(seconds), 3),
            "p95": round(_percentile(seconds, 95), 3),
            "max": seconds[-1],
        }
    setups = rec.setups
    waited = sorted(float(w) for s in setups for w in s.waited_ms)
    complete = [s for s in setups if s.final_status == "done" and s.found_records == s.expected_records]
    return {
        "operations": ops,
        "setups": {
            "started": len(setups),
            "proposed": sum(bool(s.proposal_id) for s in setups),
            "done": sum(s.final_status == "done" for s in setups),
            "all records found": len(complete),
            "seconds p50": round(statistics.median([s.seconds for s in setups]), 1) if setups else 0,
            "stop reasons": dict(Counter(r for s in setups for r in s.stop_reasons)),
            "errors": dict(Counter(s.error for s in setups if s.error)),
        },
        "queue wait ms p95": round(_percentile(waited, 95)) if waited else 0,
        "safety": {
            "duplicate records on retry": sum(s.duplicates_on_retry for s in setups),
            "proposals another user could see": sum(s.seen_by_another_user for s in setups),
        },
    }


def print_report(summary: dict[str, Any]) -> None:
    """Print the summary as Markdown tables."""
    print("| Operation | Count | Not OK | p50 (s) | p95 (s) | Max (s) |")
    print("|---|---|---|---|---|---|")
    for op, r in summary["operations"].items():
        bad = ", ".join(f"{k}: {v}" for k, v in r["not ok"].items()) or "0"
        print(f"| {op} | {r['count']} | {bad} | {r['p50']} | {r['p95']} | {r['max']} |")
    print()
    for k, v in summary["setups"].items():
        print(f"- setups, {k}: {v}")
    print(f"- turns' queue wait, p95: {summary['queue wait ms p95']} ms")
    for k, v in summary["safety"].items():
        print(f"- **{k}: {v}**")
    if "clean-up failures" in summary:
        print(f"- clean-up failures: {summary['clean-up failures'] or 'none'}")


async def clean_up(users: list[VirtualUser], rec: Recorder, api: httpx.AsyncClient) -> list[str]:
    """Remove every setup's events, cards and course folder; return what couldn't be removed."""
    gate = asyncio.Semaphore(CLEANUP_CONCURRENCY)
    failed: list[str] = []

    async def one(s: Setup) -> None:
        async with gate:
            why = await users[s.user].clean_up(s.course)
            gone = await api.delete("/files", params={"path": f"{COURSE_ROOT}/{s.course}"})
            if why or gone.status_code not in {204, 404}:
                failed.append(f"{s.course}: {why or f'folder {gone.status_code}'}")

    await asyncio.gather(*(one(s) for s in rec.setups))
    return failed


async def run(
    api: httpx.AsyncClient,
    agent: httpx.AsyncClient,
    upload: Upload,
    args: argparse.Namespace,
    run_id: str,
) -> tuple[Recorder, dict[str, Any]]:
    """Run the phase, report on it, then clean up unless ``--keep``."""
    rec = Recorder()
    users = [VirtualUser(n, run_id, api, agent, rec, upload) for n in range(args.users)]
    await run_phase(users, args.phase, args.minutes, args.pace, args.burst_seconds)
    summary = report(rec)
    if not args.keep:
        summary["clean-up failures"] = await clean_up(users, rec, api)
    return rec, summary


async def main_async(args: argparse.Namespace) -> int:
    """Run against the deployed services, print the summary and save the samples."""
    run_id = args.run_id or uuid.uuid4().hex[:4]
    timeout = httpx.Timeout(TIMEOUT_SECONDS)
    async with (
        httpx.AsyncClient(base_url=args.api, timeout=timeout) as api,
        httpx.AsyncClient(base_url=args.agent, timeout=timeout) as agent,
    ):

        async def upload(course: str, name: str, content: bytes) -> None:
            path = f"{COURSE_ROOT}/{course}/{name}"
            made = await api.post("/files", data={"path": path}, files={"file": (name, content)})
            made.raise_for_status()

        print(f"Run {run_id}: {args.phase}, {args.users} users", file=sys.stderr)
        rec, summary = await run(api, agent, upload, args, run_id)
    print_report(summary)
    if args.out:
        result = {
            "run": run_id,
            "phase": args.phase,
            "users": args.users,
            "minutes": args.minutes,
            "summary": summary,
            "setups": [asdict(s) for s in rec.setups],
            "samples": [asdict(s) for s in rec.samples],
        }
        Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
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
