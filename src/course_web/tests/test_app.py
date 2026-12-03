"""The interface skeleton: the start page renders, and health answers without other services."""

from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from course_web.app import app

client = TestClient(app)


def test_the_start_page_is_html_and_names_the_product() -> None:
    """The start page is HTML and names the product."""
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<h1>Course Autopilot</h1>" in response.text
    assert '<html lang="en">' in response.text


def test_the_start_page_shows_the_short_release(monkeypatch: pytest.MonkeyPatch) -> None:
    """The start page shows the short release."""
    monkeypatch.setenv("RELEASE", "0123456789abcdef")

    response = client.get("/")

    assert "release <code>0123456</code>" in response.text
    assert "0123456789abcdef" not in response.text


def test_health_reports_the_full_release(monkeypatch: pytest.MonkeyPatch) -> None:
    """Health reports the full release."""
    monkeypatch.setenv("RELEASE", "0123456789abcdef")

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "release": "0123456789abcdef"}


def test_health_without_a_release_says_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    """Health without a release says unknown."""
    monkeypatch.delenv("RELEASE", raising=False)

    assert client.get("/health").json()["release"] == "unknown"


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_the_interface_publishes_no_api_docs(path: str) -> None:
    """The interface publishes no API docs."""
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("path", ["/", "/getting-started", "/auth/callback"])
def test_every_page_links_to_a_prefilled_support_issue(
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    """The footer, on error pages too, opens a public issue that warns before anyone types."""
    monkeypatch.setenv("RELEASE", "0123456789abcdef")

    page = client.get(f"{path}?state=secret-state&code=secret-code").text

    footer = page.split("<footer>")[1]
    link = footer.split('<a href="')[2].split('"')[0].replace("&amp;", "&")
    assert f'{link.replace("&", "&amp;")}">Report a problem</a>' in footer
    url = urlsplit(link)
    assert (url.netloc, url.path) == ("github.com", "/Shreyas191/OSPSD-Team-3/issues/new")
    query = parse_qs(url.query)
    assert query["title"] == ["Support: "]
    assert query["body"][0].startswith("**This issue is public.**")
    assert "Release: 0123456\n" in query["body"][0]
    assert "secret" not in link


def test_the_getting_started_page_takes_a_new_user_through_s1() -> None:
    """Anyone can open the page, and it walks through every step of setting up a course."""
    response = client.get("/getting-started")

    assert response.status_code == 200
    assert "<h1>Getting started</h1>" in response.text
    for step in (
        "Sign in",
        "Connect Dropbox",
        "Put the syllabus",
        "Ask the assistant",
        "Review and approve",
        "Check the result",
        "If something goes wrong",
    ):
        assert step in response.text
    assert 'href="/getting-started"' in client.get("/").text


def test_the_getting_started_page_states_the_limits_and_what_is_shared() -> None:
    """Before a student uploads anything, the page says what is sent to Google and what can't be read."""
    text = " ".join(client.get("/getting-started").text.split())

    assert "human reviewers may read it" in text
    assert "Don't put sensitive, confidential or personal information" in text
    assert "kept for 14 days" in text
    assert "after 7 days for Google Calendar" in text
    assert "first 20,000 characters of each file" in text
    assert "Files over 10 MB can't be read" in text
    assert "starts <strong>unchecked</strong>" in text
    assert "disconnected from our account" in text
    assert "Apps / Course Autopilot / Course Autopilot / CS-GY 6083" in text
    assert "Set this up before you start:</strong> signing up for Trello" in text
