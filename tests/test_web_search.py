import pytest

from jobintel import web_search
from jobintel.sources import SourceError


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
    marketplace = {
        "title": "Senior Backend Developer",
        "url": "https://dealls.com/loker/backend-developer~example",
        "source": "Dealls",
        "snippet": "Hybrid · Jakarta Selatan",
        "location": "Jakarta Selatan",
    }

    def marketplace_search(query, *, limit):
        assert query == "backend"
        assert limit == 10
        return [marketplace, {**marketplace, "location": "Surabaya"}]

    def get_json(url, *, params, provider):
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
    def get_json(url, *, params, provider):
        assert "country" not in params
        assert params["locationType"] == "REMOTE"
        return {
            "content": [
                _posting("101", "Software Engineer", city="Toronto", country="ca", remote=True),
                _posting("102", "Software Engineer", city="Jakarta"),
            ]
        }

    monkeypatch.setattr(web_search, "_get_json", get_json)
    results = web_search._employer_postings("ExampleCompany", "remote software engineer worldwide", 10)
    assert [result["location"] for result in results] == ["Toronto, CA"]
    assert results[0]["arrangement"] == "Remote"


def test_configured_web_index_keeps_listing_links_and_deduplicates_employer_results(monkeypatch):
    monkeypatch.setenv(web_search._KEY_ENV, "test-key")
    monkeypatch.setattr(web_search, "_SMART_BOARDS", ("ExampleCompany",))
    monkeypatch.setattr(web_search, "search_indonesia", lambda query, limit: [])
    glints = "https://glints.com/id/en/opportunities/jobs/backend-engineer/abcd1234"
    smart = "https://jobs.smartrecruiters.com/ExampleCompany/101-backend-developer"

    def get_json(url, *, params, provider, headers=None):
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


def test_search_handles_partial_and_total_provider_failures(monkeypatch):
    monkeypatch.delenv(web_search._KEY_ENV, raising=False)
    monkeypatch.setattr(web_search, "_SMART_BOARDS", ("ExampleCompany",))

    def unavailable(*args, **kwargs):
        raise SourceError("timeout", "Provider timed out.")

    monkeypatch.setattr(web_search, "search_indonesia", unavailable)
    monkeypatch.setattr(web_search, "_get_json", lambda *args, **kwargs: {"content": []})
    assert web_search.search_jobs("backend") == []
    monkeypatch.setattr(web_search, "_get_json", unavailable)
    with pytest.raises(SourceError, match="temporarily unavailable"):
        web_search.search_jobs("backend")


@pytest.mark.parametrize("query", ["  ", "backend " * 75, "x" * 501, "!!!"])
def test_search_validates_queries_before_network_requests(query):
    with pytest.raises(SourceError, match="Enter a job search"):
        web_search.search_jobs(query)
