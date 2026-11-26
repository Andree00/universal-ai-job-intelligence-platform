"""Search the public FreeSerp Global web index for candidate source pages."""

from collections.abc import Callable, Iterator
from time import monotonic
from urllib.parse import urlsplit

from . import sources

_API = "https://freeserp.ai/api.php"
_PAGE_SIZE = 25
_MAX_CANDIDATES = 100  # FreeSerp Global's documented per-query result window.


def search_freeserp(query: str, *, get_json: Callable) -> Iterator[dict[str, str]]:
    """Yield indexed pages. The caller verifies vacancy and location evidence."""
    deadline = monotonic() + 25
    seen = set()
    for offset in range(0, _MAX_CANDIDATES, _PAGE_SIZE):
        data = get_json(
            _API,
            params={"index": "web", "q": query, "size": _PAGE_SIZE, "from": offset},
            provider="FreeSerp",
            deadline=deadline,
        )
        if data.get("ok") is not True or data.get("index") != "web" or data.get("engine_fallback"):
            raise sources.SourceError("unavailable", "FreeSerp's web index is currently unavailable.")
        if data.get("from") != offset:
            raise sources.SourceError("invalid_response", "FreeSerp returned an unexpected page.")
        rows = sources._checked_rows(data.get("results"))
        if len(rows) > _PAGE_SIZE:
            raise sources.SourceError("invalid_response", "FreeSerp exceeded the requested page size.")
        for row in rows:
            url = sources._https_link(row.get("url"))
            title = sources._html_text(row.get("title"))
            if url and title and url not in seen:
                seen.add(url)
                yield {
                    "title": title,
                    "url": url,
                    "source": urlsplit(url).hostname.removeprefix("www."),
                    "snippet": sources._html_text(row.get("snippet"))[:500],
                }
        total = data.get("total")
        if len(rows) < _PAGE_SIZE or (type(total) is int and offset + len(rows) >= total):
            return
