import io
import json
from email.message import Message
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from jobintel import sources


def _lever_post(post_id="abc"):
    return {
        "id": post_id,
        "text": "Research Associate",
        "hostedUrl": f"https://jobs.lever.co/example/{post_id}",
        "categories": {
            "location": "Toronto",
            "allLocations": ["Toronto", "Ottawa"],
            "commitment": "Fulltime",
            "level": "Associate",
        },
        "descriptionPlain": "Coordinate studies.",
        "lists": [{"text": "Required Qualifications:", "content": "<li>Study design</li>"}],
        "workplaceType": "hybrid",
        "salaryRange": {"min": 80_000, "max": 90_000, "currency": "CAD", "interval": "per-year-salary"},
        "country": "CA",
    }


def _json_response(payload, content_type="application/json"):
    response = io.BytesIO(json.dumps(payload).encode())
    headers = Message()
    headers["Content-Type"] = content_type
    response.headers = headers
    return response


@pytest.fixture(autouse=True)
def _reset_pacing(monkeypatch):
    monkeypatch.setattr(sources, "_NEXT_REQUEST", {})
    monkeypatch.setattr(sources, "_THROTTLED_UNTIL", {})
    monkeypatch.setattr(sources, "_REQUEST_INTERVAL", 0)


def test_greenhouse_normalizes_public_job_and_ignores_prospect_post(monkeypatch):
    payload = {
        "jobs": [
            {
                "id": 123,
                "internal_job_id": 456,
                "title": "Biostatistician",
                "company_name": "Example Inc.",
                "location": {"name": "Remote"},
                "first_published": "2026-11-24T07:00:00+07:00",
                "updated_at": "2026-11-25T01:00:00+00:00",
                "absolute_url": "https://example.com/job/123",
                "content": "&lt;p&gt;Review data &amp;amp; write reports.&lt;/p&gt;&lt;script&gt;hidden&lt;/script&gt;",
            },
            {"id": 124, "internal_job_id": None},
        ]
    }
    read = Mock(return_value=payload)
    monkeypatch.setattr(sources, "_read_json", read)
    (job,) = sources.collect("Greenhouse", "example")
    assert read.call_args.args[0] == "https://boards-api.greenhouse.io/v1/boards/example/jobs?content=true"
    assert (job["employer"], job["source_id"], job["description"]) == (
        "Example Inc.",
        "123",
        "Review data & write reports.",
    )
    assert job["source_url"] == "https://boards-api.greenhouse.io/v1/boards/example/jobs/123"
    assert job["posted_at"] == "2026-11-24T00:00:00+00:00"
    assert job["arrangement"] == "Remote"
    assert job["salary_min"] is None and job["eligible_countries"] == []


def test_lever_eu_paginates_and_preserves_explicit_data(monkeypatch):
    monkeypatch.setattr(sources, "_PAGE_SIZE", 2)
    read = Mock(side_effect=[[_lever_post("01"), _lever_post("02")], [_lever_post("03")]])
    monkeypatch.setattr(sources, "_read_json", read)
    jobs = sources.collect("Lever (EU)", "example")
    urls = [urlsplit(call.args[0]) for call in read.call_args_list]
    assert all(url.hostname == "api.eu.lever.co" for url in urls)
    assert [parse_qs(url.query)["skip"] for url in urls] == [["0"], ["2"]]
    assert [job["source_id"] for job in jobs] == ["01", "02", "03"]
    job = jobs[0]
    assert job["location"] == "Toronto | Ottawa"
    assert job["salary_min"] == 80_000 and job["period"] == "annual"
    assert job["employment_type"] == "Full-time" and job["seniority"] == "Associate"
    assert job["arrangement"] == "Hybrid" and job["eligible_countries"] == []
    assert job["evidence"]["requirement_sections"] == {"Required Qualifications:": "Study design"}


def test_lever_rejects_overlapping_or_truncated_pages(monkeypatch):
    monkeypatch.setattr(sources, "_PAGE_SIZE", 2)
    page = [_lever_post("01"), _lever_post("02")]
    monkeypatch.setattr(sources, "_read_json", Mock(side_effect=[page, page]))
    with pytest.raises(sources.SourceError, match="overlapping"):
        sources.collect("Lever", "example")
    monkeypatch.setattr(sources, "_MAX_ROWS", 2)
    monkeypatch.setattr(sources, "_read_json", Mock(side_effect=[page, [_lever_post("03")]]))
    with pytest.raises(sources.SourceError) as error:
        sources.collect("Lever", "example")
    assert error.value.kind == "response_limit"


def test_ashby_skips_unlisted_and_leaves_multitier_salary_blank(monkeypatch):
    compensation = {
        "summaryComponents": [
            {
                "compensationType": "Salary",
                "interval": "1 YEAR",
                "currencyCode": "EUR",
                "minValue": 80_000,
                "maxValue": 120_000,
            }
        ],
    }
    job = {
        "id": "01",
        "title": "Engineer",
        "location": "Germany",
        "workplaceType": "Remote",
        "jobUrl": "https://jobs.ashbyhq.com/example/01",
        "descriptionPlain": "Build software",
        "employmentType": "FullTime",
        "isListed": True,
        "compensation": compensation,
    }
    tiered = {**job, "id": "02", "compensation": {**compensation, "compensationTiers": [{}, {}]}}
    read = Mock(return_value={"jobs": [job, tiered, {"isListed": False}]})
    monkeypatch.setattr(sources, "_read_json", read)
    first, second = sources.collect("Ashby", "Example")
    assert first["source_url"].endswith("/Example?includeCompensation=true")
    assert first["salary_min"] == 80_000 and first["currency"] == "EUR"
    assert first["eligible_countries"] == [] and first["mandatory_credentials"] == []
    assert first["employment_type"] == "Full-time" and first["arrangement"] == "Remote"
    assert second["salary_min"] is None


def test_invalid_slug_is_rejected_before_using_network(monkeypatch):
    read = Mock()
    monkeypatch.setattr(sources, "_read_json", read)
    with pytest.raises(sources.SourceError) as error:
        sources.collect("Greenhouse", "https://another.example")
    assert error.value.kind == "validation"
    read.assert_not_called()


@pytest.mark.parametrize(("code", "kind"), [(302, "http_error"), (403, "restricted"), (404, "not_found")])
def test_transport_classifies_immediate_http_errors(monkeypatch, code, kind):
    endpoint = "https://boards-api.greenhouse.io/"
    open_request = Mock(side_effect=HTTPError(endpoint, code, "HTTP response", {}, None))
    monkeypatch.setattr(sources._OPENER, "open", open_request)
    with pytest.raises(sources.SourceError) as error:
        sources.collect("Greenhouse", "example")
    assert error.value.kind == kind
    assert open_request.call_count == 1


def test_long_retry_after_is_carried_between_refreshes(monkeypatch):
    endpoint = "https://boards-api.greenhouse.io/"
    open_request = Mock(
        side_effect=HTTPError(endpoint, 429, "Too Many Requests", {"Retry-After": "90"}, None)
    )
    monkeypatch.setattr(sources._OPENER, "open", open_request)
    for _ in range(2):
        with pytest.raises(sources.SourceError) as error:
            sources.collect("Greenhouse", "example")
        assert error.value.kind == "rate_limited"
    assert open_request.call_count == 1


def test_overlarge_transport_response_fails(monkeypatch):
    monkeypatch.setattr(sources, "_MAX_RESPONSE_BYTES", 8)
    monkeypatch.setattr(sources._OPENER, "open", Mock(return_value=_json_response({"jobs": []})))
    with pytest.raises(sources.SourceError) as error:
        sources.collect("Greenhouse", "example")
    assert error.value.kind == "response_limit"


def test_run_request_budget_is_shared_by_boards_and_counts_retries(monkeypatch):
    endpoint = "https://boards-api.greenhouse.io/"
    open_request = Mock(
        side_effect=[
            HTTPError(endpoint, 503, "Unavailable", {}, None),
            _json_response({"jobs": []}),
            _json_response({"jobs": []}),
        ]
    )
    monkeypatch.setattr(sources._OPENER, "open", open_request)
    with sources.request_budget(max_requests=2, max_runtime_seconds=10) as budget:
        assert sources.collect("Greenhouse", "example") == []
        assert budget.requests_used == 2
        with pytest.raises(sources.SourceError) as error:
            sources.collect("Ashby", "example")
        assert error.value.kind == "request_budget"
    assert sources.collect("Ashby", "example") == []
    assert open_request.call_count == 3


def test_run_wall_time_budget_stops_before_request(monkeypatch):
    open_request = Mock()
    monkeypatch.setattr(sources._OPENER, "open", open_request)
    with sources.request_budget(max_requests=10, max_runtime_seconds=1) as budget:
        monkeypatch.setattr(sources, "monotonic", lambda: budget.deadline + 1)
        with pytest.raises(sources.SourceError) as error:
            sources.collect("Greenhouse", "example")
        assert error.value.kind == "runtime_budget"
    open_request.assert_not_called()


def test_csv_and_manual_input_share_validation_without_network(monkeypatch):
    read = Mock()
    monkeypatch.setattr(sources, "_read_json", read)
    csv = (
        "title,employer,url,salary_min,currency,period,required_skills,eligible_countries,eligibility_complete\n"
        "Analyst,Example,https://example.org/jobs/1,100,USD,hourly,SQL|R,Canada|US,true\n"
    )
    (job,) = sources.import_csv(csv.encode("utf-8-sig"))
    manual = sources.manual_listing("Analyst", "Example", "https://example.org/jobs/1")
    assert job["source_id"] == manual["source_id"]
    assert job["verification"] == manual["verification"] == "Unverified"
    assert job["required_skills"] == ["SQL", "R"] and job["eligible_countries"] == ["Canada", "US"]
    assert job["salary_min"] == 100 and job["salary_max"] is None and job["eligibility_complete"] is True
    read.assert_not_called()


def test_csv_validates_every_row_or_returns_line_number():
    data = (
        b"title,employer,url\nAnalyst,Example,https://example.org/jobs/1\nOther,Example,http://example.org/"
    )
    with pytest.raises(sources.SourceError, match="CSV line 3"):
        sources.import_csv(data)
    with pytest.raises(ValueError, match="salary bound"):
        sources.manual_listing(
            "Analyst",
            "Example",
            "https://example.org/",
            salary_min=100,
            salary_max=50,
            currency="USD",
            period="hourly",
        )
