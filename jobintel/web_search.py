"""Interactive vacancy search across public listings and an optional web index."""

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest
from time import monotonic
from urllib.parse import urlsplit

import httpx

from . import sources
from .indonesia_search import EMPLOYER_BOARDS, search_indonesia
from .marketplace_search import search_karirhub, search_loker
from .store import canonical_url

_SMART_BOARDS = ("Grab", "Cermaticom", "CarousellGroup", "BoschGroup", "NielsenIQ", "Devoteam")
_SMART_API = "https://api.smartrecruiters.com/v1/companies"
_BRAVE_API = "https://api.search.brave.com/res/v1/web/search"
_KEY_ENV = "JOBINTEL_BRAVE_SEARCH_KEY"
_TIMEOUT = httpx.Timeout(6, connect=3)
_DEADLINE_SECONDS = 8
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


def _get_json(url, *, params, provider, headers=None):
    request_headers = {"Accept": "application/json", "User-Agent": "JobIntel/1.0 (public job listings)"}
    deadline = monotonic() + _DEADLINE_SECONDS
    try:
        with httpx.stream(
            "GET", url, params=params, headers=request_headers | (headers or {}), timeout=_TIMEOUT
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


def _marketplace_postings(query, limit):
    primary_topics = _primary_terms(query)
    leads = search_indonesia(primary_topics[0] if primary_topics else query, limit=limit)
    requested_places = _words(query) & (_PLACE_WORDS - {"indonesia"})
    if requested_places:
        leads = [lead for lead in leads if requested_places <= _words(lead.get("location", ""))]
    requested_arrangements = _words(query) & _ARRANGEMENTS
    if requested_arrangements:
        leads = [lead for lead in leads if lead.get("arrangement", "").casefold() in requested_arrangements]
    return leads


def _site_postings(search, query, limit, *, domestic=False, location_search=False):
    terms = _words(query)
    requested_places = terms & _PLACE_WORDS
    if domestic:
        requested_places.discard("indonesia")
    requested_arrangements = terms & _ARRANGEMENTS
    keywords = _primary_terms(query)
    browse_cities = requested_places - {"indonesia"}
    options = {"location": next(iter(browse_cities))} if location_search and len(browse_cities) == 1 else {}
    leads = search(" ".join(keywords), limit=20, **options)
    return [
        lead
        for lead in leads
        if requested_places <= _indonesian_place_terms(lead.get("location", ""))
        and (not requested_arrangements or lead.get("arrangement", "").casefold() in requested_arrangements)
    ][:limit]


def _employer_postings(board, query, limit):
    terms = _words(query)
    requested_places = terms & _PLACE_WORDS
    requested_arrangements = terms & _ARRANGEMENTS
    primary_topics = _primary_terms(query)
    params = {"destination": "PUBLIC", "limit": 80}
    if requested_places:
        params["country"] = "id"
    if primary_topics:
        params["q"] = " ".join(primary_topics[:2])
    if len(requested_arrangements) == 1:
        params["locationType"] = next(iter(requested_arrangements)).upper()
    payload = _get_json(
        f"{_SMART_API}/{board}/postings",
        params=params,
        provider="SmartRecruiters",
    )
    keywords = set(primary_topics)
    ranked = []
    for row in sources._checked_rows(payload.get("content")):
        title = sources._text(row.get("name"))
        identifier = sources._text(row.get("id"))
        if not title or not re.fullmatch(r"[0-9]+", identifier) or row.get("visibility") != "PUBLIC":
            continue
        location = sources._mapping(row.get("location"))
        place = ", ".join(
            filter(None, map(str.strip, sources._text(location.get("fullLocation")).split(",")))
        )
        country = sources._text(location.get("country"))
        if not place:
            place = ", ".join(
                dict.fromkeys(filter(None, (sources._text(location.get(key)) for key in ("city", "region"))))
            )
            place = ", ".join(filter(None, (place, "Indonesia" if country == "id" else country.upper())))
        place_terms = _words(place)
        if country == "id":
            place_terms.add("indonesia")
        employer = sources._text(sources._mapping(row.get("company")).get("name"))
        title_terms = _words(title)
        employer_terms = _words(employer)
        if requested_places and not requested_places <= place_terms:
            continue
        arrangement = "Remote" if location.get("remote") is True else ""
        if location.get("hybrid") is True:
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
    return [lead for _, lead in sorted(ranked, key=lambda item: item[0], reverse=True)[:limit]]


def _board_postings(employer, source, board, query, limit):
    with sources.request_budget(max_requests=3, max_runtime_seconds=_DEADLINE_SECONDS, max_attempts=1):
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


def _himalayas_postings(query, limit):
    from jobintel import himalayas

    terms = _primary_terms(query)
    payload = _get_json(himalayas.SEARCH, params={"q": " ".join(terms), "page": 1}, provider="Himalayas")
    matches = []
    requested_places = _words(query) & _PLACE_WORDS
    for row in sources._checked_rows(payload.get("jobs")):
        try:
            job = himalayas._job(row)
        except (ValueError, TypeError):
            continue
        if terms and not set(terms) <= _words(job["title"]):
            continue
        if requested_places and not requested_places <= _indonesian_place_terms(job["location"]):
            continue
        matches.append(
            {
                "title": job["title"],
                "source": "Himalayas",
                "employer": job["employer"],
                "location": job["location"],
                "arrangement": "Remote",
                "snippet": job["location"],
                "url": job["url"],
            }
        )
    return matches[:limit]


def _web_postings(query, key, limit):
    payload = _get_json(
        _BRAVE_API,
        params={
            "q": f"{query} jobs",
            "count": limit,
            "country": "ALL",
            "result_filter": "web",
            "text_decorations": "false",
        },
        provider="Brave Search",
        headers={"X-Subscription-Token": key},
    )
    items = sources._mapping(payload.get("web")).get("results", [])
    matches = []
    for row in sources._checked_rows(items):
        url = sources._https_link(row.get("url"))
        title = sources._html_text(row.get("title"))
        if not url or not title:
            continue
        parsed = urlsplit(url)
        host = (parsed.hostname or "").removeprefix("www.")
        path = parsed.path.casefold().rstrip("/")
        path_parts = path.strip("/").split("/")
        job_path = _JOB_PATH.search(path)
        if not path or _BROWSE_PAGES.intersection(path_parts):
            continue
        if host in _ATS_HOSTS:
            if len(path_parts) < 2:
                continue
        elif job_path:
            if job_path.end() >= len(path):
                continue
        elif not host.startswith(("careers.", "jobs.")):
            continue
        matches.append(
            {
                "title": title,
                "url": url,
                "source": _BOARD_NAMES.get(host, host),
                "snippet": sources._html_text(row.get("description"))[:500],
            }
        )
    return matches


def _listing_identity(url):
    parsed = urlsplit(url)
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


def search_jobs(query: str, *, limit: int = 20, local: bool = False) -> list[dict[str, str]]:
    """Return ranked search leads with source links for a user-entered query."""
    query = " ".join(query.split()) if isinstance(query, str) else ""
    if not _words(query) or len(query) > 500 or len(query.split()) > 74:
        raise sources.SourceError("validation", "Enter a job search with up to 500 characters and 74 words.")
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("Choose one to twenty search results.")
    if local and "indonesia" not in _words(query):
        query += " Indonesia"
    key = os.getenv(_KEY_ENV, "").strip()
    errors = []
    groups = []
    with ThreadPoolExecutor(max_workers=len(_SMART_BOARDS) + len(EMPLOYER_BOARDS) + 4) as pool:
        requests = [
            pool.submit(_marketplace_postings, query, limit),
            pool.submit(_ajaib_postings, query, limit),
            pool.submit(_himalayas_postings, query, limit),
            pool.submit(_site_postings, search_loker, query, limit, location_search=True),
            pool.submit(_site_postings, search_karirhub, query, limit, domestic=True),
        ]
        if key and not local:
            requests.append(pool.submit(_web_postings, query, key, limit))
        requests.extend(pool.submit(_employer_postings, board, query, limit) for board in _SMART_BOARDS)
        requests.extend(
            pool.submit(_board_postings, employer, source, board, query, limit)
            for employer, source, board in EMPLOYER_BOARDS
        )
        for request in requests:
            try:
                groups.append(request.result())
            except sources.SourceError as error:
                errors.append(error)
    if not groups:
        raise sources.SourceError(
            errors[0].kind, "Public job search is temporarily unavailable."
        ) from errors[0]
    leads = {}
    for row in zip_longest(*groups):
        for lead in filter(None, row):
            key = _listing_identity(lead["url"])
            previous = leads.get(key, {})
            leads[key] = previous | lead if lead["source"] in sources.SOURCES else lead | previous
    results = list(leads.values())
    if local:
        results = [
            lead for lead in results if "indonesia" in _indonesian_place_terms(lead.get("location", ""))
        ]
    return results[:limit]
