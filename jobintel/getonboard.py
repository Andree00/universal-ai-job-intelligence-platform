"""Search Get on Board with public occupation labels and revalidate each response."""

from time import monotonic
from urllib.parse import urlencode, urlsplit

from . import sources
from .occupation_terms import public_occupations
from .public_feeds import _epoch_seconds

SOURCE = "Get on Board"
HOME = "https://www.getonbrd.com/"
_SEARCH = f"{HOME}api/v0/search/jobs"
_CACHE_KEY = "get_on_board.search_pages.v1"
_PER_PAGE = 80
_EXPAND = ("company", "location_cities", "location_regions", "location_tenants", "modality", "seniority")
_WORKPLACES = {"fully_remote": "Remote", "remote_local": "Remote", "hybrid": "Hybrid", "no_remote": "Onsite"}


def _attributes(node):
    return sources._mapping(sources._mapping(node).get("attributes"))


def _related(data, relation):
    return sources._mapping(data.get(relation)).get("data")


def _places(data):
    places = []
    for relation in ("location_cities", "location_tenants", "location_regions"):
        for entry in sources._items(_related(data, relation)):
            detail = _attributes(entry)
            places.append(
                sources._locations(detail.get("name"), [detail.get("country")]).replace(" | ", ", ")
            )
    return sources._locations("", [*places, *sources._items(data.get("countries"))])


def _job(row):
    data = _attributes(row)
    link = sources._https_link(sources._mapping(row.get("links")).get("public_url"))
    if not link or urlsplit(link).hostname not in {"www.getonbrd.com", "getonbrd.com"}:
        raise ValueError("A listing requires its original Get on Board URL.")
    workplace = sources._text(data.get("remote_modality"))
    employer = _attributes(_related(data, "company"))
    work_type = _attributes(_related(data, "modality"))
    seniority = _attributes(_related(data, "seniority"))
    return sources._job(
        source=SOURCE,
        source_id=link,
        title=data.get("title"),
        employer=employer.get("name"),
        url=link,
        source_url=link,
        verification="Public job feed",
        description=sources._description(
            sources._html_text(data.get("projects")),
            *(
                sources._description(
                    sources._html_text(data.get(f"{field}_headline")),
                    sources._html_text(data.get(field)),
                )
                for field in ("functions", "description", "desirable", "benefits")
                if data.get(field)
            ),
        ),
        location=_places(data),
        arrangement=_WORKPLACES.get(workplace, "Remote" if data.get("remote") is True else "Unknown"),
        employment_type=sources._employment(work_type.get("name")),
        seniority=sources._text(seniority.get("name")),
        posted_at=_epoch_seconds(data.get("published_at")),
        evidence={
            "feed_url": _SEARCH,
            "date_field": "published_at",
            "category": sources._text(data.get("category_name")),
            "remote_modality": workplace,
        },
    )


def collect(store, queries) -> list[dict]:
    """Return up to two first pages of current listings from the public jobs index."""
    deadline = monotonic() + sources._COLLECTION_SECONDS
    budget = sources._RUN_BUDGET.get()
    if budget:
        deadline = min(deadline, budget.deadline)
    previous = store.get_setting(_CACHE_KEY, {})
    refreshed = {}
    jobs = {}
    try:
        for term in public_occupations(queries, limit=2) or [""]:
            params = {"query": term} if term else {"featured": "true"}
            query = urlencode(
                {**params, "per_page": _PER_PAGE, "expand[]": _EXPAND, "lang": "en"}, doseq=True
            )
            cached = previous.get(term, {})
            validators = dict(cached.get("validators", {}))
            payload = sources._read_json(f"{_SEARCH}?{query}", deadline, validators=validators)
            if payload is None:
                rows = cached["jobs"]
            else:
                data = sources._checked_rows(sources._mapping(payload).get("data"))
                if len(data) > _PER_PAGE:
                    raise ValueError("The response exceeds the requested page size.")
                rows = [_job(row) for row in data]
            refreshed[term] = {"validators": validators, "jobs": rows}
            for job in rows:
                jobs.setdefault(job["source_id"], job)
        if monotonic() >= deadline:
            raise sources._time_error(deadline)
    except sources.SourceError:
        raise
    except (KeyError, TypeError, ValueError) as error:
        raise sources.SourceError(
            "invalid_response", f"Could not normalize the {SOURCE} feed. {error}"
        ) from error
    store.set_setting(_CACHE_KEY, refreshed)
    return list(jobs.values())
