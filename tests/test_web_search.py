from threading import Event

import pytest

from jobintel import listing_pages, sources, web_search
from jobintel.indonesia_search import EMPLOYER_BOARDS
from jobintel.sources import SourceError
from jobintel.web_search import _himalayas_postings


@pytest.fixture(autouse=True)
def offline_marketplace_searches(monkeypatch):
    monkeypatch.setattr(web_search, "_ajaib_postings", lambda *args, **kwargs: [])
    monkeypatch.setattr(web_search, "_himalayas_postings", lambda *args, **kwargs: [])
    monkeypatch.setattr(web_search, "search_loker", lambda *args, **kwargs: [])
    monkeypatch.setattr(web_search, "search_karirhub", lambda *args, **kwargs: [])
    monkeypatch.setattr(web_search, "search_freeserp", lambda *args, **kwargs: [])
    monkeypatch.setattr(web_search, "enrich_listings", lambda leads: leads)


def _posting(identifier, title, *, city, country="id", remote=False, visibility="PUBLIC"):
    return {
        "id": identifier,
        "name": title,
        "visibility": visibility,
        "company": {"name": "Example Company"},
        "location": {"city": city, "country": country, "remote": remote},
    }


def test_search_combines_marketplace_and_employer_results(monkeypatch):
    monkeypatch.delenv(web_search._KEY_ENV, raising=False)
    monkeypatch.setattr(web_search, "_SMART_BOARDS", ("ExampleCompany",))
    monkeypatch.setattr(web_search, "EMPLOYER_BOARDS", ())
    marketplace = {
        "title": "Senior Backend Developer",
        "url": "https://dealls.com/loker/backend-developer~example",
        "source": "Dealls",
        "snippet": "Hybrid · Jakarta Selatan",
        "location": "Jakarta Selatan",
    }

    def marketplace_search(query, *, limit):
        assert query == "backend"
        offsite = [
            {**marketplace, "location": "Surabaya", "url": f"https://dealls.com/loker/{i}~other"}
            for i in range(10)
        ]
        return (offsite + [marketplace])[:limit]

    def get_json(url, *, params, provider, **kwargs):
        assert "/ExampleCompany/postings" in url
        assert provider == "SmartRecruiters"
        assert params["destination"] == "PUBLIC"
        assert params["country"] == "id"
        assert params["q"] == "backend developer"
        return {
            "content": [
                _posting("101", "Backend Developer", city="Jakarta"),
                _posting("102", "Backend Developer", city="Surabaya"),
                _posting("103", "Sales Manager", city="Jakarta"),
                _posting("104", "Backend Developer", city="Jakarta", visibility="INTERNAL"),
            ]
        }

    monkeypatch.setattr(web_search, "search_indonesia", marketplace_search)
    monkeypatch.setattr(web_search, "_get_json", get_json)
    results = web_search.search_jobs("Senior Backend Developer in Jakarta", limit=10)
    assert results[0] == marketplace
    assert len(results) == 2
    assert results[1]["url"] == "https://jobs.smartrecruiters.com/ExampleCompany/101"
    assert results[1]["employer"] == "Example Company"
    assert results[1]["location"] == "Jakarta, Indonesia"


def test_remote_employer_search_uses_worldwide_boards_and_public_remote_evidence(monkeypatch):
    def get_json(url, *, params, provider, **kwargs):
        assert "country" not in params
        assert params["locationType"] == "REMOTE"
        return {
            "content": [
                _posting("101", "Software Engineer", city="Toronto", country="ca", remote=True),
                _posting("102", "Software Engineer", city="Jakarta"),
            ]
        }

    monkeypatch.setattr(web_search, "_get_json", get_json)
    results = list(web_search._employer_postings("ExampleCompany", "remote software engineer worldwide", 10))
    assert [result["location"] for result in results] == ["Toronto, CA"]
    assert results[0]["arrangement"] == "Remote"


def test_configured_web_index_keeps_listing_links_and_deduplicates_employer_results(monkeypatch):
    monkeypatch.setenv(web_search._KEY_ENV, "test-key")
    monkeypatch.setattr(web_search, "_SMART_BOARDS", ("ExampleCompany",))
    monkeypatch.setattr(web_search, "EMPLOYER_BOARDS", ())
    monkeypatch.setattr(web_search, "search_indonesia", lambda query, limit: [])
    glints = "https://glints.com/id/en/opportunities/jobs/backend-engineer/abcd1234"
    smart = "https://jobs.smartrecruiters.com/ExampleCompany/101-backend-developer"

    def get_json(url, *, params, provider, headers=None, **kwargs):
        if provider == "SmartRecruiters":
            return {"content": [_posting("101", "Backend Developer", city="Jakarta")]}
        assert params["q"] == "backend Jakarta jobs"
        assert params["count"] == 20
        assert headers == {"X-Subscription-Token": "test-key"}
        return {
            "web": {
                "results": [
                    {"url": glints, "title": "<strong>Backend</strong> Engineer", "description": "Details"},
                    {"url": smart, "title": "Backend Developer"},
                    {"url": "https://example.com/careers", "title": "Careers"},
                    {"url": "https://glints.com/id/en/opportunities/jobs/explore", "title": "Explore"},
                    {"url": "https://glints.com@bad.example/jobs/anything", "title": "Fake listing"},
                    {"url": "https://example.com/blog/backend", "title": "Guide"},
                ]
            }
        }

    monkeypatch.setattr(web_search, "_get_json", get_json)
    results = web_search.search_jobs("backend Jakarta")
    assert [(row["title"], row["source"]) for row in results] == [
        ("Backend Engineer", "Glints"),
        ("Backend Developer", "SmartRecruiters"),
    ]


def test_search_uses_indonesia_employer_boards_without_setup(monkeypatch):
    monkeypatch.delenv(web_search._KEY_ENV, raising=False)
    monkeypatch.setattr(web_search, "_SMART_BOARDS", ())
    monkeypatch.setattr(web_search, "search_indonesia", lambda query, limit: [])
    board_requests = []

    def collect(source, board):
        budget = sources._RUN_BUDGET.get()
        assert budget.max_requests == 1 + sources._MAX_ROWS // sources._PAGE_SIZE
        assert budget.max_attempts == 1
        assert 0 < budget.deadline - web_search.monotonic() <= web_search._DEADLINE_SECONDS
        board_requests.append((source, board))
        host = "jobs.lever.co" if source == "Lever" else "job-boards.greenhouse.io"
        path = board if source == "Lever" else f"{board}/jobs"
        listing = {
            "title": "Backend Engineer",
            "employer": board,
            "location": "Jakarta",
            "arrangement": "Hybrid",
            "employment_type": "Full-time",
            "description": "Build backend systems.",
            "posted_at": None,
            "url": f"https://{host}/{path}/101",
        }
        return [
            listing,
            {**listing, "url": f"https://{host}/{path}/102", "location": "Singapore"},
            {**listing, "url": f"https://{host}/{path}/103", "arrangement": "Unknown"},
            {**listing, "url": f"https://{host}/{path}/104", "title": "Designer", "description": ""},
        ]

    monkeypatch.setattr(sources, "collect", collect)
    results = web_search.search_jobs("Hybrid backend Indonesia")
    assert sorted(board_requests) == sorted((source, board) for _, source, board in EMPLOYER_BOARDS)
    assert [(lead["employer"], lead["source"]) for lead in results] == [
        (name, source) for name, source, _ in EMPLOYER_BOARDS
    ]
    assert all(lead["snippet"] == "Jakarta · Hybrid · Full-time" for lead in results)
    assert all(lead["url"].endswith("/101") for lead in results)


def test_official_board_lead_takes_precedence_over_index_alias(monkeypatch):
    monkeypatch.setenv(web_search._KEY_ENV, "test-key")
    monkeypatch.setattr(web_search, "_SMART_BOARDS", ())
    monkeypatch.setattr(web_search, "EMPLOYER_BOARDS", (("StraitsX", "Greenhouse", "straitsx"),))
    monkeypatch.setattr(web_search, "search_indonesia", lambda query, limit: [])
    monkeypatch.setattr(
        sources,
        "_read_json",
        lambda *_: {
            "jobs": [
                {
                    "id": 101,
                    "title": "Backend Engineer",
                    "absolute_url": "https://job-boards.eu.greenhouse.io/straitsx/jobs/101",
                    "location": {"name": "Jakarta, Indonesia"},
                },
            ],
            "meta": {"total": 1},
        },
    )
    monkeypatch.setattr(
        web_search,
        "_get_json",
        lambda *args, **kwargs: {
            "web": {
                "results": [
                    {
                        "title": "Indexed job",
                        "url": "https://boards.greenhouse.io/straitsx/jobs/101?gh_src=index",
                    },
                ],
            },
        },
    )

    assert web_search.search_jobs("backend Jakarta") == [
        {
            "title": "Backend Engineer",
            "url": "https://job-boards.eu.greenhouse.io/straitsx/jobs/101",
            "source": "Greenhouse",
            "employer": "StraitsX",
            "location": "Jakarta, Indonesia",
            "arrangement": "",
            "snippet": "Jakarta, Indonesia",
        },
    ]


def test_search_uses_loker_and_karirhub_with_published_filters(monkeypatch):
    monkeypatch.delenv(web_search._KEY_ENV, raising=False)
    monkeypatch.setattr(web_search, "_SMART_BOARDS", ())
    monkeypatch.setattr(web_search, "EMPLOYER_BOARDS", ())
    monkeypatch.setattr(web_search, "search_indonesia", lambda query, limit: [])
    loker = {
        "title": "Backend Engineer",
        "source": "Loker.id",
        "url": "https://www.loker.id/technology/backend-engineer.html",
        "location": "Jakarta Utara",
        "arrangement": "Hybrid",
        "snippet": "Jakarta Utara · Hybrid",
    }
    partner = {
        "title": "Backend Engineer",
        "source": "Glints TapLoker via Karirhub",
        "url": "https://karirhub.kemnaker.go.id/lowongan-dalam-negeri/lowongan/backend-engineer",
        "snippet": "",
    }

    def search_loker(query, *, limit, location=""):
        assert (query, location) in {("backend", "jakarta"), ("backend", ""), ("", "jakarta")}
        return [loker, {**loker, "url": loker["url"].replace("backend", "backend-2"), "location": "Medan"}]

    def search_karirhub(query, *, limit):
        assert query in {"backend", ""}
        return [partner]

    monkeypatch.setattr(web_search, "search_loker", search_loker)
    monkeypatch.setattr(web_search, "search_karirhub", search_karirhub)
    assert web_search.search_jobs("hybrid backend Jakarta") == [loker]
    assert web_search.search_jobs("Jakarta") == [loker]
    assert web_search.search_jobs("backend Indonesia", limit=2) == [loker, partner]


def test_search_handles_partial_and_total_provider_failures(monkeypatch):
    monkeypatch.delenv(web_search._KEY_ENV, raising=False)
    monkeypatch.setattr(web_search, "_SMART_BOARDS", ("ExampleCompany",))

    def unavailable(*args, **kwargs):
        raise SourceError("timeout", "Provider timed out.")

    monkeypatch.setattr(web_search, "search_indonesia", unavailable)
    monkeypatch.setattr(web_search, "search_loker", unavailable)
    monkeypatch.setattr(web_search, "search_karirhub", unavailable)
    monkeypatch.setattr(sources, "collect", unavailable)
    monkeypatch.setattr(web_search, "_get_json", lambda *args, **kwargs: {"content": []})
    assert web_search.search_jobs("backend") == []
    monkeypatch.setattr(web_search, "_get_json", unavailable)
    monkeypatch.setattr(web_search, "_ajaib_postings", unavailable)
    monkeypatch.setattr(web_search, "_himalayas_postings", unavailable)
    monkeypatch.setattr(web_search, "search_freeserp", unavailable)
    with pytest.raises(SourceError, match="temporarily unavailable"):
        web_search.search_jobs("backend")


@pytest.mark.parametrize("query", ["  ", "backend " * 75, "x" * 501, "!!!"])
def test_search_validates_queries_before_network_requests(query):
    with pytest.raises(SourceError, match="Enter a job search"):
        web_search.search_jobs(query)


def test_search_returns_later_web_pages_and_reports_incomplete_results(monkeypatch):
    monkeypatch.setenv(web_search._KEY_ENV, "test-key")
    monkeypatch.setattr(web_search, "_SMART_BOARDS", ())
    monkeypatch.setattr(web_search, "EMPLOYER_BOARDS", ())
    monkeypatch.setattr(web_search, "search_indonesia", lambda query, limit: [])
    offsets = []
    inspected = []
    failures = []
    verification_started = Event()

    def get_json(url, *, params, provider, **kwargs):
        assert provider == "Brave Search"
        assert params["count"] == 20
        offsets.append(params["offset"])
        if params["offset"] == 1:
            assert verification_started.wait(timeout=2)
        if params["offset"] == 2:
            raise SourceError("rate_limited", "Rate limited.")
        ids = range(20) if params["offset"] == 0 else range(19, 27)
        return {
            "query": {"more_results_available": True},
            "web": {
                "results": [
                    {"url": f"https://example.com/jobs/{identity}", "title": f"Engineer {identity}"}
                    for identity in ids
                ],
            },
        }

    def enrich(lead, robots):
        inspected.append(lead)
        verification_started.set()
        return {**lead, "employer": "Page Employer"}

    monkeypatch.setattr(web_search, "_get_json", get_json)
    monkeypatch.setattr(web_search, "enrich_listings", listing_pages.enrich_listings)
    monkeypatch.setattr(listing_pages, "_enrich", enrich)
    results = web_search.search_jobs(
        "engineer", on_error=lambda provider, error: failures.append((provider, error.kind))
    )
    assert offsets == [0, 1, 2]
    assert len(results) == len(inspected) == 27
    assert results[-1]["employer"] == "Page Employer"
    assert failures == [("Brave Search", "rate_limited")]


def test_keyless_search_uses_verified_listing_evidence_for_local_matches(monkeypatch):
    monkeypatch.delenv(web_search._KEY_ENV, raising=False)
    monkeypatch.setattr(web_search, "_SMART_BOARDS", ())
    monkeypatch.setattr(web_search, "EMPLOYER_BOARDS", ())
    monkeypatch.setattr(web_search, "search_indonesia", lambda query, limit: [])
    verified = {
        "url": "https://example.com/work-with-us/abc",
        "title": "Search title",
        "source": "example.com",
    }
    unverified = {"url": "https://example.com/jobs/xyz", "title": "Unverified", "source": "example.com"}
    overseas = {"url": "https://example.com/jobs/overseas", "title": "Overseas", "source": "example.com"}

    def search(query, *, get_json):
        assert query == "engineer Indonesia"
        return [verified, unverified, overseas]

    def enrich(leads):
        assert list(leads) == [verified, unverified, overseas]
        return [
            {**verified, "title": "Page title", "location": "Jakarta", "verification": "Public JobPosting"},
            {**unverified, "location": "Jakarta"},
            {**overseas, "location": "Singapore", "verification": "Public JobPosting"},
        ]

    monkeypatch.setattr(web_search, "search_freeserp", search)
    monkeypatch.setattr(web_search, "enrich_listings", enrich)
    leads = web_search.search_jobs("engineer", local=True)
    assert [(lead["url"], lead["title"]) for lead in leads] == [(verified["url"], "Page title")]


def test_smartrecruiters_uses_total_and_deduplicates_overlapping_pages(monkeypatch):
    offsets = []

    def get_json(url, *, params, provider, **kwargs):
        offset = params["offset"]
        offsets.append(offset)
        identities = {0: ["1", "2"], 2: ["2", "3"]}[offset]
        return {"content": [_posting(i, "Engineer", city="Jakarta") for i in identities], "totalFound": 4}

    monkeypatch.setattr(web_search, "_get_json", get_json)
    results = list(web_search._employer_postings("Example", "engineer", None))
    assert offsets == [0, 2]
    assert [lead["url"].rsplit("/", 1)[-1] for lead in results] == ["1", "2", "3"]


def test_explicit_location_filters_employer_results_before_limiting(monkeypatch):
    monkeypatch.delenv(web_search._KEY_ENV, raising=False)
    monkeypatch.setattr(web_search, "_SMART_BOARDS", ("ExampleCompany",))
    monkeypatch.setattr(web_search, "EMPLOYER_BOARDS", ())
    monkeypatch.setattr(web_search, "search_indonesia", lambda query, limit: [])

    def get_json(url, *, params, provider, **kwargs):
        assert params["q"] == "backend engineer"
        assert "country" not in params
        offsets = {
            0: [
                _posting("1", "Backend Engineer", city="Vancouver", country="ca"),
                _posting("2", "Backend Engineer, Toronto", city="Seattle", country="us"),
            ],
            2: [
                _posting("3", "Backend Engineer", city="Toronto", country="ca"),
                _posting("4", "Sales Manager", city="Toronto", country="ca"),
            ],
        }
        return {"content": offsets[params["offset"]], "totalFound": 4}

    monkeypatch.setattr(web_search, "_get_json", get_json)
    leads = web_search.search_jobs("Backend Engineer", location=" Toronto, CA ", limit=1)
    assert [(lead["url"].rsplit("/", 1)[-1], lead["location"]) for lead in leads] == [
        ("3", "Toronto, Canada")
    ]


@pytest.mark.parametrize(
    ("local", "location", "expected_ids"),
    [
        (False, "Sao Paulo", [1]),
        (False, "Canada", [2]),
        (False, "Singapore", [3, 4]),
        (True, "Singapore", []),
        (True, "Jakarta", [3]),
    ],
)
def test_explicit_location_uses_verified_workplace_evidence(monkeypatch, local, location, expected_ids):
    monkeypatch.delenv(web_search._KEY_ENV, raising=False)
    monkeypatch.setattr(web_search, "_SMART_BOARDS", ())
    monkeypatch.setattr(web_search, "EMPLOYER_BOARDS", ())
    monkeypatch.setattr(web_search, "search_indonesia", lambda query, limit: [])
    evidence = [
        {"location": "São Paulo, Brazil"},
        {"location": "Toronto, Canada"},
        {"location": "Jakarta, Indonesia | Singapore"},
        {"location": "Singapore"},
        {"location": "San Francisco, CA"},
        {"applicant_locations": location},
        {"location": location, "verification": ""},
        {"location": f"{location}ville"},
    ]

    def search(query, *, get_json):
        assert query == (f"Indonesia {location}" if local else location)
        return [
            {
                "url": f"https://careers.example.com/jobs/{identifier}",
                "title": f"Engineer in {location}",
                "source": "careers.example.com",
                "snippet": location,
            }
            for identifier in range(1, len(evidence) + 1)
        ]

    def enrich(leads):
        return [
            lead | {"verification": "Public JobPosting"} | fields
            for lead, fields in zip(leads, evidence, strict=True)
        ]

    monkeypatch.setattr(web_search, "search_freeserp", search)
    monkeypatch.setattr(web_search, "enrich_listings", enrich)
    results = web_search.search_jobs("", location=location, local=local)
    assert [int(lead["url"].rsplit("/", 1)[-1]) for lead in results] == expected_ids


@pytest.mark.parametrize("location", ["!!!", "x" * 121])
def test_explicit_location_is_validated_before_searching(location):
    with pytest.raises(SourceError, match="Enter a location"):
        web_search.search_jobs("engineer", location=location)


def test_himalayas_city_search_cannot_use_country_only_evidence(monkeypatch):
    def unexpected_request(*args, **kwargs):
        pytest.fail("Himalayas cannot verify a posting's city")

    monkeypatch.setattr(web_search, "_get_json", unexpected_request)
    assert list(_himalayas_postings("engineer", None, location="Jakarta, Indonesia")) == []


def test_location_can_use_verified_page_evidence_when_a_matching_board_has_no_location(monkeypatch):
    monkeypatch.delenv(web_search._KEY_ENV, raising=False)
    monkeypatch.setattr(web_search, "_SMART_BOARDS", ())
    monkeypatch.setattr(web_search, "EMPLOYER_BOARDS", (("Example", "Greenhouse", "example"),))
    monkeypatch.setattr(web_search, "search_indonesia", lambda query, limit: [])
    url = "https://job-boards.greenhouse.io/example/jobs/1"
    monkeypatch.setattr(
        sources,
        "_read_json",
        lambda *_: {
            "jobs": [{"id": 1, "title": "Backend Engineer", "absolute_url": url}],
            "meta": {"total": 1},
        },
    )
    monkeypatch.setattr(
        web_search,
        "search_freeserp",
        lambda query, **_: [
            {"url": url, "source": "job-boards.greenhouse.io", "title": "Indexed Backend Engineer"},
        ],
    )
    monkeypatch.setattr(
        web_search,
        "enrich_listings",
        lambda leads: [
            lead | {"location": "Seoul, South Korea", "verification": "Public JobPosting"} for lead in leads
        ],
    )
    [lead] = web_search.search_jobs("backend", location="KR")
    assert (lead["source"], lead["title"], lead["location"]) == (
        "Greenhouse",
        "Backend Engineer",
        "Seoul, South Korea",
    )
