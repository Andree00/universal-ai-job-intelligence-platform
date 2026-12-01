"""Read vacancy links and JobPosting metadata from user-saved HTML on this computer."""

import re
from urllib.parse import urljoin, urlsplit

from . import listing_pages, sources

MAX_PAGE_BYTES = 20 * 1024 * 1024
_SITES = (
    (
        "LinkedIn Jobs",
        {"linkedin.com", "www.linkedin.com", "id.linkedin.com"},
        r"/jobs/view/(?:[^/]+-)?(?P<id>\d+)",
    ),
    (
        "Jobstreet",
        {"id.jobstreet.com", "jobstreet.co.id", "www.jobstreet.co.id"},
        r"/(?:id/|en/)?job/(?P<id>\d+)",
    ),
    (
        "Glints",
        {"glints.com", "www.glints.com"},
        r"/(?:[a-z]{2}/){0,2}opportunities/jobs/[^/]+/(?P<id>[\da-zA-Z-]+)",
    ),
    (
        "Kalibrr",
        {"kalibrr.id", "www.kalibrr.id", "kalibrr.com", "www.kalibrr.com"},
        r"/(?:[a-z]{2}(?:-[A-Z]{2})?/)?c/[^/]+/jobs/(?P<id>\d+)(?:/[^/]+)?",
    ),
)
_VOID = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}


def _site_url(base, href):
    try:
        link = sources._https_link(urljoin(base, href))
    except ValueError:
        return None
    if link:
        parts = urlsplit(link)
        for name, hosts, pattern in _SITES:
            if parts.hostname in hosts:
                return name, pattern, parts
    return None


def _listing(base, href):
    site = _site_url(base, href)
    if site:
        source, pattern, parts = site
        if match := re.fullmatch(pattern, parts.path.rstrip("/")):
            return source, match["id"].lower(), parts._replace(query="", fragment="").geturl()
    return None


class _SavedPage(listing_pages._StructuredData):
    def __init__(self):
        super().__init__()
        self.bases = []
        self.page_urls = []
        self.anchors = []
        self.anchor = None
        self.heading = []
        self.in_heading = False
        self.hidden_tags = []

    def handle_comment(self, data):
        if saved := re.fullmatch(r"\s*saved from url=\(\d+\)(https://\S+)\s*", data, re.IGNORECASE):
            self.page_urls.append(saved[1])

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self.hidden_tags:
            if tag not in _VOID:
                self.hidden_tags.append(tag)
            return
        if (
            tag in {"form", "template", "noscript", "style"}
            or "hidden" in attrs
            or attrs.get("aria-hidden") == "true"
        ):
            if tag not in _VOID:
                self.hidden_tags.append(tag)
            return
        super().handle_starttag(tag, attrs.items())
        href = attrs.get("href") or ""
        if tag == "base":
            self.bases.append(href)
        elif tag == "link" and "canonical" in (attrs.get("rel") or "").lower().split():
            self.page_urls.append(href)
        elif tag == "meta" and attrs.get("property") == "og:url":
            self.page_urls.append(attrs.get("content") or "")
        elif tag == "a":
            self.anchor = (href, [], attrs.get("aria-label") or attrs.get("title") or "")
        elif tag == "h1":
            self.in_heading = True

    def handle_data(self, text):
        if self.hidden_tags:
            return
        if self.buffer is not None:
            super().handle_data(text)
        elif self.cdata_elem != "script":
            if self.anchor:
                self.anchor[1].append(text)
            if self.in_heading:
                self.heading.append(text)

    def handle_endtag(self, tag):
        if self.hidden_tags:
            if tag in self.hidden_tags:
                while self.hidden_tags.pop() != tag:
                    pass
            return
        super().handle_endtag(tag)
        if tag == "a" and self.anchor:
            href, parts, fallback = self.anchor
            if not href.startswith(("#", "?")):
                self.anchors.append((href, parts if _label(parts) else [fallback]))
            self.anchor = None
        elif tag == "h1":
            self.in_heading = False


def _label(parts):
    return " ".join(" ".join(parts).split())[:500]


def parse_saved_page(content, original_url=""):
    """Return preview rows from one saved HTML file without retrieving any URLs."""
    if len(content) > MAX_PAGE_BYTES:
        raise ValueError("Each saved HTML page must be 20 MB or smaller.")
    page = _SavedPage()
    try:
        page.feed(content.decode("utf-8-sig", errors="replace"))
        page.close()
    except (ValueError, AssertionError) as exc:
        raise ValueError("This file could not be read as HTML.") from exc
    origins = [url for url in [*page.page_urls, original_url, *page.bases] if _site_url("", url)]
    origin = next((url for url in origins if _listing("", url)), next(iter(origins), ""))
    base = next((url for url in page.bases if _site_url("", url)), origin)
    rows = {}
    for href, parts in [(origin, page.heading), *page.anchors]:
        listing = _listing(base, href) if href else None
        title = _label(parts)
        if listing and title:
            source, job_id, url = listing
            rows.setdefault(
                (source, job_id), {"title": title, "url": url, "source": source, "page_status": "Saved page"}
            )
    candidates = list(listing_pages._posting_candidates(page.blocks))
    for job in candidates:
        href = job.get("url") or job.get("mainEntityOfPage") or job.get("@id")
        if isinstance(href, dict):
            href = href.get("@id")
        if not isinstance(href, str) or href.startswith("#"):
            href = origin if len(candidates) == 1 else ""
        listing = _listing(base, href) if href else None
        if listing:
            source, job_id, url = listing
            details = listing_pages._details(job, url)
            if details.get("page_status") != "Expired":
                details["page_status"] = "Saved JobPosting"
            details["verification"] = "Saved JobPosting"
            previous = rows.get((source, job_id), {})
            rows[source, job_id] = previous | dict(url=url, source=source, **details)
    return list(rows.values())


def merge_saved_listings(existing, imported):
    """Merge data across pages and search results, preserving the original order."""
    rows = {}
    for row in [*existing, *imported]:
        listing = _listing("", row["url"]) or _listing("", row.get("source_url") or "")
        key = listing[:2] if listing else row["url"]
        if key not in rows:
            rows[key] = dict(row)
            continue
        previous = rows[key]
        preferred, other = row, previous
        if row.get("page_status") == "Saved page" or (
            previous.get("verification") and not row.get("verification")
        ):
            preferred, other = previous, row
        rows[key] = other | {
            key: value for key, value in preferred.items() if value is not None and value != ""
        }
    return list(rows.values())
