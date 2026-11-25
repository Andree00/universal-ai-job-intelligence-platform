import io
import json
from email.message import Message
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from jobintel import public_feeds, sources
from jobintel.store import Store


def _arbeitnow_row(slug, *, remote=False):
    return {
        "slug": slug,
        "title": "Occupational Health Nurse",
        "company_name": "Example Clinic",
        "url": f"https://www.arbeitnow.ch/jobs/companies/example/{slug}",
        "location": "Zurich, Switzerland",
        "remote": remote,
        "created_at": 1_700_000_000,
        "description": "<p>Support patients &amp; staff.</p><script>hidden</script>",
        "job_types": ["Full Time", "Experienced"],
    }


def _jobicy_row(job_id=123):
    return {
        "id": job_id,
        "url": f"https://jobicy.com/jobs/{job_id}-recruiter",
        "jobTitle": "Recruiter",
        "companyName": "Example Company",
        "jobGeo": "Europe",
        "jobIndustry": ["HR", "Healthcare"],
        "jobType": ["Full-Time"],
        "jobLevel": "Senior",
        "jobDescription": "<p>Hire care workers.</p>",
        "salaryMin": 60_000,
        "salaryMax": 80_000,
        "salaryPeriod": "yearly",
        "salaryCurrency": "EUR",
        "pubDate": "2026-11-24T07:00:00+07:00",
    }


def _jobicy_page(rows, cursor=None):
    return {
        "jobs": rows,
        "jobCount": len(rows),
        "nextCursor": cursor,
        "hasMore": cursor is not None,
        "success": True,
    }


def test_arbeitnow_paginates_at_a_fixed_endpoint_and_caches(tmp_path, monkeypatch):
    slug = "occupational-health-nurse-" + "long-job-title-" * 6 + "123"
    first = _arbeitnow_row(slug)
    response = Mock(
        side_effect=[
            {"data": [first], "links": {"next": "https://unrelated.example/next"}},
            {
                "data": [first, _arbeitnow_row("second-role", remote=True)],
                "links": {"next": "https://unrelated.example/another"},
            },
        ]
    )
    monkeypatch.setattr(sources, "_read_json", response)
    db_path = tmp_path / "workspace.sqlite3"

    jobs = public_feeds.collect_public("Arbeitnow", Store(db_path))
    assert [job["source_id"] for job in jobs] == [slug, "second-role"]
    assert [job["arrangement"] for job in jobs] == ["Unknown", "Remote"]
    assert jobs[0]["description"] == "Support patients & staff."
    assert jobs[0]["employment_type"] == "Full-time"
    assert jobs[0]["posted_at"] == "2023-11-14T22:13:20+00:00"
    assert jobs[0]["url"] == jobs[0]["source_url"] == first["url"]
    assert jobs[0]["verification"] == "Public job feed"
    assert jobs[0]["eligible_countries"] == []

    assert public_feeds.collect_public("Arbeitnow", Store(db_path)) == jobs
    assert [call.args[0] for call in response.call_args_list] == [
        "https://www.arbeitnow.com/api/job-board-api?page=1",
        "https://www.arbeitnow.com/api/job-board-api?page=2",
    ]


def test_jobicy_paginates_with_encoded_cursor_and_preserves_attribution(tmp_path, monkeypatch):
    cursor = "a+/b&geo=outside"
    response = Mock(
        side_effect=[
            _jobicy_page([_jobicy_row()], cursor),
            _jobicy_page([_jobicy_row(456) | {"status": "closed"}, _jobicy_row(789)]),
        ]
    )
    monkeypatch.setattr(sources, "_read_json", response)
    jobs = public_feeds.collect_public("Jobicy", Store(tmp_path / "workspace.sqlite3"))

    assert [job["source_id"] for job in jobs] == ["123", "789"]
    first = jobs[0]
    assert first["source"] == "Jobicy" and first["url"] == _jobicy_row()["url"]
    assert first["url"] == first["source_url"]
    assert first["location"] == first["evidence"]["remote_geography"] == "Europe"
    assert first["eligible_countries"] == [] and first["visa_sponsorship"] is None
    assert first["arrangement"] == "Remote"
    assert first["salary_min"] == 60_000 and first["period"] == "annual"
    assert first["posted_at"] == "2026-11-24T00:00:00+00:00"
    urls = [urlsplit(call.args[0]) for call in response.call_args_list]
    assert all(url.netloc == "jobicy.com" and url.path == "/api/jobs" for url in urls)
    assert [parse_qs(url.query) for url in urls] == [
        {"count": ["100"]},
        {"count": ["100"], "cursor": [cursor]},
    ]


def test_invalid_continuation_leaves_no_partial_snapshot(tmp_path, monkeypatch):
    page = _jobicy_page([_jobicy_row()], "repeat")
    response = Mock(side_effect=[page, page, _jobicy_page([])])
    monkeypatch.setattr(sources, "_read_json", response)
    store = Store(tmp_path / "workspace.sqlite3")

    with pytest.raises(sources.SourceError, match="repeated continuation") as error:
        public_feeds.collect_public("Jobicy", store)
    assert error.value.kind == "invalid_response"
    assert public_feeds.collect_public("Jobicy", store) == []
    assert response.call_count == 3


def test_jobicy_cooldown_survives_a_new_workspace_connection(tmp_path, monkeypatch):
    headers = Message()
    headers["Retry-After"] = "60"
    failure = HTTPError("https://jobicy.com/api/jobs", 429, "Too Many Requests", headers, io.BytesIO())
    opener = Mock(side_effect=failure)
    monkeypatch.setattr(sources._OPENER, "open", opener)
    monkeypatch.setattr(sources, "_NEXT_REQUEST", {})
    monkeypatch.setattr(sources, "_THROTTLED_UNTIL", {})
    monkeypatch.setattr(public_feeds, "time", lambda: 10_000)
    db_path = tmp_path / "workspace.sqlite3"

    with (
        sources.request_budget(10, 5) as budget,
        pytest.raises(sources.SourceError, match="throttled"),
    ):
        public_feeds.collect_public("Jobicy", Store(db_path))
    assert budget.requests_used == 1
    sources._THROTTLED_UNTIL.clear()
    with pytest.raises(sources.SourceError, match="wait"):
        public_feeds.collect_public("Jobicy", Store(db_path))
    assert opener.call_count == 1


def test_cached_response_is_usable_with_no_shared_http_attempts_remaining(tmp_path, monkeypatch):
    headers = Message()
    headers["Content-Type"] = "application/json"
    response = io.BytesIO(json.dumps(_jobicy_page([])).encode())
    response.headers = headers
    opener = Mock(return_value=response)
    monkeypatch.setattr(sources._OPENER, "open", opener)
    monkeypatch.setattr(sources, "_NEXT_REQUEST", {})
    monkeypatch.setattr(sources, "_THROTTLED_UNTIL", {})
    store = Store(tmp_path / "workspace.sqlite3")

    with sources.request_budget(1, 5) as budget:
        assert public_feeds.collect_public("Jobicy", store) == []
        assert public_feeds.collect_public("Jobicy", store) == []
    assert budget.requests_used == opener.call_count == 1
