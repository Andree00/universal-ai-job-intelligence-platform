"""Public Dealls search and the curated Indonesia employer boards."""

import json
import re
from collections.abc import Iterator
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
_MAX_PAGES = 10
_PAGE_SIZE = 18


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
        self._reading_metadata = False
        self.metadata = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "script" and attributes.get("id") == "__NEXT_DATA__":
            self._reading_metadata = True
        elif tag == "a":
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
        if self._reading_metadata:
            self.metadata.append(data)
        elif self._field:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self._reading_metadata = False
        elif tag == "a" and self._card is not None:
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

    def has_next(self, query, current_page):
        if not self.metadata and current_page == 1 and len(self.results) < _PAGE_SIZE:
            return False
        try:
            data = json.loads("".join(self.metadata))
            queries = data["props"]["pageProps"]["dehydratedState"]["queries"]
            for entry in queries:
                key = entry["queryKey"]
                if len(key) < 2 or key[0] != "/v1/explore-job/job" or key[1]["search"] != query:
                    continue
                page = entry["state"]["data"]["pages"][0]
                last_page = page["totalPages"]
                if page["page"] == current_page and type(last_page) is int and last_page >= current_page:
                    return current_page < last_page
        except (ValueError, TypeError, KeyError, IndexError) as error:
            raise SourceError("invalid_response", "Dealls returned invalid pagination data.") from error
        raise SourceError("invalid_response", "Dealls returned unexpected pagination data.")


def search_indonesia(query: str, *, timeout: float = 15, limit: int | None = 10) -> list[dict[str, str]]:
    """Fetch public Dealls result pages for a role or skill term."""
    return list(iter_indonesia(query, timeout=timeout, limit=limit))


def iter_indonesia(query: str, *, timeout: float = 15, limit: int | None = 10) -> Iterator[dict[str, str]]:
    """Yield vacancy links from public Dealls search pages."""
    query = query.strip()
    if not query or (limit is not None and limit <= 0):
        return
    if not isfinite(timeout) or timeout <= 0:
        raise ValueError("The search timeout must be positive and finite.")
    deadline = monotonic() + timeout
    params = {"search": query}
    seen = set()
    for page in range(1, _MAX_PAGES + 1):
        if page > 1:
            params["page"] = page
        results = _DeallsResults()
        results.feed(_read_html(f"{_DEALLS}/loker?{urlencode(params)}", deadline))
        results.close()
        if not results.results:
            if results.no_results:
                return
            raise SourceError("invalid_response", "Dealls did not return a recognizable search results page.")
        if seen.issuperset(results.results):
            raise SourceError("invalid_response", "Dealls repeated a results page.")
        for url, lead in results.results.items():
            if url in seen:
                continue
            seen.add(url)
            yield lead
            if limit is not None and len(seen) >= limit:
                return
        if not results.has_next(query, page):
            return
    raise SourceError("request_budget", f"Dealls has more results after {_MAX_PAGES} pages.")
