"""Public Dealls search and the curated Indonesia employer boards."""

import re
from html.parser import HTMLParser
from math import isfinite
from time import monotonic
from urllib.parse import urlencode, urljoin, urlsplit

from jobintel.sources import SourceError, _read_html

EMPLOYER_BOARDS = (
    ("GoTo Group", "Lever", "GoToGroup"),
    ("Xendit", "Greenhouse", "xendit"),
    ("aCommerce", "Greenhouse", "acommerce"),
    ("StraitsX", "Greenhouse", "straitsx"),
)

_DEALLS = "https://dealls.com"
_LISTING_PATH = re.compile(r"/(?:en/)?loker/[a-zA-Z0-9_.%-]+~[a-zA-Z0-9_.%-]+")
_WORKPLACE = re.compile(r"(On-site|Hybrid|Remote)(?:\s*[•·]\s*(.+))?", re.IGNORECASE)


def _listing_url(href):
    try:
        url = urlsplit(urljoin(_DEALLS, href))
    except ValueError:
        return ""
    if url.scheme == "https" and url.netloc == "dealls.com" and _LISTING_PATH.fullmatch(url.path):
        return _DEALLS + url.path.removeprefix("/en")
    return ""


class _DeallsResults(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results = {}
        self.no_results = False
        self._card = None
        self._field = ""
        self._parts = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "a":
            href = attributes.get("href")
            url = _listing_url(href) if href and "data-index" in attributes else ""
            self._card = {"url": url, "source": "Dealls", "snippet": ""} if url else None
        elif tag == "h5" or (self._card is not None and tag in {"h2", "span"}):
            self._field = tag
            self._parts = []
        elif tag == "img" and self._card is not None:
            alt = attributes.get("alt") or ""
            if alt.startswith("Logo ") and (employer := alt.removeprefix("Logo ").strip()):
                self._card.setdefault("employer", employer)

    def handle_data(self, data):
        if self._field:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._card is not None:
            if self._card.get("title"):
                self.results.setdefault(self._card["url"], self._card)
            self._card = None
        elif tag == self._field:
            value = " ".join("".join(self._parts).split())
            self._field = ""
            if tag == "h5" and "belum ada di sini" in value.casefold():
                self.no_results = True
            elif tag == "h2" and self._card is not None:
                self._card["title"] = value
            elif tag == "span" and self._card is not None and (match := _WORKPLACE.fullmatch(value)):
                self._card["snippet"] = value
                self._card["arrangement"] = match[1]
                if match[2]:
                    self._card["location"] = match[2]


def search_indonesia(query: str, *, timeout: float = 15, limit: int | None = 10) -> list[dict[str, str]]:
    """Fetch the first public Dealls result page for a role or skill term."""
    query = query.strip()
    if not query or (limit is not None and limit <= 0):
        return []
    if not isfinite(timeout) or timeout <= 0:
        raise ValueError("The search timeout must be positive and finite.")
    url = f"{_DEALLS}/loker?{urlencode({'search': query})}"
    html = _read_html(url, monotonic() + timeout)
    results = _DeallsResults()
    results.feed(html)
    results.close()
    if not results.results and not results.no_results:
        raise SourceError("invalid_response", "Dealls did not return a recognizable search results page.")
    return list(results.results.values())[:limit]
