"""Read-only public job board adapters and local listing import."""

import csv
import hashlib
import io
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from http.client import HTTPException
from math import isfinite
from threading import Lock
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

SOURCES = ("Greenhouse", "Lever", "Lever (EU)", "Ashby")
_LEVER_HOSTS = {"Lever": "api.lever.co", "Lever (EU)": "api.eu.lever.co"}
_BOARD_SLUG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}")
_MAX_RESPONSE_BYTES = 12 * 1024 * 1024
_MAX_CSV_BYTES = 2 * 1024 * 1024
_MAX_ROWS = 1_000
_PAGE_SIZE = 100
_COLLECTION_SECONDS = 30
_TIMEOUT = 6
_MAX_ATTEMPTS = 3
_REQUEST_INTERVAL = 0.5
_HOST_REQUEST_INTERVALS = {"jobicy.com": 1.05}
_MAX_RETRY_WAIT = 3
_RATE_LOCK = Lock()
_NEXT_REQUEST = {}
_THROTTLED_UNTIL = {}
_RUN_BUDGET = ContextVar("jobintel_request_budget", default=None)
_LIST_FIELDS = (
    "required_skills",
    "mandatory_credentials",
    "eligible_countries",
    "required_work_authorizations",
    "required_experience",
    "required_education",
    "other_restrictions",
    "benefits",
    "working_hours",
)
_MANUAL_REQUIRED = {"title", "employer", "url"}
_MANUAL_OPTIONAL = {
    "description",
    "location",
    "arrangement",
    "salary_min",
    "salary_max",
    "currency",
    "period",
    "posted_at",
    "employment_type",
    "seniority",
    "eligibility_complete",
    "industry",
    "timezone",
    "deadline",
    "visa_sponsorship",
    "relocation_required",
    "requisition_id",
    "salary_basis",
    "pay_relationship",
    "occupation",
    "specialization",
    "country",
    "region",
    "city",
    *_LIST_FIELDS,
}
_ARRANGEMENTS = {
    "remote": "Remote",
    "hybrid": "Hybrid",
    "onsite": "Onsite",
    "on-site": "Onsite",
    "on site": "Onsite",
    "unknown": "Unknown",
}
_PERIODS = {
    "annual": "annual",
    "monthly": "monthly",
    "hourly": "hourly",
    "1 year": "annual",
    "1 month": "monthly",
    "1 hour": "hourly",
    "per-year-salary": "annual",
    "per-month-salary": "monthly",
    "per-hour-wage": "hourly",
}


class SourceError(ValueError):
    """A source failure with a category suitable for the discovery UI."""

    def __init__(self, kind, message, *, retry_after=None):
        self.kind = kind
        self.retry_after = retry_after
        super().__init__(message)


@dataclass
class _RequestBudget:
    max_requests: int
    deadline: float
    requests_used: int = 0
    max_attempts: int = _MAX_ATTEMPTS

    def check(self):
        if monotonic() >= self.deadline:
            raise SourceError("runtime_budget", "The research run reached its time limit.")
        if self.requests_used >= self.max_requests:
            raise SourceError("request_budget", "The research run reached its request limit.")


@contextmanager
def request_budget(max_requests, max_runtime_seconds, max_attempts=_MAX_ATTEMPTS):
    """Share limits on HTTP attempts and elapsed time across board refreshes."""
    if type(max_requests) is not int or max_requests < 1:
        raise ValueError("The request limit must be a positive integer.")
    if not isfinite(max_runtime_seconds) or max_runtime_seconds <= 0:
        raise ValueError("The research time limit must be positive and finite.")
    if type(max_attempts) is not int or not 1 <= max_attempts <= _MAX_ATTEMPTS:
        raise ValueError("Choose one to three HTTP attempts per request.")
    budget = _RequestBudget(max_requests, monotonic() + max_runtime_seconds, max_attempts=max_attempts)
    token = _RUN_BUDGET.set(budget)
    try:
        yield budget
    finally:
        _RUN_BUDGET.reset(token)


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = build_opener(_RejectRedirects())


def _time_error(deadline):
    budget = _RUN_BUDGET.get()
    if budget and budget.deadline <= deadline:
        return SourceError("runtime_budget", "The research run reached its time limit.")
    return SourceError("timeout", "The board refresh reached its time limit.")


def _pace(host, deadline):
    with _RATE_LOCK:
        now = monotonic()
        cooldown = _THROTTLED_UNTIL.get(host, now)
        if cooldown - now > _MAX_RETRY_WAIT:
            raise SourceError(
                "rate_limited",
                "The provider asked this app to wait before retrying.",
                retry_after=cooldown - now,
            )
        next_request = max(now, _NEXT_REQUEST.get(host, now), cooldown)
        if next_request >= deadline:
            raise _time_error(deadline)
        interval = _HOST_REQUEST_INTERVALS.get(host, _REQUEST_INTERVAL)
        _NEXT_REQUEST[host] = next_request + interval
    sleep(max(0, next_request - monotonic()))


def _retry_wait(header, attempt):
    if header:
        try:
            return max(0, float(int(header)))
        except (ValueError, OverflowError):
            try:
                retry_at = parsedate_to_datetime(header)
                return max(0, (retry_at - datetime.now(UTC)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    return _REQUEST_INTERVAL * (2**attempt)


def _read_json(url, deadline, *, validators=None):
    return _read_response(url, deadline, "application/json", json.loads, "JSON", validators=validators)


def _read_html(url, deadline):
    return _read_response(url, deadline, "text/html", lambda body: body.decode("utf-8"), "HTML")


def _read_response(url, deadline, content_type, decode, format_name, *, validators=None):
    request = Request(
        url,
        headers={
            "Accept": content_type,
            "User-Agent": "JobIntel/1.0 (public job listings)",
        },
    )
    if validators is not None:
        for field, header in (("etag", "If-None-Match"), ("modified", "If-Modified-Since")):
            if validators.get(field):
                request.add_header(header, validators[field])
    host = urlsplit(url).netloc
    budget = _RUN_BUDGET.get()
    attempts = budget.max_attempts if budget else _MAX_ATTEMPTS
    for attempt in range(attempts):
        if budget:
            budget.check()
        _pace(host, deadline)
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise _time_error(deadline)
        if budget:
            budget.requests_used += 1
        wait = _retry_wait(None, attempt)
        try:
            with _OPENER.open(request, timeout=min(_TIMEOUT, remaining)) as response:
                if response.headers.get_content_type() != content_type:
                    raise SourceError("invalid_response", f"The board did not return {format_name}.")
                chunks = bytearray()
                while monotonic() < deadline:
                    chunk = response.read1(64 * 1024)
                    if not chunk:
                        if monotonic() >= deadline:
                            raise _time_error(deadline)
                        parsed = decode(chunks)
                        if validators is not None:
                            validators.update(
                                etag=response.headers.get("ETag"),
                                modified=response.headers.get("Last-Modified"),
                            )
                        return parsed
                    chunks.extend(chunk)
                    if len(chunks) > _MAX_RESPONSE_BYTES:
                        raise SourceError("response_limit", "The board response exceeded 12 MiB.")
                raise _time_error(deadline)
        except HTTPError as error:
            code = error.code
            retry_header = error.headers.get("Retry-After")
            wait = _retry_wait(retry_header, attempt)
            error.close()
            if (
                code == 304
                and validators is not None
                and (validators.get("etag") or validators.get("modified"))
            ):
                return None
            if code in (404, 410):
                raise SourceError("not_found", "The public board was not found. Check its slug.") from error
            if code in (401, 403):
                raise SourceError("restricted", "The provider denied access to this board.") from error
            if code == 429:
                with _RATE_LOCK:
                    cooldown = monotonic() + wait
                    _THROTTLED_UNTIL[host] = max(cooldown, _THROTTLED_UNTIL.get(host, cooldown))
                failure = SourceError(
                    "rate_limited", "The provider throttled the request. Try again later.", retry_after=wait
                )
            elif code in (408, 500, 502, 503, 504):
                failure = SourceError(
                    "unavailable",
                    f"The provider returned HTTP {code}.",
                    retry_after=wait if retry_header else None,
                )
            else:
                raise SourceError("http_error", f"The board request returned HTTP {code}.") from error
        except SourceError:
            raise
        except (RecursionError, ValueError) as error:
            raise SourceError("invalid_response", f"The board returned invalid {format_name}.") from error
        except (URLError, OSError, HTTPException):
            failure = SourceError("network", "Could not connect to the public board or read its response.")
        if monotonic() >= deadline:
            raise _time_error(deadline)
        if attempt + 1 == attempts or wait > _MAX_RETRY_WAIT:
            raise failure
        if budget:
            budget.check()
        if monotonic() + wait >= deadline:
            raise _time_error(deadline)
        sleep(wait)


def _text(value):
    return value.strip() if isinstance(value, str) else ""


class _PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden = True
        elif tag in {"br", "p", "li", "div", "tr", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = False
        elif tag in {"p", "li", "div", "tr", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _html_text(value, escaped=False):
    parser = _PlainText()
    value = _text(value)
    parser.feed(unescape(value) if escaped else value)
    parser.close()
    return "\n".join(line for line in map(str.strip, "".join(parser.parts).splitlines()) if line)


def _https_link(value):
    link = _text(value)
    if (
        not link
        or len(link) > 2_048
        or "\\" in link
        or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in link)
    ):
        return ""
    try:
        parsed = urlsplit(link)
        if (
            parsed.scheme == "https"
            and parsed.hostname
            and "@" not in parsed.netloc
            and parsed.port in (None, 443)
        ):
            return link
    except ValueError:
        pass
    return ""


def _timestamp(value):
    value = _text(value)
    if not value:
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value).isoformat()
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is not None:
            timestamp = timestamp.astimezone(UTC)
        return timestamp.isoformat()
    except (OverflowError, ValueError):
        return None


def _milliseconds_timestamp(value):
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        try:
            return datetime.fromtimestamp(value / 1_000, tz=UTC).isoformat()
        except (OSError, OverflowError, ValueError):
            pass
    return None


def _amount(value):
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        amount = float(value)
    except (TypeError, OverflowError, ValueError):
        return None
    return amount if isfinite(amount) and amount >= 0 else None


def _salary(minimum=None, maximum=None, currency=None, period=None):
    lower, upper = _amount(minimum), _amount(maximum)
    code = _text(currency).upper()
    unit = _PERIODS.get(_text(period).casefold())
    if not re.fullmatch(r"[A-Z]{3}", code) or unit is None or (lower is None and upper is None):
        return {}
    if (minimum not in (None, "") and lower is None) or (maximum not in (None, "") and upper is None):
        return {}
    if lower is not None and upper is not None and lower > upper:
        return {}
    return {"salary_min": lower, "salary_max": upper, "currency": code, "period": unit}


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _items(value):
    return value if isinstance(value, list) else []


def _description(*parts):
    return "\n\n".join(part for part in parts if part)


def _locations(primary, others):
    return " | ".join(dict.fromkeys(location for value in [primary, *others] if (location := _text(value))))


_EMPLOYMENT_TYPES = {
    "fulltime": "Full-time",
    "full-time": "Full-time",
    "parttime": "Part-time",
    "part-time": "Part-time",
    "casual": "Casual",
    "contract": "Contract",
    "temporary": "Temporary",
    "intern": "Internship",
    "internship": "Internship",
    "freelance": "Freelance",
}


def _employment(value):
    value = _text(value)
    return _EMPLOYMENT_TYPES.get(value.casefold().replace(" ", "-"), value)


def _greenhouse_metadata(row, name):
    for field in _items(row.get("metadata")):
        if _text(_mapping(field).get("name")).casefold() == name:
            return _text(field.get("value"))
    return ""


def _job(*, source, source_id, title, employer, url, source_url, **fields):
    title, employer, url = _text(title), _text(employer), _https_link(url)
    if not title or len(title) > 500 or not employer or len(employer) > 300 or not url:
        raise ValueError("A listing requires a title, employer and valid HTTPS listing URL.")
    return {
        "title": title,
        "employer": employer,
        "url": url,
        "source_url": source_url,
        "source": source,
        "source_id": source_id,
        "verification": "Unverified" if source == "Manual" else "Public ATS",
        "description": "",
        "location": "",
        "arrangement": "Unknown",
        "employment_type": "",
        "seniority": "",
        "industry": "",
        "timezone": "",
        "deadline": None,
        "visa_sponsorship": None,
        "relocation_required": None,
        "eligibility_complete": False,
        "posted_at": None,
        "salary_min": None,
        "salary_max": None,
        "currency": None,
        "period": None,
        **{key: [] for key in _LIST_FIELDS},
        **fields,
    }


def _record_id(value):
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return str(value)
    if isinstance(value, str) and _BOARD_SLUG.fullmatch(value):
        return value
    raise ValueError("A listing is missing a valid source ID.")


def _greenhouse(row, board, base):
    job_id = _record_id(row.get("id"))
    employer = _text(row.get("company_name"))
    location = _text(_mapping(row.get("location")).get("name"))
    return _job(
        source="Greenhouse",
        source_id=job_id,
        title=row.get("title"),
        employer=employer or board,
        url=row.get("absolute_url"),
        source_url=f"{base}/jobs/{job_id}",
        requisition_id=_text(row.get("requisition_id")),
        description=_html_text(row.get("content"), escaped=True),
        location=location,
        arrangement=_ARRANGEMENTS.get(location.casefold(), "Unknown"),
        employment_type=_employment(_greenhouse_metadata(row, "employment type")),
        seniority=_greenhouse_metadata(row, "seniority"),
        posted_at=_timestamp(row.get("first_published")),
        deadline=_timestamp(row.get("application_deadline")),
        evidence={"board": board, "employer_is_board_slug": not employer, "date_field": "first_published"},
    )


def _lever(row, source, board, base):
    job_id = _record_id(row.get("id"))
    categories = _mapping(row.get("categories"))
    salary = _mapping(row.get("salaryRange"))
    arrangement = _text(row.get("workplaceType"))
    sections = [
        (_text(section.get("text")), _html_text(section.get("content")))
        for section in _items(row.get("lists"))
        if isinstance(section, dict)
    ]
    requirements = {
        heading: text
        for heading, text in sections
        if heading.casefold().rstrip(":")
        in {
            "requirements",
            "qualifications",
            "minimum qualifications",
            "required qualifications",
            "required skills",
        }
        and text
    }
    return _job(
        source=source,
        source_id=job_id,
        title=row.get("text"),
        employer=board,
        url=row.get("hostedUrl"),
        source_url=f"{base}/{job_id}",
        description=_description(
            _text(row.get("descriptionPlain")) or _html_text(row.get("description")),
            *(_description(heading, text) for heading, text in sections),
            _text(row.get("additionalPlain")) or _html_text(row.get("additional")),
        ),
        location=_locations(categories.get("location"), _items(categories.get("allLocations"))),
        arrangement=_ARRANGEMENTS.get(arrangement.casefold(), "Unknown"),
        employment_type=_employment(categories.get("commitment")),
        seniority=_text(categories.get("level")),
        posted_at=_milliseconds_timestamp(row.get("createdAt")),
        evidence={
            "board": board,
            "employer_is_board_slug": True,
            "workplace_type": arrangement,
            "date_field": "createdAt",
            "requirement_sections": requirements,
        },
        **_salary(salary.get("min"), salary.get("max"), salary.get("currency"), salary.get("interval")),
    )


def _ashby_salary(row):
    if row.get("shouldDisplayCompensationOnJobPostings") is False:
        return {}
    compensation = _mapping(row.get("compensation"))
    tiers = _items(compensation.get("compensationTiers"))
    if len(tiers) > 1:
        return {}
    components = _items(_mapping(tiers[0]).get("components")) if tiers else []
    components = components or _items(compensation.get("summaryComponents"))
    salaries = [item for item in components if _mapping(item).get("compensationType") == "Salary"]
    if len(salaries) != 1:
        return {}
    salary = salaries[0]
    return _salary(
        salary.get("minValue"),
        salary.get("maxValue"),
        salary.get("currencyCode"),
        salary.get("interval"),
    )


def _ashby(row, board, base):
    link = _https_link(row.get("jobUrl"))
    # Older responses may only identify postings by their listing URL.
    job_id = _record_id(row.get("id") or urlsplit(link).path.rstrip("/").rsplit("/", 1)[-1])
    workplace_type = _text(row.get("workplaceType"))
    return _job(
        source="Ashby",
        source_id=job_id,
        title=row.get("title"),
        employer=board,
        url=link,
        source_url=base,
        description=_text(row.get("descriptionPlain")) or _html_text(row.get("descriptionHtml")),
        location=_locations(
            row.get("location"),
            [_mapping(place).get("location") for place in _items(row.get("secondaryLocations"))],
        ),
        arrangement=_ARRANGEMENTS.get(workplace_type.casefold(), "Unknown"),
        employment_type=_employment(row.get("employmentType")),
        posted_at=_timestamp(row.get("publishedAt")),
        evidence={
            "board": board,
            "employer_is_board_slug": True,
            "workplace_type": workplace_type,
            "date_field": "publishedAt",
        },
        **_ashby_salary(row),
    )


def _checked_rows(value):
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise SourceError("invalid_response", "The board returned an unexpected postings format.")
    if len(value) > _MAX_ROWS:
        raise SourceError("response_limit", f"The board contains more than {_MAX_ROWS:,} listings.")
    return value


def _lever_rows(base, deadline):
    previous_ids = set()
    for offset in range(0, _MAX_ROWS + 1, _PAGE_SIZE):
        # A one-row check distinguishes a board at the cap from a truncated board.
        limit = min(_PAGE_SIZE, _MAX_ROWS - offset + 1)
        query = urlencode({"mode": "json", "skip": offset, "limit": limit})
        page = _checked_rows(_read_json(f"{base}?{query}", deadline))
        if len(page) > limit or (page and offset + len(page) > _MAX_ROWS):
            raise SourceError("response_limit", "The Lever board exceeded the refresh bounds.")
        ids = {_record_id(row.get("id")) for row in page}
        if previous_ids.intersection(ids) or len(ids) != len(page):
            raise SourceError(
                "invalid_response", "Lever returned overlapping pages. Refresh the board again."
            )
        yield from page
        if len(page) < limit:
            return
        previous_ids.update(ids)


def collect(source: str, board: str) -> list[dict]:
    """Retrieve and normalize one configured public board."""
    if source not in SOURCES:
        raise SourceError("validation", "Select a supported public ATS.")
    board = _text(board)
    if not _BOARD_SLUG.fullmatch(board):
        raise SourceError(
            "validation", "Enter a board slug using up to 100 letters, digits, hyphens or underscores."
        )
    deadline = monotonic() + _COLLECTION_SECONDS
    budget = _RUN_BUDGET.get()
    if budget:
        budget.check()
        deadline = min(deadline, budget.deadline)
    try:
        if source == "Greenhouse":
            base = f"https://boards-api.greenhouse.io/v1/boards/{board}"
            payload = _read_json(f"{base}/jobs?content=true", deadline)
            rows = _checked_rows(_mapping(payload).get("jobs"))
            total = _mapping(payload.get("meta")).get("total")
            if type(total) is int and total != len(rows):
                raise SourceError("invalid_response", "Greenhouse returned an incomplete posting list.")
            jobs = [
                _greenhouse(row, board, base) for row in rows if row.get("internal_job_id", True) is not None
            ]
        elif source in _LEVER_HOSTS:
            base = f"https://{_LEVER_HOSTS[source]}/v0/postings/{board}"
            jobs = [_lever(row, source, board, base) for row in _lever_rows(base, deadline)]
        else:
            base = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
            feed = f"{base}?includeCompensation=true"
            payload = _read_json(feed, deadline)
            rows = _checked_rows(_mapping(payload).get("jobs"))
            jobs = [_ashby(row, board, feed) for row in rows if row.get("isListed") is not False]
        if monotonic() >= deadline:
            raise _time_error(deadline)
        if len({job["source_id"] for job in jobs}) != len(jobs):
            raise SourceError("invalid_response", "The board returned duplicate posting identifiers.")
        return jobs
    except SourceError:
        raise
    except (ValueError, TypeError) as error:
        raise SourceError("invalid_response", f"Could not normalize a {source} listing. {error}") from error


def _list_values(value):
    if isinstance(value, str):
        value = value.split("|")
    if not isinstance(value, (list, tuple)) or any(not isinstance(item, str) for item in value):
        raise ValueError("List fields must contain text values separated by vertical bars.")
    return list(dict.fromkeys(_text(item) for item in value if _text(item)))


def _explicit_boolean(value, name, default=None):
    if isinstance(value, bool):
        return value
    if value is None or value == "":
        return default
    if isinstance(value, str) and value.strip().casefold() in {"true", "false"}:
        return value.strip().casefold() == "true"
    raise ValueError(f"Use true or false for {name}.")


def manual_listing(title, employer, url, description="", **fields) -> dict:
    """Validate a local listing reference without contacting its website."""
    unexpected = set(fields) - _MANUAL_OPTIONAL
    if unexpected:
        raise ValueError(f"Unknown listing field: {', '.join(sorted(unexpected))}.")
    link = _https_link(url)
    if not link:
        raise ValueError("Enter a valid HTTPS listing URL.")
    arrangement = _text(fields.get("arrangement")).casefold() or "unknown"
    if arrangement not in _ARRANGEMENTS:
        raise ValueError("Use Remote, Hybrid, Onsite or Unknown for arrangement.")
    date_text = _text(fields.get("posted_at"))
    posted = _timestamp(date_text)
    if date_text and posted is None:
        raise ValueError("Enter posted_at as an ISO date or timestamp.")
    deadline_text = _text(fields.get("deadline"))
    deadline = _timestamp(deadline_text)
    if deadline_text and deadline is None:
        raise ValueError("Enter deadline as an ISO date or timestamp.")
    pay_keys = ("salary_min", "salary_max", "currency", "period")
    pay_values = [fields.get(key) for key in pay_keys]
    salary = _salary(*pay_values)
    if any(value not in (None, "") for value in pay_values) and not salary:
        raise ValueError("Provide a valid salary bound, three-letter currency code and pay period.")
    location = _text(fields.get("location"))
    description = _text(description)
    if len(location) > 2_000 or len(description) > 120_000:
        raise ValueError("Limit location to 2,000 characters and description to 120,000 characters.")
    basis = _text(fields.get("salary_basis")).title()
    relationship = _text(fields.get("pay_relationship")).title()
    if basis not in ("", "Gross", "Net") or relationship not in ("", "Employee", "Contractor"):
        raise ValueError(
            "Use Gross or Net for salary basis and Employee or Contractor for the pay relationship."
        )
    return _job(
        source="Manual",
        source_id=hashlib.sha256(link.encode()).hexdigest(),
        title=title,
        employer=employer,
        url=link,
        source_url=link,
        description=description,
        location=location,
        arrangement=_ARRANGEMENTS[arrangement],
        requisition_id=_text(fields.get("requisition_id")),
        salary_basis=basis,
        pay_relationship=relationship,
        country=_text(fields.get("country")),
        region=_text(fields.get("region")),
        city=_text(fields.get("city")),
        occupation=_text(fields.get("occupation")),
        specialization=_text(fields.get("specialization")),
        employment_type=_employment(fields.get("employment_type")),
        seniority=_text(fields.get("seniority")),
        industry=_text(fields.get("industry")),
        timezone=_text(fields.get("timezone")),
        deadline=deadline,
        visa_sponsorship=_explicit_boolean(fields.get("visa_sponsorship"), "visa_sponsorship"),
        relocation_required=_explicit_boolean(fields.get("relocation_required"), "relocation_required"),
        eligibility_complete=_explicit_boolean(
            fields.get("eligibility_complete"), "eligibility_complete", False
        ),
        posted_at=posted,
        evidence={"user_supplied": True},
        **{key: _list_values(fields.get(key, [])) for key in _LIST_FIELDS},
        **salary,
    )


def import_csv(data: bytes) -> list[dict]:
    """Validate an entire UTF-8 CSV before returning its unverified listings."""
    if len(data) > _MAX_CSV_BYTES:
        raise SourceError("validation", "CSV file exceeds 2 MiB.")
    try:
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
        headers = reader.fieldnames or []
        if not _MANUAL_REQUIRED.issubset(headers) or len(set(headers)) != len(headers):
            raise ValueError("CSV requires unique title, employer and url headers.")
        unknown = set(headers) - _MANUAL_REQUIRED - _MANUAL_OPTIONAL
        if unknown:
            raise ValueError(f"Unknown CSV columns: {', '.join(sorted(unknown))}.")
        jobs = []
        for row in reader:
            if len(jobs) >= _MAX_ROWS:
                raise ValueError(f"CSV exceeds {_MAX_ROWS:,} listings.")
            if None in row or None in row.values():
                raise ValueError(f"CSV line {reader.line_num} has the wrong number of fields.")
            if not any(row.values()):
                continue
            try:
                jobs.append(manual_listing(**row))
            except ValueError as error:
                raise ValueError(f"CSV line {reader.line_num}. {error}") from error
        return jobs
    except UnicodeError as error:
        raise SourceError("validation", "Save the CSV using UTF-8 encoding.") from error
    except (csv.Error, ValueError) as error:
        raise SourceError("validation", str(error)) from error
