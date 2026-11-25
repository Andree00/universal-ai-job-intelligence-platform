"""Read-only cross-employer discovery from official public job feeds."""

import json
import re
from datetime import UTC, datetime
from time import monotonic, time
from urllib.parse import urlencode, urlsplit

from jobintel import sources

_ARBEITNOW_API = "https://www.arbeitnow.com/api/job-board-api"
_JOBICY_API = "https://jobicy.com/api/jobs"
_ARBEITNOW_SLUG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,511}")
PUBLIC_LINKS = {"Arbeitnow": "https://www.arbeitnow.com/", "Jobicy": "https://jobicy.com/"}
AUTO_SOURCES = tuple(PUBLIC_LINKS)
_CACHE_SECONDS = {"Arbeitnow": 3600, "Jobicy": 1800}
_PAGE_LIMIT = {"Arbeitnow": 2, "Jobicy": 3}
_JOBICY_COUNT = 100


def _epoch_seconds(value):
    if type(value) is int and value > 0:
        try:
            return datetime.fromtimestamp(value, tz=UTC).isoformat()
        except (OSError, OverflowError, ValueError):
            pass
    return None


def _labels(value):
    return list(dict.fromkeys(label for item in sources._items(value) if (label := sources._text(item))))


def _arbeitnow_job(row):
    link = sources._https_link(row.get("url"))
    slug = sources._text(row.get("slug"))
    if not _ARBEITNOW_SLUG.fullmatch(slug):
        raise ValueError("The listing does not include a valid Arbeitnow identifier.")
    types = _labels(row.get("job_types"))
    employment_types = {
        kind for label in types if (kind := sources._employment(label)) in sources._EMPLOYMENT_TYPES.values()
    }
    return sources._job(
        source="Arbeitnow",
        source_id=slug,
        title=row.get("title"),
        employer=row.get("company_name"),
        url=link,
        source_url=link,
        verification="Public job feed",
        description=sources._html_text(row.get("description")),
        location=sources._text(row.get("location")),
        arrangement="Remote" if row.get("remote") is True else "Unknown",
        employment_type=next(iter(employment_types)) if len(employment_types) == 1 else "",
        posted_at=_epoch_seconds(row.get("created_at")),
        evidence={
            "feed_url": _ARBEITNOW_API,
            "date_field": "created_at",
            "remote": row.get("remote"),
            "source_tags": _labels(row.get("tags")),
            "employment_types": types,
        },
    )


def _arbeitnow(deadline):
    for page in range(1, _PAGE_LIMIT["Arbeitnow"] + 1):
        payload = sources._mapping(sources._read_json(f"{_ARBEITNOW_API}?page={page}", deadline))
        rows = sources._checked_rows(payload.get("data"))
        links = sources._mapping(payload.get("links"))
        if "next" not in links:
            raise ValueError("The response is missing its pagination information.")
        yield from map(_arbeitnow_job, rows)
        # Follow the advertised continuation via the fixed API endpoint, never a feed-supplied URL.
        if not rows or not links["next"]:
            return


def _jobicy_job(row):
    link = sources._https_link(row.get("url"))
    if not link or urlsplit(link).hostname not in {"jobicy.com", "www.jobicy.com"}:
        raise ValueError("The listing does not include a valid Jobicy URL.")
    geography = sources._text(row.get("jobGeo"))
    industries = _labels(row.get("jobIndustry"))
    types = _labels(row.get("jobType"))
    period = sources._text(row.get("salaryPeriod")).casefold()
    return sources._job(
        source="Jobicy",
        source_id=sources._record_id(row.get("id")),
        title=row.get("jobTitle"),
        employer=row.get("companyName"),
        url=link,
        source_url=link,
        verification="Public job feed",
        description=sources._html_text(row.get("jobDescription") or row.get("jobExcerpt")),
        location=geography,
        arrangement="Remote",
        employment_type=sources._employment(types[0]) if len(types) == 1 else "",
        seniority=sources._text(row.get("jobLevel")),
        industry=industries[0] if len(industries) == 1 else "",
        posted_at=sources._timestamp(row.get("pubDate")),
        evidence={
            "feed_url": _JOBICY_API,
            "date_field": "pubDate",
            "remote_geography": geography,
            "source_categories": industries,
            "employment_types": types,
        },
        **sources._salary(
            row.get("salaryMin"),
            row.get("salaryMax"),
            row.get("salaryCurrency"),
            "annual" if period == "yearly" else period,
        ),
    )


def _jobicy(deadline):
    filters = {"count": _JOBICY_COUNT}
    seen_cursors = set()
    for _ in range(_PAGE_LIMIT["Jobicy"]):
        payload = sources._mapping(sources._read_json(f"{_JOBICY_API}?{urlencode(filters)}", deadline))
        rows = sources._checked_rows(payload.get("jobs"))
        if (
            payload.get("success") is not True
            or payload.get("jobCount") != len(rows)
            or len(rows) > _JOBICY_COUNT
            or "nextCursor" not in payload
        ):
            raise ValueError("The response contains incomplete feed data.")
        cursor = payload["nextCursor"]
        if cursor is not None and (
            not isinstance(cursor, str) or not cursor or len(cursor) > 2048 or cursor in seen_cursors
        ):
            raise ValueError("The feed returned invalid or repeated continuation data.")
        if payload.get("hasMore") is not (cursor is not None):
            raise ValueError("The response contains inconsistent continuation data.")
        for row in rows:
            if sources._text(row.get("status")).casefold() not in {"closed", "expired"}:
                yield _jobicy_job(row)
        if cursor is None:
            return
        seen_cursors.add(cursor)
        filters["cursor"] = cursor


_COLLECTORS = {"Arbeitnow": _arbeitnow, "Jobicy": _jobicy}


def _state(db, key):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else {}


def _save_state(db, key, state):
    db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, json.dumps(state, ensure_ascii=False)))


def collect_public(source: str, store) -> list[dict]:
    """Read a fixed public feed or reuse its recent workspace snapshot."""
    if source not in _COLLECTORS:
        raise sources.SourceError("validation", "Select a supported public discovery feed.")
    deadline = monotonic() + sources._COLLECTION_SECONDS
    budget = sources._RUN_BUDGET.get()
    if budget:
        deadline = min(deadline, budget.deadline)
    key = f"public_feed.v1.{source}"
    with store.connection(True) as db:
        state = _state(db, key)
        stamp = time()
        if stamp < state.get("fresh_until", 0):
            return state["jobs"]
        if stamp < state.get("retry_at", 0):
            raise sources.SourceError("rate_limited", "The provider asked this app to wait before retrying.")
        if stamp < state.get("lease_until", 0):
            raise sources.SourceError("busy", "The public feed is already refreshing in this workspace.")
        lease_until = stamp + sources._COLLECTION_SECONDS + sources._TIMEOUT
        _save_state(db, key, {"lease_until": lease_until})
    snapshot = {}
    try:
        jobs = {}
        for job in _COLLECTORS[source](deadline):
            jobs.setdefault(job["source_id"], job)
        if monotonic() >= deadline:
            raise sources._time_error(deadline)
        result = list(jobs.values())
        snapshot = {"fresh_until": time() + _CACHE_SECONDS[source], "jobs": result}
        return result
    except sources.SourceError as error:
        if error.kind == "rate_limited" or error.retry_after is not None:
            snapshot = {"retry_at": time() + max(1, error.retry_after or 0)}
        raise
    except (ValueError, TypeError) as error:
        raise sources.SourceError(
            "invalid_response", f"Could not normalize the {source} feed. {error}"
        ) from error
    finally:
        with store.connection(True) as db:
            if _state(db, key).get("lease_until") == lease_until:
                _save_state(db, key, snapshot)
