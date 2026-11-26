import pytest

from jobintel.freeserp import search_freeserp
from jobintel.sources import SourceError


def test_web_index_pages_to_its_limit_and_sends_only_search_parameters():
    offsets = []

    def get_json(url, *, params, provider, deadline):
        offset = params["from"]
        assert url == "https://freeserp.ai/api.php"
        assert params == {"index": "web", "q": "backend developer Indonesia", "size": 25, "from": offset}
        assert provider == "FreeSerp"
        rows = [
            {"url": f"https://www.example.org/role/{i}", "title": "<b>Developer</b>", "snippet": "Details"}
            for i in range(offset, offset + 25)
        ]
        offsets.append(offset)
        return {"ok": True, "from": offset, "index": "web", "total": 100, "results": rows}

    leads = list(search_freeserp("backend developer Indonesia", get_json=get_json))
    assert len(leads) == 100
    assert offsets == [0, 25, 50, 75]
    assert leads[-1] == {
        "title": "Developer",
        "source": "example.org",
        "url": "https://www.example.org/role/99",
        "snippet": "Details",
    }


def test_partial_page_drops_duplicate_and_invalid_links():
    good = {"url": "https://example.org/vacancy/123", "title": "Job"}
    rows = [good, good, {**good, "url": "https://example.org@other.org/role"}, {"title": "No URL"}]
    result = list(
        search_freeserp(
            "job",
            get_json=lambda *a, **k: {
                "ok": True,
                "index": "web",
                "from": 0,
                "results": rows,
            },
        )
    )
    assert [lead["url"] for lead in result] == [good["url"]]


def test_unavailable_web_index_does_not_expose_homepage_fallback():
    def get_json(*args, **kwargs):
        return {"ok": True, "index": "sites", "engine_fallback": True, "results": []}

    with pytest.raises(SourceError, match="web index is currently unavailable"):
        list(search_freeserp("job", get_json=get_json))
