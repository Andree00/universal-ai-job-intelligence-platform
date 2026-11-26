"""Interactive vacancy search across public listings and an optional web index."""

import json
import os
import re
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import zip_longest
from time import monotonic
from urllib.parse import urlsplit

import httpx

from . import sources
from .freeserp import search_freeserp
from .indonesia_search import EMPLOYER_BOARDS
from .indonesia_search import iter_indonesia as search_indonesia
from .intelligence import _country
from .listing_pages import _country as _published_country_name
from .listing_pages import enrich_listings
from .marketplace_search import iter_karirhub as search_karirhub
from .marketplace_search import iter_loker as search_loker
from .store import canonical_url

_SMART_BOARDS = ("Grab", "Cermaticom", "CarousellGroup", "BoschGroup", "NielsenIQ", "Devoteam")
_SMART_API = "https://api.smartrecruiters.com/v1/companies"
_BRAVE_API = "https://api.search.brave.com/res/v1/web/search"
_KEY_ENV = "JOBINTEL_BRAVE_SEARCH_KEY"
_TIMEOUT = httpx.Timeout(6, connect=3)
_DEADLINE_SECONDS = 8
_PAGINATION_SECONDS = 25
_LOCATION_MAX_LENGTH = 120
_BRAVE_PAGE_SIZE = 20
_BRAVE_MAX_OFFSET = 9
_SMART_PAGE_SIZE = 80
_RESPONSE_LIMIT = 2 * 1024 * 1024
_JOB_PATH = re.compile(
    r"(?:^|/)(?:jobs?|careers?|vacanc(?:y|ies)|positions?|postings?|loker|lowongan)(?:/|$)"
)
_BROWSE_PAGES = {
    "all",
    "all-jobs",
    "browse",
    "explore",
    "home",
    "index",
    "results",
    "search",
    "search-results",
}
_CAREERS_PATHS = {"job-details", "jobdetail", "openings", "recruit", "recruitment", "work-with-us"}
_GREENHOUSE_HOSTS = {"boards.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"}
_LEVER_HOSTS = {"jobs.lever.co", "jobs.eu.lever.co"}
_ATS_HOSTS = (
    _GREENHOUSE_HOSTS
    | _LEVER_HOSTS
    | {
        "apply.workable.com",
        "jobs.ashbyhq.com",
        "jobs.smartrecruiters.com",
    }
)
_BOARD_NAMES = {"glints.com": "Glints", "dealls.com": "Dealls", "jobs.smartrecruiters.com": "SmartRecruiters"}
_SEARCH_WORDS = re.compile(r"[^\W_]+(?:[+#]+)?")
_STOP_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "at",
        "cari",
        "di",
        "for",
        "global",
        "in",
        "job",
        "jobs",
        "kerja",
        "loker",
        "looking",
        "lowongan",
        "near",
        "of",
        "or",
        "the",
        "untuk",
        "with",
        "worldwide",
    ]
)
_PLACE_WORDS = frozenset(
    [
        "bali",
        "bandung",
        "bekasi",
        "bogor",
        "depok",
        "indonesia",
        "jakarta",
        "medan",
        "semarang",
        "surabaya",
        "tangerang",
        "yogyakarta",
    ]
)
_ARRANGEMENTS = {"remote", "hybrid"}
_ROLE_MODIFIERS = {"assistant", "jr", "junior", "lead", "senior", "sr", "staff"}


def _get_json(url, *, params, provider, headers=None, deadline=None):
    request_headers = {"Accept": "application/json", "User-Agent": "JobIntel/1.0 (public job listings)"}
    now = monotonic()
    deadline = min(deadline, now + _DEADLINE_SECONDS) if deadline is not None else now + _DEADLINE_SECONDS
    remaining = deadline - now
    if remaining <= 0:
        raise sources.SourceError("timeout", f"{provider} reached its search time limit.")
    timeout = httpx.Timeout(min(_TIMEOUT.read, remaining), connect=min(_TIMEOUT.connect, remaining))
    try:
        with httpx.stream(
            "GET", url, params=params, headers=request_headers | (headers or {}), timeout=timeout
        ) as response:
            if response.status_code in {401, 403} or (
                provider == "Brave Search" and response.status_code == 422
            ):
                raise sources.SourceError("restricted", f"{provider} rejected the request. Check its access.")
            if response.status_code == 429:
                raise sources.SourceError("rate_limited", f"{provider} reached its request limit.")
            response.raise_for_status()
            chunks = bytearray()
            for chunk in response.iter_bytes():
                if monotonic() >= deadline:
                    raise sources.SourceError("timeout", f"{provider} took too long to respond.")
                chunks.extend(chunk)
                if len(chunks) > _RESPONSE_LIMIT:
                    raise sources.SourceError("response_limit", f"{provider} returned too much data.")
    except httpx.TimeoutException as error:
        raise sources.SourceError("timeout", f"{provider} took too long to respond.") from error
    except httpx.HTTPError as error:
        raise sources.SourceError("network", f"Could not reach {provider}.") from error
    try:
        payload = json.loads(chunks)
        if isinstance(payload, dict):
            return payload
    except (ValueError, TypeError) as error:
        raise sources.SourceError("invalid_response", f"{provider} returned an invalid response.") from error
    raise sources.SourceError("invalid_response", f"{provider} returned an invalid response.")


def _words(value):
    return set(_SEARCH_WORDS.findall(value.casefold())) - _STOP_WORDS


def _primary_terms(query):
    ignored = _STOP_WORDS | _PLACE_WORDS | _ARRANGEMENTS
    topics = list(
        dict.fromkeys(
            word
            for word in _SEARCH_WORDS.findall(query.casefold())
            if word not in ignored and not word.isdecimal()
        )
    )
    return [word for word in topics if word not in _ROLE_MODIFIERS] or topics


def _indonesian_place_terms(place):
    terms = _words(place)
    if terms & _PLACE_WORDS:
        terms.add("indonesia")
    return terms


def _location_phrase(value):
    folded = unicodedata.normalize("NFKD", value.casefold())
    letters = "".join(character for character in folded if not unicodedata.combining(character))
    return " ".join(_SEARCH_WORDS.findall(letters))


def _place_countries(place):
    # A bare short code in an unstructured location can denote a state or region.
    return {
        code
        for component in map(str.strip, place.split(","))
        if (len(component) > 3 or component.casefold() == "uk") and (code := _country(component))
    }


def _location_matches(value, location, *, local):
    requested = [part.strip() for part in location.split(",") if _location_phrase(part)]
    for place in value.split("|"):
        countries = _place_countries(place)
        indonesia = "ID" in countries or (not countries and "indonesia" in _indonesian_place_terms(place))
        if local and not indonesia:
            continue
        if indonesia:
            countries.add("ID")
        phrase = f" {_location_phrase(place)} "
        if all(f" {_location_phrase(part)} " in phrase or _country(part) in countries for part in requested):
            return True
    return False


def _marketplace_postings(query, limit, *, location=""):
    primary_topics = _primary_terms(query)
    requested_places = _words(query) & (_PLACE_WORDS - {"indonesia"})
    requested_arrangements = _words(query) & _ARRANGEMENTS
    leads = search_indonesia(
        primary_topics[0] if primary_topics else location or query,
        limit=None if requested_places or requested_arrangements else limit,
    )
    matches = 0
    for lead in leads:
        if requested_places <= _words(lead.get("location", "")) and (
            not requested_arrangements or lead.get("arrangement", "").casefold() in requested_arrangements
        ):
            yield lead
            matches += 1
            if limit is not None and matches >= limit:
                return


def _site_postings(search, query, limit, *, domestic=False, location_search=False, location=""):
    terms = _words(query)
    requested_places = terms & _PLACE_WORDS
    if domestic:
        requested_places.discard("indonesia")
    requested_arrangements = terms & _ARRANGEMENTS
    keywords = _primary_terms(query)
    browse_cities = (requested_places | (_words(location) & _PLACE_WORDS)) - {"indonesia"}
    options = {"location": next(iter(browse_cities))} if location_search and len(browse_cities) == 1 else {}
    matches = 0
    for lead in search(" ".join(keywords), limit=None, **options):
        if requested_places <= _indonesian_place_terms(lead.get("location", "")) and (
            not requested_arrangements or lead.get("arrangement", "").casefold() in requested_arrangements
        ):
            yield lead
            matches += 1
            if limit is not None and matches >= limit:
                return


def _smart_rows(board, params):
    deadline = monotonic() + _PAGINATION_SECONDS
    offset = 0
    seen_ids = set()
    while True:
        payload = _get_json(
            f"{_SMART_API}/{board}/postings",
            params=params | {"offset": offset},
            provider="SmartRecruiters",
            deadline=deadline,
        )
        rows = sources._checked_rows(payload.get("content"))
        fresh_rows = {}
        for row in rows:
            identifier = sources._text(row.get("id"))
            if identifier not in seen_ids:
                fresh_rows.setdefault(identifier, row)
        if rows and not fresh_rows:
            raise sources.SourceError("invalid_response", "SmartRecruiters repeated a results page.")
        seen_ids.update(fresh_rows)
        yield fresh_rows.values()
        offset += len(rows)
        total = payload.get("totalFound")
        if not rows or (offset >= total if type(total) is int else len(rows) < _SMART_PAGE_SIZE):
            return


def _employer_postings(board, query, limit, *, location=""):
    terms = _words(query)
    requested_places = terms & _PLACE_WORDS
    requested_arrangements = terms & _ARRANGEMENTS
    primary_topics = _primary_terms(query)
    params = {"destination": "PUBLIC", "limit": _SMART_PAGE_SIZE}
    if requested_places:
        params["country"] = "id"
    if primary_topics:
        params["q"] = " ".join(primary_topics[:2])
    if len(requested_arrangements) == 1:
        params["locationType"] = next(iter(requested_arrangements)).upper()
    remaining = limit
    for rows in _smart_rows(board, params):
        leads = _rank_employer_page(
            board, rows, set(primary_topics), requested_places, requested_arrangements, location=location
        )[:remaining]
        yield from leads
        if remaining is not None:
            remaining -= len(leads)
            if not remaining:
                return


def _rank_employer_page(board, rows, keywords, requested_places, requested_arrangements, *, location=""):
    ranked = []
    for row in rows:
        title = sources._text(row.get("name"))
        identifier = sources._text(row.get("id"))
        if not title or not re.fullmatch(r"[0-9]+", identifier) or row.get("visibility") != "PUBLIC":
            continue
        address = sources._mapping(row.get("location"))
        place = ", ".join(filter(None, map(str.strip, sources._text(address.get("fullLocation")).split(","))))
        country = sources._text(address.get("country"))
        country_label = "Indonesia" if country == "id" else country.upper()
        if location:
            country_label = _published_country_name(country)
        if not place:
            place = ", ".join(
                dict.fromkeys(filter(None, (sources._text(address.get(key)) for key in ("city", "region"))))
            )
            place = ", ".join(filter(None, (place, country_label)))
        elif location and country and _country(country) not in _place_countries(place):
            parts = place.split(", ")
            if parts[-1].casefold() == country.casefold():
                parts.pop()
            place = ", ".join([*parts, country_label])
        place_terms = _words(place)
        if country == "id":
            place_terms.add("indonesia")
        employer = sources._text(sources._mapping(row.get("company")).get("name"))
        title_terms = _words(title)
        employer_terms = _words(employer)
        if requested_places and not requested_places <= place_terms:
            continue
        arrangement = "Remote" if address.get("remote") is True else ""
        if address.get("hybrid") is True:
            arrangement = "Hybrid"
        role_matches = len(keywords & (title_terms | employer_terms))
        if keywords and not role_matches:
            continue
        if requested_arrangements and arrangement.casefold() not in requested_arrangements:
            continue
        employment_type = sources._text(sources._mapping(row.get("typeOfEmployment")).get("label"))
        ranked.append(
            (
                (role_matches, sources._text(row.get("releasedDate"))),
                {
                    "title": title,
                    "source": "SmartRecruiters",
                    "employer": employer,
                    "location": place,
                    "arrangement": arrangement,
                    "snippet": " · ".join(filter(None, (place, arrangement, employment_type))),
                    "url": f"https://jobs.smartrecruiters.com/{board}/{identifier}",
                },
            )
        )
    return [lead for _, lead in sorted(ranked, key=lambda item: item[0], reverse=True)]


def _board_postings(employer, source, board, query, limit):
    with sources.request_budget(
        max_requests=1 + sources._MAX_ROWS // sources._PAGE_SIZE,
        max_runtime_seconds=_DEADLINE_SECONDS,
        max_attempts=1,
    ):
        jobs = sources.collect(source, board)
    terms = _words(query)
    requested_places = terms & _PLACE_WORDS
    requested_arrangements = terms & _ARRANGEMENTS
    keywords = set(_primary_terms(query))
    ranked = []
    for job in jobs:
        place = job["location"]
        arrangement = job["arrangement"] if job["arrangement"] != "Unknown" else ""
        if requested_places and not requested_places <= _indonesian_place_terms(place):
            continue
        if requested_arrangements and arrangement.casefold() not in requested_arrangements:
            continue
        title = job["title"]
        title_matches = len(keywords & _words(title))
        employer_matches = len(keywords & (_words(employer) | _words(job["employer"])))
        if keywords and not (title_matches or employer_matches or keywords <= _words(job["description"])):
            continue
        ranked.append(
            (
                (title_matches, employer_matches, job["posted_at"] or ""),
                {
                    "title": title,
                    "source": source,
                    "employer": employer,
                    "location": place,
                    "arrangement": arrangement,
                    "snippet": " · ".join(filter(None, (place, arrangement, job["employment_type"]))),
                    "url": job["url"],
                },
            )
        )
    return [lead for _, lead in sorted(ranked, key=lambda item: item[0], reverse=True)[:limit]]


def _ajaib_postings(query, limit):
    payload = _get_json(
        "https://apply.workable.com/api/v1/widget/accounts/ajaib",
        params={},
        provider="Ajaib",
    )
    keywords = set(_primary_terms(query))
    requested_places = _words(query) & _PLACE_WORDS
    requested_arrangements = _words(query) & _ARRANGEMENTS
    results = []
    for row in sources._checked_rows(payload.get("jobs")):
        title = sources._text(row.get("title"))
        url = sources._https_link(row.get("url"))
        place = ", ".join(filter(None, (sources._text(row.get("city")), sources._text(row.get("country")))))
        if not title or not url or (keywords and not keywords <= _words(title)):
            continue
        if requested_places and not requested_places <= _indonesian_place_terms(place):
            continue
        # The widget exposes telecommuting but does not distinguish hybrid.
        arrangement = "Remote" if row.get("telecommuting") is True else ""
        if requested_arrangements and arrangement.casefold() not in requested_arrangements:
            continue
        results.append(
            {
                "title": title,
                "source": "Ajaib",
                "employer": "Ajaib",
                "location": place,
                "arrangement": arrangement,
                "snippet": place,
                "url": url,
            }
        )
    return results[:limit]


def _himalayas_postings(query, limit, *, location=""):
    from jobintel import himalayas

    # The API publishes country restrictions only. They cannot verify a specific city.
    if _words(location) & (_PLACE_WORDS - {"indonesia"}):
        return
    terms = _primary_terms(query)
    query_terms = _words(query)
    if "hybrid" in query_terms and "remote" not in query_terms:
        return
    requested_places = query_terms & _PLACE_WORDS
    params = {"q": " ".join(terms)}
    if requested_places:
        params.update(country="ID", exclude_worldwide="true")
    deadline = monotonic() + _PAGINATION_SECONDS
    now = datetime.now(UTC).isoformat()
    seen = set()
    page = 1
    count = 0
    while True:
        payload = _get_json(
            himalayas.SEARCH,
            params=params | {"page": page},
            provider="Himalayas",
            deadline=deadline,
        )
        rows = sources._checked_rows(payload.get("jobs"))
        if not rows:
            return
        guids = {sources._text(row.get("guid")) for row in rows} - {""}
        if guids and guids <= seen:
            raise sources.SourceError("invalid_response", "Himalayas repeated a results page.")
        for row in rows:
            try:
                job = himalayas._job(row)
            except (ValueError, TypeError):
                continue
            if job["url"] in seen:
                continue
            seen.add(job["url"])
            if job["deadline"] and job["deadline"] <= now:
                continue
            if terms and not set(terms) <= _words(job["title"]):
                continue
            if requested_places and not requested_places <= _indonesian_place_terms(job["location"]):
                continue
            place = job["location"]
            if location:
                place = " | ".join(map(_published_country_name, job["eligible_countries"]))
            yield {
                "title": job["title"],
                "source": "Himalayas",
                "employer": job["employer"],
                "location": place,
                "arrangement": "Remote",
                "snippet": job["location"],
                "url": job["url"],
            }
            count += 1
            if count == limit:
                return
        seen.update(guids)
        page += 1


def _web_postings(query, key):
    deadline = monotonic() + _PAGINATION_SECONDS
    for offset in range(_BRAVE_MAX_OFFSET + 1):
        payload = _get_json(
            _BRAVE_API,
            params={
                "q": query,
                "count": _BRAVE_PAGE_SIZE,
                "offset": offset,
                "country": "ALL",
                "result_filter": "web",
                "text_decorations": "false",
            },
            provider="Brave Search",
            headers={"X-Subscription-Token": key},
            deadline=deadline,
        )
        items = sources._mapping(payload.get("web")).get("results", [])
        for row in sources._checked_rows(items):
            url = sources._https_link(row.get("url"))
            title = sources._html_text(row.get("title"))
            if not url or not title:
                continue
            host = urlsplit(url).hostname.removeprefix("www.")
            yield {
                "title": title,
                "url": url,
                "source": _BOARD_NAMES.get(host, host),
                "snippet": sources._html_text(row.get("description"))[:500],
            }
        if sources._mapping(payload.get("query")).get("more_results_available") is not True:
            return
    raise sources.SourceError("result_limit", "Brave Search reached its maximum number of pages.")


def _looks_like_listing(url):
    parsed = urlsplit(url)
    host = (parsed.hostname or "").removeprefix("www.")
    path = parsed.path.casefold().rstrip("/")
    path_parts = path.strip("/").split("/")
    if not path or _BROWSE_PAGES.intersection(path_parts):
        return False
    if host in _ATS_HOSTS:
        return len(path_parts) >= 2
    if job_path := _JOB_PATH.search(path):
        return job_path.end() < len(path)
    return host.startswith(("careers.", "jobs."))


def _unique_listing_candidates(leads, keywords):
    seen = set()
    for lead in leads:
        if url := sources._https_link(lead.get("url")):
            parts = urlsplit(url).path.casefold().strip("/").split("/")
            detail_page = bool(parts[-1] and parts[-1] not in _BROWSE_PAGES)
            if _looks_like_listing(url) or (
                detail_page and (_CAREERS_PATHS.intersection(parts[:-1]) or keywords & _words(lead["title"]))
            ):
                identity = _listing_identity(url)
                if identity not in seen:
                    seen.add(identity)
                    yield lead


def _listing_candidates(leads, query, *, local, location=""):
    keywords = set(_primary_terms(query))
    terms = _words(query)
    requested_places = terms & _PLACE_WORDS
    requested_arrangements = terms & _ARRANGEMENTS
    results = []
    for lead in enrich_listings(_unique_listing_candidates(leads, keywords)):
        verified = lead.get("verification") == "Public JobPosting"
        if (local or location) and not verified:
            continue
        if local and (
            not requested_places <= _indonesian_place_terms(lead.get("location", ""))
            or (
                requested_arrangements
                and lead.get("arrangement", "").casefold() not in requested_arrangements
            )
        ):
            continue
        if verified or _looks_like_listing(lead["url"]):
            results.append(lead)
    return results


def _listing_identity(url):
    parsed = urlsplit(url)
    if parsed.hostname == "dealls.com" and parsed.path.startswith("/en/loker/"):
        return canonical_url(parsed._replace(path=parsed.path.removeprefix("/en")).geturl())
    if parsed.hostname == "jobs.smartrecruiters.com":
        posting = re.match(r"^/([^/]+)/([0-9]+)(?:[-/]|$)", parsed.path)
        if posting:
            return f"smartrecruiters:{posting[1].casefold()}:{posting[2]}"
    if parsed.hostname in _GREENHOUSE_HOSTS:
        posting = re.fullmatch(r"/([^/]+)/jobs/([0-9]+)/?", parsed.path)
        if posting:
            return f"greenhouse:{posting[1].casefold()}:{posting[2]}"
    if parsed.hostname in _LEVER_HOSTS:
        posting = re.fullmatch(r"/([^/]+)/([a-zA-Z0-9_-]+)(?:/apply)?/?", parsed.path)
        if posting:
            return f"lever:{parsed.hostname}:{posting[1].casefold()}:{posting[2].casefold()}"
    return canonical_url(url)


def _run_provider(search, *args, **kwargs):
    leads = []
    try:
        leads.extend(search(*args, **kwargs))
    except sources.SourceError as error:
        return leads, error
    return leads, None


def _run_web_provider(query, key, *, local, location=""):
    web_query = " ".join(filter(None, (query, location)))
    if key and len(web_query.split()) < 75:
        web_query += " jobs"
    error = None

    def indexed_leads():
        nonlocal error
        try:
            if key:
                yield from _web_postings(web_query, key)
            else:
                yield from search_freeserp(web_query, get_json=_get_json)
        except sources.SourceError as failure:
            error = failure

    results = _listing_candidates(indexed_leads(), query, local=local, location=location)
    return results, error


def search_jobs(
    query: str,
    *,
    limit: int | None = None,
    local: bool = False,
    location: str = "",
    on_error: Callable[[str, sources.SourceError], None] | None = None,
) -> list[dict[str, str]]:
    """Return ranked leads, optionally requiring evidence of a work location."""
    query = " ".join(query.split()) if isinstance(query, str) else ""
    location = " ".join(location.split()) if isinstance(location, str) else ""
    if (
        (query and not _words(query))
        or len(query) > 500
        or len(query.split()) > 74
        or not (query or location)
    ):
        raise sources.SourceError("validation", "Enter a job search with up to 500 characters and 74 words.")
    if location and (len(location) > _LOCATION_MAX_LENGTH or not _location_phrase(location)):
        raise sources.SourceError(
            "validation", f"Enter a location with up to {_LOCATION_MAX_LENGTH} characters."
        )
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("Choose a positive search result limit.")
    if local and "indonesia" not in _words(query):
        query = f"{query} Indonesia".strip()
    provider_limit = None if location else limit
    key = os.getenv(_KEY_ENV, "").strip()
    first_error = None
    groups = []
    web_provider = "Brave Search" if key else "FreeSerp"
    with ThreadPoolExecutor(max_workers=len(_SMART_BOARDS) + len(EMPLOYER_BOARDS) + 6) as pool:
        requests = [
            (
                "Dealls",
                pool.submit(_run_provider, _marketplace_postings, query, provider_limit, location=location),
            ),
            ("Ajaib", pool.submit(_run_provider, _ajaib_postings, query, provider_limit)),
            (
                "Himalayas",
                pool.submit(_run_provider, _himalayas_postings, query, provider_limit, location=location),
            ),
            (
                "Loker.id",
                pool.submit(
                    _run_provider,
                    _site_postings,
                    search_loker,
                    query,
                    provider_limit,
                    location_search=True,
                    location=location,
                ),
            ),
            (
                "Karirhub",
                pool.submit(
                    _run_provider, _site_postings, search_karirhub, query, provider_limit, domestic=True
                ),
            ),
            (web_provider, pool.submit(_run_web_provider, query, key, local=local, location=location)),
        ]
        requests.extend(
            (
                f"SmartRecruiters ({board})",
                pool.submit(
                    _run_provider, _employer_postings, board, query, provider_limit, location=location
                ),
            )
            for board in _SMART_BOARDS
        )
        requests.extend(
            (
                employer,
                pool.submit(_run_provider, _board_postings, employer, source, board, query, provider_limit),
            )
            for employer, source, board in EMPLOYER_BOARDS
        )
        for provider, request in requests:
            leads, error = request.result()
            if error is not None:
                first_error = first_error or error
                if on_error is not None:
                    on_error(provider, error)
            if error is None or leads:
                groups.append(leads)
    if not groups:
        raise sources.SourceError(
            first_error.kind, "Public job search is temporarily unavailable."
        ) from first_error
    leads = {}
    for row in zip_longest(*groups):
        for lead in filter(None, row):
            key = _listing_identity(
                lead.get("source_url", lead["url"]) if lead.get("verification") else lead["url"]
            )
            previous = leads.get(key, {})
            merged = previous | lead if lead["source"] in sources.SOURCES else lead | previous
            if location and not merged.get("location"):
                merged["location"] = lead.get("location") or previous.get("location", "")
            leads[key] = merged
    results = list(leads.values())
    if location:
        results = [
            lead for lead in results if _location_matches(lead.get("location", ""), location, local=local)
        ]
    elif local:
        results = [
            lead for lead in results if "indonesia" in _indonesian_place_terms(lead.get("location", ""))
        ]
    return results[:limit]
