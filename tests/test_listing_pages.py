import json
import socket

import httpx
import pytest

from jobintel import listing_pages

_URL = "https://careers.example.com/listing/123"


def _html(value):
    data = json.dumps(value).replace("<", "\\u003c")
    return f'<script type="application/ld+json">{data}</script>'


def _lead(url=_URL):
    return {
        "url": url,
        "title": "Data Scientist | Careers",
        "source": "careers.example.com",
        "snippet": "Lead",
    }


def test_enrichment_extracts_structured_fields_and_keeps_expired_results(monkeypatch):
    html = _html(
        {
            "@graph": [
                {"@type": "Organization", "name": "Example"},
                {
                    "@type": ["Thing", "https://schema.org/JobPosting"],
                    "url": _URL,
                    "title": "Data Scientist",
                    "hiringOrganization": {"name": "Example Inc"},
                    "description": "<p>Build forecasts.</p><script>bad()</script><p>Work in Python.</p>",
                    "jobLocation": [
                        {
                            "address": {
                                "addressLocality": "Bandung",
                                "addressRegion": "West Java",
                                "addressCountry": {"name": "ID"},
                            }
                        },
                        {
                            "address": {
                                "addressLocality": "Toronto",
                                "addressRegion": "Ontario",
                                "addressCountry": "CAN",
                            }
                        },
                        {"address": "Jakarta, Indonesia"},
                    ],
                    "jobLocationType": "TELECOMMUTE",
                    "applicantLocationRequirements": [{"name": "IDN"}, {"name": "Singapore"}],
                    "employmentType": ["FULL_TIME", "CONTRACT"],
                    "datePosted": "2020-01-01",
                    "validThrough": "2020-02-01",
                    "baseSalary": {"currency": "IDR", "value": {"minValue": 20_000_000, "unitText": "MONTH"}},
                },
            ]
        }
    )
    monkeypatch.setattr(
        listing_pages,
        "_request_page",
        lambda url, deadline, *, robots=False: (404, "", "") if robots else (200, "", html),
    )
    [result] = listing_pages.enrich_listings([_lead(_URL + "?utm_source=search")])
    assert result == _lead(_URL + "?utm_source=search") | {
        "title": "Data Scientist",
        "employer": "Example Inc",
        "description": "Build forecasts.\nWork in Python.",
        "snippet": "Build forecasts. Work in Python.",
        "location": "Bandung, West Java, Indonesia | Toronto, Ontario, Canada | Jakarta, Indonesia",
        "arrangement": "Remote",
        "applicant_locations": "Indonesia | Singapore",
        "employment_type": "Full-time | Contract",
        "posted_at": "2020-01-01",
        "valid_through": "2020-02-01",
        "source_url": _URL + "?utm_source=search",
        "verification": "Public JobPosting",
        "page_status": "Expired",
        "salary_min": "20000000.0",
        "currency": "IDR",
        "period": "monthly",
    }


def test_job_page_uses_matching_markup_and_rejects_ambiguous_browse_page():
    direct = {"@type": "JobPosting", "title": "Matching role", "url": _URL}
    other = {"@type": "JobPosting", "title": "Different role", "url": "/listing/456"}
    relative = {"@type": "JobPosting", "title": "Relative role"}
    broken_markup = '<script type="application/ld+json">[bad]</script>'
    assert listing_pages._job_posting(broken_markup + _html([direct, other]), _URL) == direct
    assert listing_pages._job_posting(_html([relative, other]), _URL) == {}
    assert listing_pages._job_posting(_html(relative), _URL) == relative


def test_robots_is_cached_and_applies_specific_rules_to_each_page(monkeypatch):
    requests = []
    policy = (
        "User-agent: *\n"
        "Disallow: /\n"
        "User-agent: JobIntel\n"
        "Disallow: /listing/*?preview=\n"
        "User-agent: JobIntel\n"
        "Disallow: /listing/old$\n"
        "Allow: /listing/old/open\n"
    )

    def request(url, deadline, *, robots=False):
        requests.append(str(url))
        return (200, "", policy) if robots else (200, "", "<html></html>")

    monkeypatch.setattr(listing_pages, "_request_page", request)
    urls = [_URL, _URL + "?preview=1", _URL.replace("123", "old"), _URL.replace("123", "old/open")]
    results = listing_pages.enrich_listings([_lead(url) for url in urls])
    assert [row["page_status"] for row in results] == [
        "No structured listing data",
        "Source restricts automated access",
        "Source restricts automated access",
        "No structured listing data",
    ]
    assert sorted(requests) == sorted([urls[0], urls[3], "https://careers.example.com/robots.txt"])


def test_redirect_checks_target_policy_and_preserves_inaccessible_links(monkeypatch):
    public = "https://careers.example.org/job/9"
    calls = []

    def request(url, deadline, *, robots=False):
        calls.append(str(url))
        if robots:
            return (404, "", "") if url.host == "careers.example.com" else (403, "", "")
        suffix = url.path.rsplit("/", 1)[1]
        return {
            "123": (302, public, ""),
            "gone": (410, "", ""),
            "internal": (302, "https://127.0.0.1/listing/1", ""),
        }[suffix]

    monkeypatch.setattr(listing_pages, "_request_page", request)
    urls = [_URL, _URL.replace("123", "gone"), _URL.replace("123", "internal"), "https://id.indeed.com/job/1"]
    results = listing_pages.enrich_listings([_lead(url) for url in urls])
    assert [row["url"] for row in results] == urls
    assert [row["page_status"] for row in results] == [
        "Robots policy unavailable",
        "Listing unavailable",
        "Unsafe listing address",
        "Open on source site",
    ]
    assert "https://careers.example.org/robots.txt" in calls
    assert public not in calls
    assert not any("127.0.0.1" in url or "indeed.com" in url for url in calls)


@pytest.mark.parametrize("private_ip", ["127.0.0.1", "10.2.3.4", "169.254.169.254", "::1", "64:ff9b::7f00:1"])
def test_dns_rejects_any_nonpublic_answer(monkeypatch, private_ip):
    records = [(socket.AF_INET, 0, 0, "", (ip, 443)) for ip in ("8.8.8.8", private_ip)]
    monkeypatch.setattr(listing_pages.socket, "getaddrinfo", lambda *args, **kwargs: records)
    with pytest.raises(listing_pages._PageError, match="Unsafe listing address"):
        listing_pages._public_address("hostname.example.org")


def test_network_request_uses_pinned_address_and_source_tls_hostname(monkeypatch):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(
            200, stream=httpx.ByteStream(b"<html></html>"), headers={"Content-Type": "text/html"}
        )

    monkeypatch.setattr(listing_pages, "_public_address", lambda hostname: "8.8.8.8")
    client = httpx.Client
    monkeypatch.setattr(
        listing_pages.httpx,
        "Client",
        lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs),
    )
    deadline = listing_pages.monotonic() + 5
    assert listing_pages._request_page(httpx.URL(_URL), deadline) == (200, "", "<html></html>")
    [request] = calls
    assert request.url.host == "8.8.8.8"
    assert request.headers["host"] == "careers.example.com"
    assert request.extensions["sni_hostname"] == "careers.example.com"
    assert not {"cookie", "authorization"}.intersection(request.headers)


def test_all_leads_are_returned_in_rank_order(monkeypatch):
    urls = [_URL.replace("123", str(index)) for index in range(24)]
    monkeypatch.setattr(
        listing_pages,
        "_request_page",
        lambda url, deadline, *, robots=False: (404, "", "") if robots else (200, "", "<html></html>"),
    )
    results = listing_pages.enrich_listings([_lead(url) for url in urls])
    assert [row["url"] for row in results] == urls
    assert {row["page_status"] for row in results} == {"No structured listing data"}
