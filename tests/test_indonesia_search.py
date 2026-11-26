import json
from urllib.parse import parse_qs, urlsplit

import pytest

from jobintel import indonesia_search
from jobintel.sources import SourceError


def test_search_dealls_returns_real_listing_cards(monkeypatch):
    def read_html(url, deadline):
        assert urlsplit(url).netloc == "dealls.com"
        assert urlsplit(url).path == "/loker"
        assert parse_qs(urlsplit(url).query) == {"search": ["R&D Analyst"]}
        assert 0 < deadline - indonesia_search.monotonic() <= 3
        return """
            <a data-index="0" href="/loker/research-analyst~example?campaign=search">
              <img alt="Logo Research &amp; Partners">
              <h2>R&amp;D <strong>Analyst</strong></h2>
              <span>Hybrid<!-- --> &bull; Jakarta Selatan</span>
            </a>
            <a data-index="1" href="/en/loker/research-analyst~example#details">
              <h2>Duplicate card</h2>
            </a>
            <a data-index="2" href="https://other.example/loker/research-analyst~example">
              <h2>External link</h2>
            </a>
            <a data-index="3" href="/loker/consultant~other-example">
              <h2>Consultant</h2><span>Remote</span>
            </a>
            <a href="/loker/suggested~example"><h2>Suggested link outside the results</h2></a>
        """

    monkeypatch.setattr(indonesia_search, "_read_html", read_html)
    first = {
        "title": "R&D Analyst",
        "url": "https://dealls.com/loker/research-analyst~example",
        "source": "Dealls",
        "snippet": "Hybrid • Jakarta Selatan",
        "arrangement": "Hybrid",
        "employer": "Research & Partners",
        "location": "Jakarta Selatan",
    }
    assert indonesia_search.search_indonesia(" R&D Analyst ", timeout=3, limit=1) == [first]
    assert indonesia_search.search_indonesia("R&D Analyst", timeout=3) == [
        first,
        {
            "title": "Consultant",
            "url": "https://dealls.com/loker/consultant~other-example",
            "source": "Dealls",
            "snippet": "Remote",
            "arrangement": "Remote",
        },
    ]


def test_search_dealls_distinguishes_no_results_from_unrecognized_html(monkeypatch):
    monkeypatch.setattr(
        indonesia_search,
        "_read_html",
        lambda *_: '<h5>Pekerjaan terkait dengan <b>"test"</b> belum ada di sini, tapi...</h5>',
    )
    assert indonesia_search.search_indonesia("test") == []

    monkeypatch.setattr(indonesia_search, "_read_html", lambda *_: "<h1>Sign in</h1>")
    with pytest.raises(SourceError) as excinfo:
        indonesia_search.search_indonesia("test")
    assert excinfo.value.kind == "invalid_response"


def test_search_dealls_propagates_provider_restrictions(monkeypatch):
    def deny(*_):
        raise SourceError("restricted", "The provider denied access to this board.")

    monkeypatch.setattr(indonesia_search, "_read_html", deny)
    assert indonesia_search.search_indonesia("  ") == []
    with pytest.raises(SourceError) as excinfo:
        indonesia_search.search_indonesia("test")
    assert excinfo.value.kind == "restricted"


def _dealls_page(page, total_pages, slugs):
    metadata = {
        "queryKey": ["/v1/explore-job/job", {"search": "analyst"}],
        "state": {"data": {"pages": [{"page": page, "totalPages": total_pages}]}},
    }
    payload = {"props": {"pageProps": {"dehydratedState": {"queries": [metadata]}}}}
    cards = "".join(f'<a data-index="0" href="/loker/{slug}~example"><h2>Analyst</h2></a>' for slug in slugs)
    return f'{cards}<script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script>'


def test_search_dealls_follows_verified_page_metadata_and_deduplicates(monkeypatch):
    requests = []

    def read(url, deadline):
        params = parse_qs(urlsplit(url).query)
        requests.append((params, deadline))
        if len(requests) == 1:
            return _dealls_page(1, 2, ("one",))
        return _dealls_page(2, 2, ("one", "two"))

    monkeypatch.setattr(indonesia_search, "_read_html", read)
    leads = indonesia_search.search_indonesia("analyst", limit=None)
    assert [lead["url"] for lead in leads] == [
        "https://dealls.com/loker/one~example",
        "https://dealls.com/loker/two~example",
    ]
    assert [params for params, _ in requests] == [
        {"search": ["analyst"]},
        {"search": ["analyst"], "page": ["2"]},
    ]
    assert requests[0][1] == requests[1][1]


def test_dealls_truncation_is_reported_after_yielding_results(monkeypatch):
    monkeypatch.setattr(indonesia_search, "_MAX_PAGES", 1)
    monkeypatch.setattr(indonesia_search, "_read_html", lambda *_: _dealls_page(1, 2, ("one",)))
    leads = indonesia_search.iter_indonesia("analyst", limit=None)
    assert next(leads)["title"] == "Analyst"
    with pytest.raises(SourceError, match="has more results") as excinfo:
        next(leads)
    assert excinfo.value.kind == "request_budget"
