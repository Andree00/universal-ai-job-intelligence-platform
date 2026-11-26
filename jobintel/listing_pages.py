"""Retrieve structured fields from public job listing pages."""

import ipaddress
import json
import re
import socket
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from functools import cache
from html.parser import HTMLParser
from threading import Lock
from time import monotonic
from urllib.parse import quote, urljoin

import httpx
import pycountry

from . import sources
from .store import canonical_url

_CRAWLER = "JobIntel"
_HEADERS = {"User-Agent": f"{_CRAWLER}/1.0 (public job listings)", "Accept-Encoding": "identity"}
_WORKERS = 5
_TIMEOUT = 8
_MAX_REDIRECTS = 5
_HTML_LIMIT = 2 * 1024 * 1024
_ROBOTS_LIMIT = 512 * 1024
_BROWSER_ONLY = re.compile(
    r"(?:^|\.)(?:linkedin\.com|(?:indeed|jobstreet|jobsdb|seek)\.(?:com|net|[a-z]{2})(?:\.[a-z]{2})?)$"
)
_HOSTNAME = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}")
_ESCAPE = re.compile(r"%([0-9a-fA-F]{2})")
_UNRESERVED = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
_REDIRECT = {301, 302, 303, 307, 308}
_NAT64_RANGES = tuple(map(ipaddress.ip_network, ("64:ff9b::/96", "64:ff9b:1::/48")))


class _PageError(Exception):
    """The page could not be inspected."""


def _public_url(link):
    link = sources._https_link(link)
    if not link:
        raise _PageError("Unsafe listing address")
    url = httpx.URL(link).copy_with(fragment=None)
    host = url.raw_host.decode("ascii")
    if not _HOSTNAME.fullmatch(host) or host.endswith((".local", ".localhost", ".internal", ".home.arpa")):
        raise _PageError("Unsafe listing address")
    if _BROWSER_ONLY.search(host):
        raise _PageError("Open on source site")
    return url


def _public_address(host):
    records = socket.getaddrinfo(f"{host}.", 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    addresses = [ipaddress.ip_address(record[4][0]) for record in records]
    if not addresses or any(
        not ip.is_global
        or ip.is_multicast
        or (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip.is_site_local))
        or any(ip in network for network in _NAT64_RANGES)
        for ip in addresses
    ):
        raise _PageError("Unsafe listing address")
    return min(addresses, key=lambda ip: ip.version).compressed


@cache
def _tls_context():
    return httpx.create_ssl_context(trust_env=False)


def _request_page(url, deadline, *, robots=False):
    host = url.raw_host.decode("ascii")
    address = _public_address(host)
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise _PageError("Source timed out")
    # Dial the validated address directly while preserving TLS verification and the HTTP host.
    # An independent connection for each request prevents reuse across sites sharing an address.
    limit = _ROBOTS_LIMIT if robots else _HTML_LIMIT
    types = {"text/plain"} if robots else {"text/html", "application/xhtml+xml"}
    with (
        httpx.Client(trust_env=False, verify=_tls_context()) as client,
        client.stream(
            "GET",
            url.copy_with(host=address),
            headers=_HEADERS | {"Host": host, "Accept": ", ".join(sorted(types))},
            extensions={"sni_hostname": host},
            timeout=httpx.Timeout(min(3, remaining)),
        ) as response,
    ):
        if monotonic() >= deadline:
            raise _PageError("Source timed out")
        status = response.status_code
        if status != 200:
            return status, response.headers.get("location", ""), ""
        mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        if mime not in types or response.headers.get("content-encoding", "identity").lower() != "identity":
            raise _PageError("Unsupported page format")
        content = bytearray()
        for chunk in response.iter_raw():
            if monotonic() >= deadline:
                raise _PageError("Source timed out")
            if len(content) + len(chunk) > limit:
                raise _PageError("Source response too large")
            content.extend(chunk)
        encoding = "utf-8-sig" if robots else response.encoding or "utf-8"
        return status, "", content.decode(encoding, errors="replace")


def _robots_rules(text):
    groups = []
    agents, rules = set(), []
    for line in text.splitlines():
        key, _, value = line.partition("#")[0].partition(":")
        key, value = key.strip().casefold(), value.strip()
        if key == "user-agent" and value:
            if rules:
                groups.append((agents, rules))
                agents, rules = set(), []
            agents.add(value.casefold())
        elif key in {"allow", "disallow"} and agents:
            rules.append((value, key == "allow"))
    groups.append((agents, rules))
    agent = _CRAWLER.casefold()
    if not any(agent in names for names, _ in groups):
        agent = "*"
    return [rule for names, group in groups if agent in names for rule in group if rule[0]]


def _robots_path(path, *, pattern=False):
    def normalize(match):
        char = chr(int(match[1], 16))
        return char if char in _UNRESERVED else match[0].upper()

    end = "$" if pattern and path.endswith("$") else ""
    safe = _UNRESERVED + "!&'()+,/:;=?@[]%" + ("*" if pattern else "")
    return _ESCAPE.sub(normalize, quote(path.removesuffix(end), safe=safe)) + end


def _matches_rule(path, pattern):
    anchored = pattern.endswith("$")
    pieces = (pattern[:-1] if anchored else pattern).split("*")
    if len(pieces) == 1:
        return path == pieces[0] if anchored else path.startswith(pieces[0])
    if not path.startswith(pieces[0]):
        return False
    path = path[len(pieces[0]) :]
    if anchored and pieces[-1]:
        if not path.endswith(pieces[-1]):
            return False
        path = path[: -len(pieces.pop())]
    for part in pieces[1:]:
        _, match, path = path.partition(part) if part else ("", "", path)
        if part and not match:
            return False
    return True


def _robots_allows(url, rules):
    path = _robots_path(url.raw_path.decode("ascii"))
    matches = ((len(pattern), allow) for pattern, allow in rules if _matches_rule(path, pattern))
    return max(matches, default=(0, True))[1]


def _read_robots(url, deadline):
    target = url.copy_with(path="/robots.txt", query=None)
    for _ in range(_MAX_REDIRECTS + 1):
        status, redirect, text = _request_page(target, deadline, robots=True)
        if status in _REDIRECT and redirect:
            target = _public_url(urljoin(str(target), redirect))
        elif status == 200:
            return [(_robots_path(pattern, pattern=True), allow) for pattern, allow in _robots_rules(text)]
        elif status in {404, 410}:
            return []
        else:
            break
    raise _PageError("Robots policy unavailable")


class _Robots:
    def __init__(self):
        self.policies = {}
        self.lock = Lock()

    def check(self, url, deadline):
        # One request per host for each search, even when several leads share a host.
        with self.lock:
            future = self.policies.get(url.host)
            first_request = future is None
            if first_request:
                self.policies[url.host] = future = Future()
        if first_request:
            try:
                future.set_result(_read_robots(url, deadline))
            except (_PageError, OSError, ValueError, httpx.HTTPError, httpx.InvalidURL):
                future.set_result(None)
        try:
            rules = future.result(timeout=max(0, deadline - monotonic()))
        except TimeoutError as error:
            raise _PageError("Source timed out") from error
        if rules is None:
            raise _PageError("Robots policy unavailable")
        if not _robots_allows(url, rules):
            raise _PageError("Source restricts automated access")


def _read_listing(link, robots):
    deadline = monotonic() + _TIMEOUT
    url = _public_url(link)
    for _ in range(_MAX_REDIRECTS + 1):
        robots.check(url, deadline)
        status, redirect, text = _request_page(url, deadline)
        if status in _REDIRECT and redirect:
            url = _public_url(urljoin(str(url), redirect))
        elif status == 200:
            return str(url), text
        elif status in {404, 410}:
            raise _PageError("Listing unavailable")
        elif status in {401, 403, 429}:
            raise _PageError("Source restricts automated access")
        else:
            raise _PageError("Source unavailable")
    raise _PageError("Too many redirects")


class _StructuredData(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.buffer = None

    def handle_starttag(self, tag, attrs):
        if tag == "script" and (dict(attrs).get("type") or "").strip().casefold() == "application/ld+json":
            self.buffer = []

    def handle_data(self, text):
        if self.buffer is not None:
            self.buffer.append(text)

    def handle_endtag(self, tag):
        if tag == "script" and self.buffer is not None:
            self.blocks.append("".join(self.buffer))
            self.buffer = None


def _list(value):
    return value if isinstance(value, list) else [value]


def _posting_candidates(blocks):
    for block in blocks:
        try:
            values = [json.loads(block)]
        except (ValueError, RecursionError):
            continue
        while values:
            item = values.pop()
            if isinstance(item, list):
                values.extend(item)
            elif isinstance(item, dict):
                types = _list(item.get("@type"))
                if any(
                    kind in ("JobPosting", "http://schema.org/JobPosting", "https://schema.org/JobPosting")
                    for kind in types
                ) and sources._text(item.get("title")):
                    yield item
                values.extend(item[key] for key in ("@graph", "mainEntity", "itemListElement", "item") if key in item)


def _job_posting(html, source_url):
    parser = _StructuredData()
    parser.feed(html)
    parser.close()
    candidates = list(_posting_candidates(parser.blocks))
    matching, unidentified = [], []
    for item in candidates:
        reference = sources._text(item.get("url") or item.get("mainEntityOfPage") or item.get("@id"))
        if not reference or reference.startswith("#"):
            unidentified.append(item)
        else:
            try:
                if canonical_url(urljoin(source_url, reference)) == canonical_url(source_url):
                    matching.append(item)
            except ValueError:
                pass
    if len(matching) == 1:
        return matching[0]
    if len(candidates) == len(unidentified) == 1:
        return unidentified[0]
    return {}


def _name(value):
    return sources._text(value.get("name") if isinstance(value, dict) else value)


def _country(value):
    name = _name(value)
    code = name.upper()
    field = {2: "alpha_2", 3: "alpha_3"}.get(len(code))
    country = pycountry.countries.get(**{field: code}) if field else None
    return getattr(country, "common_name", country.name) if country else name


def _location(job):
    places = []
    for location in _list(job.get("jobLocation")):
        address = sources._mapping(location).get("address")
        if isinstance(address, dict):
            parts = [
                _name(address.get("addressLocality")),
                _name(address.get("addressRegion")),
                _country(address.get("addressCountry")),
            ]
            name = ", ".join(dict.fromkeys(filter(None, parts)))
        else:
            name = _name(address)
        if name:
            places.append(name)
    return " | ".join(dict.fromkeys(places))[:500]


def _expired(value):
    if not value:
        return False
    now = datetime.now(UTC)
    latest_local_time = (now - timedelta(hours=12)).replace(tzinfo=None)
    if len(value) == 10:
        return date.fromisoformat(value) < latest_local_time.date()
    expires = datetime.fromisoformat(value)
    # Without a time zone, wait until the stated deadline has passed in every time zone.
    return expires < (now if expires.tzinfo else latest_local_time)


def _salary(job):
    salary = sources._mapping(job.get("baseSalary"))
    value = sources._mapping(salary.get("value"))
    amount = value.get("value")
    period = {"hour": "hourly", "month": "monthly", "year": "annual"}.get(
        sources._text(value.get("unitText")).casefold()
    )
    normalized = sources._salary(
        value.get("minValue", amount), value.get("maxValue", amount), salary.get("currency"), period
    )
    return {key: str(item) for key, item in normalized.items() if item is not None}


def _details(job, source_url):
    description = sources._html_text(job.get("description"))[:32_000]
    valid_through = sources._timestamp(job.get("validThrough"))
    types = (
        sources._employment(sources._text(value).casefold().replace("_", "-"))
        for value in _list(job.get("employmentType"))
    )
    fields = {
        "title": sources._text(job["title"])[:500],
        "employer": _name(job.get("hiringOrganization"))[:300],
        "description": description,
        "snippet": " ".join(description.split())[:500],
        "location": _location(job),
        "arrangement": "Remote" if "TELECOMMUTE" in _list(job.get("jobLocationType")) else "",
        "applicant_locations": " | ".join(
            dict.fromkeys(filter(None, map(_country, _list(job.get("applicantLocationRequirements")))))
        )[:500],
        "employment_type": " | ".join(dict.fromkeys(filter(None, types)))[:150],
        "posted_at": sources._timestamp(job.get("datePosted")),
        "valid_through": valid_through,
        "source_url": source_url,
        "verification": "Public JobPosting",
        "page_status": "Expired" if _expired(valid_through) else "Listing data retrieved",
    }
    return {key: value for key, value in fields.items() if value} | _salary(job)


def _enrich(lead, robots):
    try:
        source_url, html = _read_listing(lead["url"], robots)
        job = _job_posting(html, source_url)
        if job:
            return lead | _details(job, source_url)
        return lead | {"source_url": source_url, "page_status": "No structured listing data"}
    except _PageError as error:
        return lead | {"page_status": str(error)}
    except httpx.TimeoutException:
        return lead | {"page_status": "Source timed out"}
    except (OSError, ValueError, httpx.HTTPError, httpx.InvalidURL):
        return lead | {"page_status": "Source unavailable"}


def enrich_listings(leads: Iterable[dict[str, str]]) -> list[dict[str, str]]:
    """Attach evidence-backed listing fields and keep each lead in search order."""
    robots = _Robots()
    with ThreadPoolExecutor(max_workers=_WORKERS) as workers:
        # Start verification as index pages arrive. map returns results in index order.
        return list(workers.map(lambda lead: _enrich(lead, robots), leads))
