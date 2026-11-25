"""Search the public Himalayas index using published occupational terms."""

from datetime import UTC, datetime
from time import monotonic
from urllib.parse import urlencode, urlsplit

from . import sources
from .occupation_terms import public_occupations

HOME = "https://himalayas.app/jobs"
SEARCH = "https://himalayas.app/jobs/api/search"


def _date(value):
    if type(value) is int and 0 < value < 253402300800:
        return datetime.fromtimestamp(value, UTC).isoformat()
    return None


def _job(row):
    url = sources._https_link(row.get("guid"))
    if not url or urlsplit(url).hostname != "himalayas.app":
        raise ValueError("Himalayas returned a listing without a valid source link.")
    countries = [x for x in sources._items(row.get("locationRestrictions")) if isinstance(x, str) and x]
    return sources._job(
        source="Himalayas",
        source_id=url,
        title=row.get("title"),
        employer=row.get("companyName"),
        url=url,
        source_url=url,
        verification="Public job feed",
        arrangement="Remote",
        location=", ".join(countries),
        eligible_countries=countries,
        description=sources._html_text(row.get("description") or row.get("excerpt")),
        posted_at=_date(row.get("pubDate")),
        deadline=_date(row.get("expiryDate")),
        employment_type=sources._employment(row.get("employmentType")),
        seniority=", ".join(sources._items(row.get("seniority"))),
        evidence={
            "provider": "Himalayas",
            "expiry_field": "expiryDate",
            "categories": sources._items(row.get("categories")),
        },
        **sources._salary(
            row.get("minSalary"), row.get("maxSalary"), row.get("currency"), row.get("salaryPeriod")
        ),
    )


def collect(store, queries):
    # Always revalidate online. Only the last search is cached, so changing careers does not grow the cache.
    previous = store.get_setting("himalayas_pages", {})
    current = {}
    listings = {}
    deadline = monotonic() + 30
    for term in public_occupations(queries, limit=2) or [""]:
        params = {"q": term, "page": 1} if term else {"page": 1}
        cached = previous.get(term, {})
        validators = dict(cached.get("validators", {}))
        payload = sources._read_json(SEARCH + "?" + urlencode(params), deadline, validators=validators)
        if payload is None:
            rows = cached["jobs"]
        else:
            rows = [_job(row) for row in sources._checked_rows(sources._mapping(payload).get("jobs"))]
        current[term] = {"validators": validators, "jobs": rows}
        stamp = datetime.now(UTC).isoformat()
        for job in rows:
            if not job["deadline"] or job["deadline"] > stamp:
                listings[job["source_id"]] = job
    store.set_setting("himalayas_pages", current)
    return list(listings.values())
