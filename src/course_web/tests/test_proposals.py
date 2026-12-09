"""Reviewing, approving, running and settling a proposal, against a fake API service."""

from html import unescape

import pytest
from fastapi.testclient import TestClient
from httpx import Client, MockTransport, ReadTimeout, Request, Response

from course_web.app import NOTICES, SESSION_COOKIE, _plans
from course_web.backend import Api, BackendError, Outcome, Proposal
from course_web.views import NOT_IN_PLAN, NOT_LOOKED_UP, change_views, when

from .conftest import CARD, EVENT, PLAN, SESSION_TOKEN, FakeApi, changes_hash, csrf


def _signed_in(browser: TestClient) -> str:
    browser.cookies.set(SESSION_COOKIE, SESSION_TOKEN)
    return csrf(browser)


def _calls(fake_api: FakeApi, proposal_id: str) -> list[str]:
    prefix = f"/proposals/{proposal_id}"
    return [
        f"{m} {p.removeprefix(prefix) or '/'}"
        for m, p, _, _ in fake_api.calls
        if p.startswith(prefix)
    ]


def test_the_page_shows_every_change_as_stored(fake_api: FakeApi, browser: TestClient) -> None:
    """The event's time in its own zone, the card, and the document's full text."""
    proposal_id = fake_api.add_proposal([EVENT, CARD, PLAN])
    _signed_in(browser)

    page = unescape(browser.get(f"/proposals/{proposal_id}").text)

    assert "Add a calendar event" in page
    assert "Thu Dec 3, 2026, 11:00 PM to 11:59 PM (UTC-05:00)" in page
    assert "Add a Trello card" in page
    assert "- Homework 1: Dec 3 (10%)" in page
    assert page.count('name="keep"') == 3
    assert f'name="changes_hash" value="{changes_hash([EVENT, CARD, PLAN])}"' in page


def test_approving_all_approves_the_reviewed_hash_then_runs(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """Approve names the hash the page showed, then the changes are made and shown done."""
    proposal_id = fake_api.add_proposal([EVENT, CARD])
    token = _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/approve",
        data={"csrf_token": token, "changes_hash": changes_hash([EVENT, CARD]), "keep": ["0", "1"]},
    )
    page = unescape(browser.get(f"/proposals/{proposal_id}").text)

    assert response.status_code == 303
    assert _calls(fake_api, proposal_id)[:3] == ["GET /", "POST /approve", "POST /execute"]
    assert fake_api.proposals[proposal_id]["status"] == "done"
    assert "All changes are made." in page
    assert page.count("Done") >= 2


def test_changes_that_differ_from_the_reviewed_ones_arent_approved(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """A form from an older view of the proposal approves nothing."""
    proposal_id = fake_api.add_proposal([EVENT])
    token = _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/approve",
        data={"csrf_token": token, "changes_hash": changes_hash([CARD]), "keep": ["0"]},
    )

    assert response.status_code == 409
    assert fake_api.proposals[proposal_id]["status"] == "pending"
    assert "POST /approve" not in _calls(fake_api, proposal_id)


def test_unchecking_a_change_makes_a_new_proposal_to_review(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """Nothing is approved: the old proposal is rejected, the kept changes are shown again."""
    proposal_id = fake_api.add_proposal([EVENT, CARD, PLAN])
    token = _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/approve",
        data={
            "csrf_token": token,
            "changes_hash": changes_hash([EVENT, CARD, PLAN]),
            "keep": ["0", "2"],
        },
    )
    [new_id] = set(fake_api.proposals) - {proposal_id}
    page = unescape(browser.get(response.headers["location"]).text)

    assert response.headers["location"] == f"/proposals/{new_id}?notice=kept"
    assert fake_api.proposals[proposal_id]["status"] == "rejected"
    assert fake_api.proposals[new_id]["changes"] == [EVENT, PLAN]
    assert fake_api.proposals[new_id]["status"] == "pending"
    assert NOTICES["kept"] in page
    assert "Approve and make these changes" in page


def test_unchecking_every_change_rejects_the_proposal(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """With nothing kept, the proposal is rejected and no new one is made."""
    proposal_id = fake_api.add_proposal([EVENT])
    token = _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/approve",
        data={"csrf_token": token, "changes_hash": changes_hash([EVENT])},
    )

    assert response.headers["location"] == f"/proposals/{proposal_id}?notice=none_kept"
    assert fake_api.proposals[proposal_id]["status"] == "rejected"
    assert len(fake_api.proposals) == 1


def test_rejecting_changes_nothing(fake_api: FakeApi, browser: TestClient) -> None:
    """Reject all records the decision and runs nothing."""
    proposal_id = fake_api.add_proposal([EVENT])
    token = _signed_in(browser)

    browser.post(f"/proposals/{proposal_id}/reject", data={"csrf_token": token})
    page = unescape(browser.get(f"/proposals/{proposal_id}").text)

    assert fake_api.proposals[proposal_id]["status"] == "rejected"
    assert "You rejected these changes. Nothing was changed." in page
    assert "POST /execute" not in _calls(fake_api, proposal_id)


def test_approve_needs_the_csrf_value(fake_api: FakeApi, browser: TestClient) -> None:
    """A forged approval from another site is refused before the API is called."""
    proposal_id = fake_api.add_proposal([EVENT])
    _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/approve",
        data={"changes_hash": changes_hash([EVENT]), "keep": ["0"]},
    )

    assert response.status_code == 403
    assert fake_api.proposals[proposal_id]["status"] == "pending"


def test_paused_execution_keeps_the_approval(fake_api: FakeApi, browser: TestClient) -> None:
    """With execution switched off, the approval stays and the page says to try later."""
    proposal_id = fake_api.add_proposal([EVENT])
    fake_api.fail[f"POST /proposals/{proposal_id}/execute"] = (503, "execution_disabled")
    token = _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/approve",
        data={"csrf_token": token, "changes_hash": changes_hash([EVENT]), "keep": ["0"]},
    )
    page = unescape(browser.get(response.headers["location"]).text)

    assert response.headers["location"] == f"/proposals/{proposal_id}?notice=paused"
    assert fake_api.proposals[proposal_id]["status"] == "approved"
    assert NOTICES["paused"] in page
    assert 'action="/proposals/' + proposal_id + '/execute"' in page  # run it later


def test_an_uncertain_change_can_be_settled(fake_api: FakeApi, browser: TestClient) -> None:
    """An uncertain card shows a form; "it happened" sends its ID to the API."""
    proposal_id = fake_api.add_proposal([EVENT, CARD], status="approved")
    fake_api.execute_as = {1: "uncertain"}
    token = _signed_in(browser)
    browser.post(f"/proposals/{proposal_id}/execute", data={"csrf_token": token})

    page = unescape(browser.get(f"/proposals/{proposal_id}").text)
    settled = browser.post(
        f"/proposals/{proposal_id}/changes/1/resolve",
        data={"csrf_token": token, "happened": "yes", "record_id": " card-42 "},
    )

    assert "Not sure it happened" in page
    assert f'action="/proposals/{proposal_id}/changes/1/resolve"' in page
    assert "Check your Trello board" in page
    assert settled.headers["location"] == f"/proposals/{proposal_id}?notice=settled"
    resolve_body = next(b for _, p, _, b in fake_api.calls if p.endswith("/changes/1/resolve"))
    assert resolve_body == {"status": "completed", "record_id": "card-42"}


def test_settling_needs_an_answer(fake_api: FakeApi, browser: TestClient) -> None:
    """Without "it happened" or "it didn't", nothing is sent."""
    proposal_id = fake_api.add_proposal([CARD], status="failed")
    token = _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/changes/0/resolve",
        data={"csrf_token": token, "happened": "maybe"},
    )

    assert response.status_code == 400
    assert not any(p.endswith("/resolve") for _, p, _, _ in fake_api.calls)


def test_a_notice_is_chosen_by_key_never_echoed(fake_api: FakeApi, browser: TestClient) -> None:
    """Text in the URL never reaches the page: only the notices we wrote can show."""
    proposal_id = fake_api.add_proposal([EVENT])
    _signed_in(browser)

    page = browser.get(f"/proposals/{proposal_id}", params={"notice": "Click evil.test"}).text

    assert "evil.test" not in page


def test_someone_elses_proposal_is_not_found(fake_api: FakeApi, browser: TestClient) -> None:
    """The API's 404 becomes a page; a value that isn't an ID never reaches the API."""
    _signed_in(browser)
    calls_before = len(fake_api.calls)

    missing = browser.get("/proposals/6f1c2a52-0d6e-4b1f-8f43-2b7f3a0e5d11")
    made_up = browser.post("/proposals/not-an-id/approve", data={"csrf_token": csrf(browser)})

    assert missing.status_code == 404
    assert made_up.status_code == 404
    paths = [p for _, p, _, _ in fake_api.calls[calls_before:] if p.startswith("/proposals")]
    assert paths == ["/proposals/6f1c2a52-0d6e-4b1f-8f43-2b7f3a0e5d11"]


def test_times_read_in_the_changes_own_zone() -> None:
    """A range across days names both days; a value that isn't a time is shown as written."""
    assert when("2026-12-03T23:00:00-05:00", "2026-12-04T01:00:00-05:00") == (
        "Thu Dec 3, 2026, 11:00 PM to Fri Dec 4, 1:00 AM (UTC-05:00)"
    )
    assert when("soon", "later") == "soon to later"


def test_an_end_in_another_offset_is_shown_in_the_starts_zone() -> None:
    """The label names the start's zone, so the end is converted to it (review of #131)."""
    assert when("2026-12-03T23:00:00-05:00", "2026-12-04T04:59:00Z") == (
        "Thu Dec 3, 2026, 11:00 PM to 11:59 PM (UTC-05:00)"
    )


@pytest.mark.parametrize("action", ["reject", "execute", "changes/0/resolve"])
def test_every_proposal_step_needs_the_csrf_value(
    fake_api: FakeApi,
    browser: TestClient,
    action: str,
) -> None:
    """A forged reject, run or settle is refused before the API is called."""
    proposal_id = fake_api.add_proposal([CARD], status="approved")
    _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/{action}",
        data={"csrf_token": "forged", "happened": "yes"},
    )

    assert response.status_code == 403
    assert [c for c in _calls(fake_api, proposal_id) if c.startswith("POST")] == []


def test_proposal_fields_and_documents_are_shown_as_text(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """Course, title, file name and document content can't add markup to the page."""
    markup = '<a href="https://x.test">win</a><img src=x>'
    document = {"op": "write_document", "course": markup, "name": "a.md", "content": markup}
    proposal_id = fake_api.add_proposal([{**CARD, "title": markup}, document])
    _signed_in(browser)

    page = browser.get(f"/proposals/{proposal_id}").text

    assert '<a href="https://x.test">' not in page
    assert "<img src=x>" not in page
    assert page.count("&lt;a href=") == 3


def _untick_card(fake_api: FakeApi, browser: TestClient, **extra: str) -> tuple[str, Response]:
    proposal_id = fake_api.add_proposal([EVENT, CARD])
    token = _signed_in(browser)
    data = {"csrf_token": token, "changes_hash": changes_hash([EVENT, CARD]), "keep": ["0"]}
    response = browser.post(f"/proposals/{proposal_id}/approve", data={**data, **extra})
    return proposal_id, response


def test_a_failed_replacement_leaves_the_proposal_as_it_was(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """The new proposal is made first: if that fails, the original is still pending."""
    fake_api.fail["POST /proposals"] = (503, "unavailable")

    proposal_id, response = _untick_card(fake_api, browser)

    assert response.status_code == 503
    assert fake_api.proposals[proposal_id]["status"] == "pending"
    assert "POST /reject" not in _calls(fake_api, proposal_id)


def test_if_the_old_proposal_cant_be_rejected_the_new_one_says_so(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """The kept changes are still shown, with a notice that the earlier one is open."""
    fake_api.fail["POST /proposals"] = (503, "unavailable")
    proposal_id = fake_api.add_proposal([EVENT, CARD])
    del fake_api.fail["POST /proposals"]
    fake_api.fail[f"POST /proposals/{proposal_id}/reject"] = (503, "unavailable")
    token = _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/approve",
        data={"csrf_token": token, "changes_hash": changes_hash([EVENT, CARD]), "keep": ["0"]},
    )
    [new_id] = set(fake_api.proposals) - {proposal_id}

    assert response.headers["location"] == f"/proposals/{new_id}?notice=kept_old_open"
    assert NOTICES["kept_old_open"] in unescape(browser.get(response.headers["location"]).text)


def test_kept_changes_stay_in_the_conversation(fake_api: FakeApi, browser: TestClient) -> None:
    """The new proposal joins the chat it came from, and links back to it."""
    conversation = "0b0e4e8e-5c38-4f4c-9d0e-3f1e1c3b9a10"

    proposal_id, response = _untick_card(fake_api, browser, conversation_id=conversation)
    page = browser.get(response.headers["location"]).text

    create = next(b for m, p, _, b in fake_api.calls if (m, p) == ("POST", "/proposals"))
    assert create == {"changes": [EVENT], "conversation_id": conversation}
    assert f"conversation={conversation}" in response.headers["location"]
    assert f'<a href="/chat/{conversation}">Back to the conversation</a>' in page
    assert fake_api.proposals[proposal_id]["status"] == "rejected"


def test_a_conversation_that_isnt_an_id_is_dropped(fake_api: FakeApi, browser: TestClient) -> None:
    """Only a UUID is passed on or linked."""
    _, response = _untick_card(fake_api, browser, conversation_id="../evil")

    create = next(b for m, p, _, b in fake_api.calls if (m, p) == ("POST", "/proposals"))
    assert "conversation_id" not in create
    assert "evil" not in response.headers["location"]


def test_a_form_with_a_made_up_keep_is_a_page_not_json(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """A non-number in ``keep`` approves nothing and shows our error page."""
    proposal_id = fake_api.add_proposal([EVENT])
    token = _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/approve",
        data={"csrf_token": token, "changes_hash": changes_hash([EVENT]), "keep": ["x"]},
    )

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/html")
    assert fake_api.proposals[proposal_id]["status"] == "pending"


def test_a_stuck_run_can_be_run_again(fake_api: FakeApi, browser: TestClient) -> None:
    """An executing proposal offers a run; while the run is live, the page says to wait."""
    proposal_id = fake_api.add_proposal([EVENT], status="executing")
    token = _signed_in(browser)

    page = unescape(browser.get(f"/proposals/{proposal_id}").text)
    response = browser.post(f"/proposals/{proposal_id}/execute", data={"csrf_token": token})

    assert f'action="/proposals/{proposal_id}/execute"' in page
    assert "Run them again" in page
    assert response.headers["location"] == f"/proposals/{proposal_id}?notice=running"
    assert NOTICES["running"] in unescape(browser.get(response.headers["location"]).text)


def test_an_update_shows_which_record_it_changes(fake_api: FakeApi, browser: TestClient) -> None:
    """The target's ID is shown even when the change has a new title."""
    update = {**EVENT, "op": "update_event", "event_id": "evt-7"}
    delete = {"op": "delete_issue", "course": "CS-GY 6083", "issue_id": "card-9"}
    proposal_id = fake_api.add_proposal([update, delete])
    _signed_in(browser)

    page = browser.get(f"/proposals/{proposal_id}").text

    assert "Changes the one with ID evt-7" in page
    assert "Removes the one with ID card-9" in page


# ----- Review of #131 (second round): a decided proposal can't be approved or copied again -----

CONVERSATION = "0b0e4e8e-5c38-4f4c-9d0e-3f1e1c3b9a10"


def _pending(fake_api: FakeApi) -> list[str]:
    return [pid for pid, p in fake_api.proposals.items() if p["status"] == "pending"]


def test_resubmitting_the_form_after_keeping_some_changes_makes_no_copy(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """Back, then the same form again: the original is rejected now, so nothing new is made."""
    proposal_id, first = _untick_card(fake_api, browser)
    [kept_id] = set(fake_api.proposals) - {proposal_id}

    _, again = _untick_card_again(fake_api, browser, proposal_id)

    assert first.headers["location"] == f"/proposals/{kept_id}?notice=kept"
    assert again.status_code == 409
    assert "This proposal has already been decided" in unescape(again.text)
    assert set(fake_api.proposals) == {proposal_id, kept_id}  # no third proposal
    assert _pending(fake_api) == [kept_id]


def _untick_card_again(
    fake_api: FakeApi,
    browser: TestClient,
    proposal_id: str,
) -> tuple[str, Response]:
    token = _signed_in(browser)
    data = {"csrf_token": token, "changes_hash": changes_hash([EVENT, CARD]), "keep": ["0"]}
    return proposal_id, browser.post(f"/proposals/{proposal_id}/approve", data=data)


@pytest.mark.parametrize("status", ["approved", "rejected", "done", "failed", "executing"])
def test_a_decided_proposal_isnt_approved_or_run_again(
    fake_api: FakeApi,
    browser: TestClient,
    status: str,
) -> None:
    """Approving with every change kept is refused before the API's approve or execute."""
    proposal_id = fake_api.add_proposal([EVENT, CARD], status=status)
    token = _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/approve",
        data={"csrf_token": token, "changes_hash": changes_hash([EVENT, CARD]), "keep": ["0", "1"]},
    )

    assert response.status_code == 409
    assert _calls(fake_api, proposal_id) == ["GET /"]  # read it, then nothing else
    assert fake_api.proposals[proposal_id]["status"] == status


def test_if_another_tab_decided_it_first_the_copy_is_rejected(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """Both tabs read it pending; the other rejects it first, so this copy is rejected too."""
    proposal_id = fake_api.add_proposal([EVENT, CARD])

    def other_tab() -> None:
        fake_api.proposals[proposal_id]["status"] = "rejected"

    fake_api.before[f"POST /proposals/{proposal_id}/reject"] = other_tab

    _, response = _untick_card_again(fake_api, browser, proposal_id)
    [copy_id] = set(fake_api.proposals) - {proposal_id}

    assert response.headers["location"] == f"/proposals/{proposal_id}?notice=already_decided"
    assert fake_api.proposals[copy_id]["status"] == "rejected"
    assert _pending(fake_api) == []
    assert NOTICES["already_decided"] in unescape(browser.get(response.headers["location"]).text)


def test_if_the_copy_cant_be_rejected_the_page_says_approve_only_one(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """When the copy can't be rejected either, it's shown with a warning not to approve both."""
    proposal_id = fake_api.add_proposal([EVENT, CARD])

    def other_tab() -> None:
        fake_api.proposals[proposal_id]["status"] = "rejected"
        [copy] = set(fake_api.proposals) - {proposal_id}
        fake_api.fail[f"POST /proposals/{copy}/reject"] = (503, "unavailable")

    fake_api.before[f"POST /proposals/{proposal_id}/reject"] = other_tab

    _, response = _untick_card_again(fake_api, browser, proposal_id)
    [copy_id] = set(fake_api.proposals) - {proposal_id}

    assert response.headers["location"] == f"/proposals/{copy_id}?notice=duplicate_open"
    assert NOTICES["duplicate_open"] in unescape(browser.get(response.headers["location"]).text)


def test_the_still_open_notice_says_not_to_approve_both() -> None:
    """When the original really is still open, the notice says so and warns against both."""
    assert "not both" in NOTICES["kept_old_open"]


@pytest.mark.parametrize("keep", ["\u00b2", "\u0663", "1\u00b2"])
def test_digits_that_arent_ascii_are_our_error_page(
    fake_api: FakeApi,
    browser: TestClient,
    keep: str,
) -> None:
    """Digits like ² and Arabic-Indic ٣ pass str.isdigit() but aren't indexes: a 400 page."""
    proposal_id = fake_api.add_proposal([EVENT, CARD])
    token = _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/approve",
        data={"csrf_token": token, "changes_hash": changes_hash([EVENT, CARD]), "keep": [keep]},
    )

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/html")
    assert fake_api.proposals[proposal_id]["status"] == "pending"


@pytest.mark.parametrize(
    ("status", "step", "data"),
    [
        ("pending", "reject", {}),
        ("approved", "execute", {}),
        ("failed", "changes/0/resolve", {"happened": "no"}),
    ],
)
def test_every_step_keeps_the_conversation(
    fake_api: FakeApi,
    browser: TestClient,
    status: str,
    step: str,
    data: dict[str, str],
) -> None:
    """Reject, run and settle return to the page that links back to the conversation."""
    proposal_id = fake_api.add_proposal([EVENT], status=status)
    if step.startswith("changes"):
        fake_api.proposals[proposal_id]["outcomes"] = [
            {"change_index": 0, "status": "uncertain", "detail": ""},
        ]
    token = _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/{step}",
        data={"csrf_token": token, "conversation_id": CONVERSATION, **data},
    )
    page = browser.get(response.headers["location"]).text
    dropped = browser.post(
        f"/proposals/{proposal_id}/{step}",
        data={"csrf_token": token, "conversation_id": "../evil", **data},
    )

    assert response.status_code == 303
    assert f"conversation={CONVERSATION}" in response.headers["location"]
    assert f'<a href="/chat/{CONVERSATION}">Back to the conversation</a>' in page
    assert "evil" not in dropped.headers.get("location", "")


# ----- Removals: named, set apart and unchecked (the review is what stops an unwanted one) -----

COURSE = "CS-GY 6083"
REMOVE_CARD = {"op": "delete_issue", "course": COURSE, "issue_id": "card-9"}
REMOVE_EVENT = {"op": "delete_event", "course": COURSE, "event_id": "evt-7"}
RENAME_CARD = {"op": "update_issue", "course": COURSE, "issue_id": "card-9", "title": "New name"}
PLAN_ITEMS = [
    {"kind": "issue", "id": "card-9", "title": "Final project, Dec 15", "available": True},
    {
        "kind": "event",
        "id": "evt-7",
        "title": "Midterm",
        "start": "2026-12-10T18:00:00-05:00",
        "end": "2026-12-10T20:00:00-05:00",
        "available": True,
    },
]


def _page(fake_api: FakeApi, browser: TestClient, changes: list[dict[str, str]]) -> str:
    proposal_id = fake_api.add_proposal(changes)
    _signed_in(browser)
    page: str = browser.get(f"/proposals/{proposal_id}").text
    return unescape(page)


def _plan_calls(fake_api: FakeApi) -> list[str]:
    return [p for _, p, _, _ in fake_api.calls if p.endswith("/plan")]


def test_a_removal_shows_what_it_removes(fake_api: FakeApi, browser: TestClient) -> None:
    """The card's and the event's name and time now, not only their IDs."""
    fake_api.plans[COURSE] = PLAN_ITEMS

    page = _page(fake_api, browser, [REMOVE_CARD, REMOVE_EVENT])

    assert "Final project, Dec 15" in page
    assert "Midterm" in page
    assert "Thu Dec 10, 2026, 6:00 PM to 8:00 PM (UTC-05:00)" in page
    assert "Removes the one with ID card-9" in page
    assert _plan_calls(fake_api) == [f"/courses/{COURSE}/plan"]


def test_removals_start_unchecked_and_other_changes_checked(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """Only the removal needs the person to check it, and the page says why."""
    page = _page(fake_api, browser, [EVENT, REMOVE_CARD, CARD])

    assert 'name="keep" value="0" checked' in page
    assert 'name="keep" value="1">' in page
    assert 'name="keep" value="2" checked' in page
    assert "They start unchecked" in page


def test_without_removals_every_change_starts_checked(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """Nothing is looked up, and the page has no removal notice."""
    page = _page(fake_api, browser, [EVENT, CARD])

    assert page.count(" checked>") == 2
    assert "They start unchecked" not in page
    assert _plan_calls(fake_api) == []


def test_an_update_shows_the_name_now(fake_api: FakeApi, browser: TestClient) -> None:
    """A rename shows the card's current name and the new one, and starts checked."""
    fake_api.plans[COURSE] = PLAN_ITEMS

    page = _page(fake_api, browser, [RENAME_CARD])

    assert "Final project, Dec 15" in page
    assert "New name" in page
    assert 'name="keep" value="0" checked' in page


def test_a_record_not_in_the_plan_says_so(fake_api: FakeApi, browser: TestClient) -> None:
    """An event's ID given as a card, or another course's record, isn't given a name."""
    fake_api.plans[COURSE] = PLAN_ITEMS

    page = _page(fake_api, browser, [{**REMOVE_CARD, "issue_id": "evt-7"}])

    assert NOT_IN_PLAN in page
    assert "Midterm" not in page


@pytest.mark.parametrize("code", ["not_connected", "provider_unavailable", "unauthorized"])
def test_a_failed_lookup_still_shows_the_proposal(
    fake_api: FakeApi,
    browser: TestClient,
    code: str,
) -> None:
    """The removal says its name couldn't be looked up, stays unchecked and shows its ID."""
    fake_api.fail[f"GET /courses/{COURSE}/plan"] = (503, code)

    page = _page(fake_api, browser, [REMOVE_CARD])

    assert NOT_LOOKED_UP in page
    assert "card-9" in page
    assert 'name="keep" value="0">' in page


def test_a_record_its_provider_cant_return_isnt_named(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """The plan lists it without a title."""
    fake_api.plans[COURSE] = [{"kind": "issue", "id": "card-9", "title": "", "available": False}]

    assert NOT_LOOKED_UP in _page(fake_api, browser, [REMOVE_CARD])


def test_a_removed_records_name_is_shown_as_text(fake_api: FakeApi, browser: TestClient) -> None:
    """A title from the provider can't add markup."""
    fake_api.plans[COURSE] = [{**PLAN_ITEMS[0], "title": "<img src=x>"}]
    proposal_id = fake_api.add_proposal([REMOVE_CARD])
    _signed_in(browser)

    page = browser.get(f"/proposals/{proposal_id}").text

    assert "<img" not in page
    assert "&lt;img src=x&gt;" in page


def test_a_course_name_is_one_path_segment(fake_api: FakeApi, browser: TestClient) -> None:
    """A course with ``?`` and ``#`` is looked up whole."""
    course = "CS? #1"
    fake_api.plans[course] = PLAN_ITEMS

    assert "Final project, Dec 15" in _page(fake_api, browser, [{**REMOVE_CARD, "course": course}])


def test_approving_with_no_removal_checked_rejects_nothing(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """The person may have missed the unchecked box: the proposal stays, and the page says so."""
    proposal_id = fake_api.add_proposal([REMOVE_CARD])
    token = _signed_in(browser)

    response = browser.post(
        f"/proposals/{proposal_id}/approve",
        data={"csrf_token": token, "changes_hash": changes_hash([REMOVE_CARD])},
    )

    assert response.headers["location"] == f"/proposals/{proposal_id}?notice=none_checked"
    assert fake_api.proposals[proposal_id]["status"] == "pending"
    assert NOTICES["none_checked"] in unescape(browser.get(response.headers["location"]).text)


def test_an_unchecked_removal_is_left_out(fake_api: FakeApi, browser: TestClient) -> None:
    """Submitting the form as it opens keeps the rest for review, without the removal."""
    changes = [EVENT, REMOVE_CARD]
    proposal_id = fake_api.add_proposal(changes)
    token = _signed_in(browser)

    browser.post(
        f"/proposals/{proposal_id}/approve",
        data={"csrf_token": token, "changes_hash": changes_hash(changes), "keep": ["0"]},
    )

    [new_id] = set(fake_api.proposals) - {proposal_id}
    assert fake_api.proposals[new_id]["changes"] == [EVENT]


def test_a_checked_removal_is_approved(fake_api: FakeApi, browser: TestClient) -> None:
    """Checking it is all a wanted removal needs."""
    proposal_id = fake_api.add_proposal([REMOVE_CARD])
    token = _signed_in(browser)

    browser.post(
        f"/proposals/{proposal_id}/approve",
        data={"csrf_token": token, "changes_hash": changes_hash([REMOVE_CARD]), "keep": ["0"]},
    )

    assert fake_api.proposals[proposal_id]["status"] == "done"


def test_a_decided_proposal_looks_nothing_up(fake_api: FakeApi, browser: TestClient) -> None:
    """After the decision the records may be gone, so only the IDs are shown."""
    proposal_id = fake_api.add_proposal([REMOVE_CARD], "done")
    _signed_in(browser)

    assert "card-9" in browser.get(f"/proposals/{proposal_id}").text
    assert _plan_calls(fake_api) == []


def test_an_unreachable_api_is_asked_once() -> None:
    """With the API down, a proposal over many courses doesn't wait for each one."""
    asked: list[str] = []

    def down(request: Request) -> Response:
        asked.append(request.url.path)
        msg = "timed out"
        raise ReadTimeout(msg, request=request)

    changes = [{**REMOVE_CARD, "course": f"C{i}"} for i in range(3)]
    proposal = Proposal("p", "pending", changes, "h", {})
    with Client(transport=MockTransport(down), base_url="http://api.test") as http:
        plans = _plans(Api(http), SESSION_TOKEN, proposal)

    assert asked == ["/courses/C0/plan"]
    assert all(v.target_note == NOT_LOOKED_UP for v in change_views(changes, {}, plans))


def test_a_done_change_links_to_where_it_can_be_checked() -> None:
    """A done event opens its day in Google Calendar and a document its course folder (#182)."""
    outcomes = {i: Outcome(i, "completed", "Created") for i in range(3)}

    event, card, plan = change_views([EVENT, CARD, PLAN], outcomes)

    assert event.link == "https://calendar.google.com/calendar/r/day/2026/12/3"
    assert card.link == ""
    assert plan.link == (
        "https://www.dropbox.com/home/Apps/Course%20Autopilot/Course%20Autopilot/CS-GY%206083"
    )


@pytest.mark.parametrize("status", ["failed", "uncertain", "started"])
def test_a_change_that_isnt_done_has_no_link(status: str) -> None:
    """Only a done change is there to check."""
    (event,) = change_views([EVENT], {0: Outcome(0, status, "")})

    assert event.link == ""


def test_the_results_page_shows_the_links(fake_api: FakeApi, browser: TestClient) -> None:
    """After a run, the page links each done event and document."""
    proposal_id = fake_api.add_proposal([EVENT, CARD, PLAN])
    token = _signed_in(browser)
    browser.post(
        f"/proposals/{proposal_id}/approve",
        data={
            "csrf_token": token,
            "changes_hash": changes_hash([EVENT, CARD, PLAN]),
            "keep": ["0", "1", "2"],
        },
    )

    page = unescape(browser.get(f"/proposals/{proposal_id}").text)

    assert "Open that day in Google Calendar" in page
    assert "Open the course folder in Dropbox" in page


def test_a_proposal_with_events_explains_their_length(
    fake_api: FakeApi,
    browser: TestClient,
) -> None:
    """The 30-minute event for a single due time is explained before approval (#182)."""
    with_event = fake_api.add_proposal([EVENT, CARD])
    without = fake_api.add_proposal([CARD])
    _signed_in(browser)

    assert "30-minute event" in browser.get(f"/proposals/{with_event}").text
    assert "30-minute event" not in browser.get(f"/proposals/{without}").text


def _answers(*responses: Response) -> tuple[Api, list[str]]:
    asked: list[str] = []
    queue = list(responses)

    def answer(request: Request) -> Response:
        asked.append(f"{request.method} {request.url.path}")
        return queue.pop(0)

    return Api(Client(transport=MockTransport(answer), base_url="http://api.test")), asked


DATABASE_DOWN = Response(503, json={"error": {"code": "database_unavailable", "message": "x"}})


def test_a_read_is_asked_again_once_when_the_database_was_asleep() -> None:
    """The first read after the database scaled to zero can fail; the page still loads (#182)."""
    api, asked = _answers(DATABASE_DOWN, Response(200, json=[]))

    assert api.courses(SESSION_TOKEN) == []
    assert asked == ["GET /courses", "GET /courses"]


def test_a_read_that_fails_twice_is_an_error() -> None:
    """The second failure is shown, not retried again."""
    api, asked = _answers(DATABASE_DOWN, DATABASE_DOWN)

    with pytest.raises(BackendError) as raised:
        api.courses(SESSION_TOKEN)

    assert raised.value.code == "database_unavailable"
    assert len(asked) == 2


@pytest.mark.parametrize(
    "response",
    [
        Response(503, json={"error": {"code": "provider_unavailable", "message": "x"}}),
        Response(503, text="not json"),
        Response(500, json={"error": {"code": "database_unavailable", "message": "x"}}),
    ],
)
def test_other_failures_arent_asked_again(response: Response) -> None:
    """Only the database's own 503 is asked again."""
    api, asked = _answers(response)

    with pytest.raises(BackendError):
        api.courses(SESSION_TOKEN)

    assert len(asked) == 1


def test_a_write_isnt_asked_again() -> None:
    """A write that met the database's 503 isn't sent twice."""
    api, asked = _answers(DATABASE_DOWN)

    with pytest.raises(BackendError):
        api.sign_out(SESSION_TOKEN)

    assert asked == ["POST /auth/sign-out"]
