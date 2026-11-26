from urllib.parse import parse_qs, urlsplit

import pytest

from jobintel import marketplace_search
from jobintel.sources import SourceError


def test_loker_returns_factual_links_and_workplace_badges(monkeypatch):
    path = "/teknologi/data/analyst-acme-bandung.html"

    def read(url, deadline):
        parsed = urlsplit(url)
        assert parsed.netloc == "www.loker.id"
        assert parsed.path == "/cari-lowongan-kerja"
        assert parse_qs(parsed.query) == {"q": ["C++ analyst"], "lokasi": ["bandung-kota"]}
        return f"""
            <article data-id="1">
              <span class="text-secondary-600">A &amp; B</span>
              <a href="{path}?ref=search"><h3>Data <strong>Analyst</strong></h3></a>
              <span translate="no" class="mt-0.5">Bandung Kota</span>
              <span class="badge-small">Hybrid</span><span class="badge-small">Kontrak</span>
            </article>
            <article data-id="2">
              <a href="https://unrelated.example{path}"><h3>External</h3></a>
            </article>
            <article data-id="3">
              <a href="https://[invalid"><h3>Malformed</h3></a>
            </article>
        """

    monkeypatch.setattr(marketplace_search, "_read_html", read)
    assert marketplace_search.search_loker("C++ analyst", location="Bandung") == [
        {
            "url": f"https://www.loker.id{path}",
            "source": "Loker.id",
            "title": "Data Analyst",
            "employer": "A & B",
            "location": "Bandung Kota",
            "arrangement": "Hybrid",
            "snippet": "Bandung Kota · Hybrid",
        }
    ]


def test_loker_distinguishes_empty_results_from_unrecognized_pages(monkeypatch):
    empty = "<p>Jangan khawatir, silahkan coba cari lagi dengan kriteria berbeda</p>"
    monkeypatch.setattr(marketplace_search, "_read_html", lambda *_: empty)
    assert marketplace_search.search_loker("unmatched") == []

    monkeypatch.setattr(marketplace_search, "_read_html", lambda *_: "<h3>Try again later</h3>")
    with pytest.raises(SourceError, match="recognizable search results"):
        marketplace_search.search_loker("analyst")


def test_karirhub_matches_recent_cards_and_preserves_partner_attribution(monkeypatch):
    first = "11111111-1111-1111-1111-111111111111"
    second = "22222222-2222-2222-2222-222222222222"
    requests = []

    def card(title, identifier, partner):
        return f"""
            <div class="text-card-foreground"><div>
              <h4><a href="/lowongan-dalam-negeri/lowongan/{identifier}">{title}</a></h4>
              <p class="font-normal text-base truncate">Example Employer</p>
              <p class="text-xs font-normal truncate">Jakarta</p>
              <p class="font-semibold">{partner}</p>
            </div></div>
        """

    def read(url, deadline):
        requests.append((urlsplit(url).query, deadline))
        if len(requests) == 1:
            return card("Support Analyst", first, "Karirhub")
        return card("Data Analyst", second, "Kalibrr Indonesia")

    monkeypatch.setattr(marketplace_search, "_read_html", read)
    assert marketplace_search.search_karirhub("data analyst", limit=1) == [
        {
            "source": "Kalibrr Indonesia via Karirhub",
            "url": f"https://karirhub.kemnaker.go.id/lowongan-dalam-negeri/lowongan/{second}",
            "title": "Data Analyst",
            "employer": "Example Employer",
            "location": "Jakarta",
            "snippet": "Jakarta",
        }
    ]
    assert [params for params, _ in requests] == ["", "page=2"]
    assert requests[0][1] == requests[1][1]


@pytest.mark.parametrize("different_query", [False, True])
def test_loker_next_page_preserves_the_search(monkeypatch, different_query):
    requests = []
    path = "/cari-lowongan-kerja/page/2"

    def read(url, deadline):
        requests.append((url, deadline))
        identifier = len(requests)
        html = (
            f'<article data-id="{identifier}"><a href="/teknologi/data/analyst-{identifier}.html">'
            "<h3>Data Analyst</h3></a></article>"
        )
        if identifier == 1:
            term = "sales" if different_query else "analyst"
            html += f'<a rel="next" href="{path}?q={term}">Next</a>'
        return html

    monkeypatch.setattr(marketplace_search, "_read_html", read)
    leads = marketplace_search.iter_loker("analyst", limit=None)
    assert next(leads)["url"].endswith("analyst-1.html")
    if different_query:
        with pytest.raises(SourceError, match="unexpected next-page link"):
            next(leads)
        assert len(requests) == 1
    else:
        assert [lead["url"] for lead in leads] == ["https://www.loker.id/teknologi/data/analyst-2.html"]
        assert requests[1] == (f"https://www.loker.id{path}?q=analyst", requests[0][1])


def test_karirhub_follows_navigation_beyond_two_pages(monkeypatch):
    pages = []

    def read(url, deadline):
        page = int(parse_qs(urlsplit(url).query).get("page", ["1"])[0])
        pages.append(page)
        disabled = 'aria-disabled="true"' if page == 3 else ""
        title = "Backend Engineer" if page == 3 else "Sales"
        return f"""
            <div class="text-card-foreground"><h4>
            <a href="/lowongan-dalam-negeri/lowongan/00000000-0000-0000-0000-{page:012d}">{title}</a>
            </h4></div>
            <nav aria-label="pagination"><a aria-label="Go to next page" {disabled}>Next</a></nav>
        """

    monkeypatch.setattr(marketplace_search, "_read_html", read)
    assert [row["title"] for row in marketplace_search.iter_karirhub("backend")] == ["Backend Engineer"]
    assert pages == [1, 2, 3]
