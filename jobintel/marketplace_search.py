"""Read-only vacancy links from the public Loker.id and Karirhub pages."""

import re
from collections.abc import Iterator
from html.parser import HTMLParser
from time import monotonic
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

from jobintel.sources import SourceError, _https_link, _read_html

_LOKER = "https://www.loker.id"
_KARIRHUB = "https://karirhub.kemnaker.go.id"
_KARIRHUB_PATH = "/lowongan-dalam-negeri/lowongan"
_LOKER_LISTING = re.compile(r"/(?:[a-zA-Z0-9_%-]+/){2}[a-zA-Z0-9_%-]+\.html")
_KARIRHUB_LISTING = re.compile(
    rf"{_KARIRHUB_PATH}/(?:[a-zA-Z0-9_%,.&'()+!~*-]+-)?[0-9a-f]{{8}}(?:-[0-9a-f]{{4}}){{3}}-[0-9a-f]{{12}}"
)
_WORD = re.compile(r"[^\W_]+(?:[+#]+)?")
_TIMEOUT = 8
_MAX_PAGES = 10
_PARTNERS = {"Glints TapLoker", "HiredToday", "Kalibrr Indonesia", "Redy", "Toploker"}
_ARRANGEMENTS = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "Onsite", "on-site": "Onsite"}


def _listing_link(origin, pattern, href):
    try:
        href = _https_link(urljoin(origin, href)) if href else ""
    except ValueError:
        return ""
    if not href:
        return ""
    target = urlsplit(href)
    if target.netloc == urlsplit(origin).netloc and pattern.fullmatch(target.path):
        return origin + target.path
    return ""


class _Cards(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.leads = {}
        self.card = None
        self.field = None
        self.parts = []

    def capture(self, tag, name):
        self.field = (tag, name)
        self.parts = []

    def handle_data(self, data):
        if self.field:
            self.parts.append(data)

    def end_field(self, tag):
        if self.field and tag == self.field[0]:
            value = " ".join("".join(self.parts).split())
            if value:
                self.card[self.field[1]] = value
            self.field = None

    def store_card(self):
        if self.card.get("title") and self.card.get("url"):
            self.card["snippet"] = " · ".join(
                self.card[key] for key in ("location", "arrangement") if self.card.get(key)
            )
            self.leads.setdefault(self.card["url"], self.card)
        self.card = None
        self.field = None


class _LokerCards(_Cards):
    def __init__(self):
        super().__init__()
        self.no_results = False
        self.next_page = ""
        self.anchor = ""

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if tag == "a" and "next" in (attributes.get("rel") or "").split():
            self.next_page = attributes.get("href") or ""
        if tag == "article" and re.fullmatch(r"[0-9]+", attributes.get("data-id") or ""):
            self.card = {"source": "Loker.id"}
            self.anchor = ""
        elif self.card is not None:
            if tag == "a":
                self.anchor = _listing_link(_LOKER, _LOKER_LISTING, attributes.get("href"))
            elif tag == "h3" and self.anchor:
                self.card["url"] = self.anchor
                self.capture(tag, "title")
            elif tag == "span" and "text-secondary-600" in classes and "title" not in self.card:
                self.capture(tag, "employer")
            elif tag == "span" and attributes.get("translate") == "no" and "mt-0.5" in classes:
                self.capture(tag, "location")
            elif tag == "span" and "badge-small" in classes:
                self.capture(tag, "badge")

    def handle_data(self, data):
        super().handle_data(data)
        if data.strip() == "Jangan khawatir, silahkan coba cari lagi dengan kriteria berbeda":
            self.no_results = True

    def handle_endtag(self, tag):
        self.end_field(tag)
        if self.card is not None and (
            arrangement := _ARRANGEMENTS.get(self.card.pop("badge", "").casefold())
        ):
            self.card["arrangement"] = arrangement
        if tag == "a":
            self.anchor = ""
        elif tag == "article" and self.card is not None:
            self.store_card()


class _KarirhubCards(_Cards):
    def __init__(self):
        super().__init__()
        self.card_depth = 0
        self.in_pagination = False
        self.has_next = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if tag == "nav" and attributes.get("aria-label") == "pagination":
            self.in_pagination = True
        if self.in_pagination and attributes.get("aria-label") == "Go to next page":
            self.has_next = not (
                "disabled" in attributes
                or attributes.get("aria-disabled") == "true"
                or "cursor-not-allowed" in classes
            )
        if tag == "div" and "text-card-foreground" in classes and self.card is None:
            self.card = {"source": "Karirhub"}
        if self.card is None:
            return
        if tag == "div":
            self.card_depth += 1
        elif tag == "a":
            url = _listing_link(_KARIRHUB, _KARIRHUB_LISTING, attributes.get("href"))
            if url:
                self.card["url"] = url
                self.capture(tag, "title")
        elif tag == "p" and {"font-normal", "truncate"}.issubset(classes):
            self.capture(tag, "location" if "text-xs" in classes else "employer")
        elif tag == "p" and "font-semibold" in classes:
            self.capture(tag, "partner")

    def handle_endtag(self, tag):
        if tag == "nav":
            self.in_pagination = False
        if self.card is None:
            return
        self.end_field(tag)
        if tag != "div":
            return
        self.card_depth -= 1
        if self.card_depth == 0:
            partner = self.card.pop("partner", "")
            if partner in _PARTNERS:
                self.card["source"] = f"{partner} via Karirhub"
            self.store_card()


def search_loker(query: str, *, location: str = "", limit: int | None = 10) -> list[dict[str, str]]:
    """Read individual vacancy links from public Loker.id search pages."""
    return list(iter_loker(query, location=location, limit=limit))


def iter_loker(query: str, *, location: str = "", limit: int | None = 10) -> Iterator[dict[str, str]]:
    """Yield individual vacancy links from Loker.id's advertised search pages."""
    if limit is not None and limit <= 0:
        return
    query = query.strip()
    slug = "-".join(location.casefold().split())
    if slug == "bandung":
        slug = "bandung-kota"
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        slug = ""
    path = "/cari-lowongan-kerja"
    params = {}
    if query:
        params["q"] = query
        if slug:
            params["lokasi"] = slug
    elif slug:
        path = f"/lokasi-pekerjaan/{slug}"
    query_suffix = f"?{urlencode(params)}" if params else ""
    url = _LOKER + path + query_suffix
    deadline = monotonic() + _TIMEOUT
    seen = set()
    for page in range(1, _MAX_PAGES + 1):
        cards = _LokerCards()
        cards.feed(_read_html(url, deadline))
        cards.close()
        if not cards.leads and not cards.no_results:
            raise SourceError(
                "invalid_response", "Loker.id did not return a recognizable search results page."
            )
        if cards.leads and seen.issuperset(cards.leads):
            raise SourceError("invalid_response", "Loker.id repeated a results page.")
        for key, lead in cards.leads.items():
            if key in seen:
                continue
            seen.add(key)
            yield lead
            if limit is not None and len(seen) >= limit:
                return
        if not cards.next_page:
            return
        next_path = f"{path}/page/{page + 1}"
        expected = _LOKER + next_path + query_suffix
        try:
            target = urlsplit(urljoin(url, cards.next_page))
            valid = (
                target.scheme == "https"
                and target.netloc == urlsplit(_LOKER).netloc
                and target.path == next_path
                and sorted(parse_qsl(target.query, keep_blank_values=True)) == sorted(params.items())
            )
        except ValueError:
            valid = False
        if not valid:
            raise SourceError("invalid_response", "Loker.id returned an unexpected next-page link.")
        url = expected
    raise SourceError("request_budget", f"Loker.id has more results after {_MAX_PAGES} pages.")


def search_karirhub(query: str, *, limit: int | None = 10) -> list[dict[str, str]]:
    """Match keywords against recent public Karirhub vacancies."""
    leads = []
    try:
        leads.extend(iter_karirhub(query, limit=limit))
    except SourceError:
        if not leads:
            raise
    return leads


def iter_karirhub(query: str, *, limit: int | None = 10) -> Iterator[dict[str, str]]:
    """Match keywords locally while paging through the public recent vacancies."""
    if limit is not None and limit <= 0:
        return
    terms = set(_WORD.findall(query.casefold()))
    deadline = monotonic() + _TIMEOUT
    seen = set()
    matches = 0
    for page in range(1, _MAX_PAGES + 1):
        suffix = f"?page={page}" if page > 1 else ""
        cards = _KarirhubCards()
        cards.feed(_read_html(f"{_KARIRHUB}{_KARIRHUB_PATH}{suffix}", deadline))
        cards.close()
        if not cards.leads:
            raise SourceError("invalid_response", "Karirhub did not return recognizable vacancy links.")
        if seen.issuperset(cards.leads):
            raise SourceError("invalid_response", "Karirhub repeated a results page.")
        for url, lead in cards.leads.items():
            if url in seen:
                continue
            seen.add(url)
            searchable = f"{lead['title']} {lead.get('employer', '')}".casefold()
            if terms <= set(_WORD.findall(searchable)):
                yield lead
                matches += 1
                if limit is not None and matches >= limit:
                    return
        # Older pages omit the navigation markup. Preserve their two-page search.
        if cards.has_next is False or (cards.has_next is None and page >= 2):
            return
    raise SourceError("request_budget", f"Karirhub has more recent vacancies after {_MAX_PAGES} pages.")
