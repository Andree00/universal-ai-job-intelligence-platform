import json
from urllib.parse import urljoin

import pytest

from jobintel.saved_pages import merge_saved_listings, parse_saved_page


@pytest.mark.parametrize(
    ("source", "origin", "path", "alternative"),
    [
        (
            "LinkedIn Jobs",
            "https://id.linkedin.com/jobs/search",
            "/jobs/view/data-analyst-at-example-4167321189",
            "https://www.linkedin.com/jobs/view/4167321189/",
        ),
        (
            "Jobstreet",
            "https://id.jobstreet.com/id/jobs",
            "/id/job/84562001",
            "https://id.jobstreet.com/job/84562001",
        ),
        (
            "Glints",
            "https://glints.com/id",
            "/id/opportunities/jobs/analyst/a20c5dcb-d3e7-4754-a2e9-d3f442df23c2",
            "https://glints.com/id/en/opportunities/jobs/analyst/a20c5dcb-d3e7-4754-a2e9-d3f442df23c2",
        ),
        (
            "Kalibrr",
            "https://www.kalibrr.id/home/all-jobs",
            "/id-ID/c/example/jobs/264815/analyst",
            "https://www.kalibrr.com/c/example/jobs/264815/analyst",
        ),
    ],
)
def test_search_page_links_and_duplicate_locales(source, origin, path, alternative):
    html = f"""
    <!-- saved from url=(0060){origin} -->
    <a href="{path}?tracking=abc#detail" aria-label="Analyst"></a>
    <a href="{alternative}">Duplicate</a><a href="{origin}">More jobs</a>
    <template><a href="https://id.jobstreet.com/job/999">Private template</a></template>
    <a href="https://id.jobstreet.com.evil.example/job/98765">Unrelated</a>"""
    [row] = parse_saved_page(html.encode())
    assert row == {
        "source": source,
        "title": "Analyst",
        "page_status": "Saved page",
        "url": urljoin(origin, path),
    }


def test_detail_canonical_and_multiple_structured_blocks():
    origin = "https://id.jobstreet.com/job/1234"
    records = [
        {"title": "Analyst", "url": origin, "hiringOrganization": {"name": "Employer"}},
        {"title": "Analyst", "mainEntityOfPage": {"@id": origin}, "description": "<p>Research</p>"},
    ]
    html = (
        "<!-- saved from url=(0029)https://id.jobstreet.com/jobs -->"
        f'<link rel="canonical" href="{origin}"><h1>Analyst</h1>'
    )
    for record in records:
        html += f'<script type="application/ld+json">{json.dumps(record | {"@type": "JobPosting"})}</script>'
    [row] = parse_saved_page(html.encode())
    assert (row["employer"], row["description"], row["verification"]) == (
        "Employer",
        "Research",
        "Saved JobPosting",
    )
    assert row["source_url"] == origin


def test_only_one_unidentified_posting_can_inherit_detail_url():
    html = (
        b'<script type="application/ld+json">{"@type":"JobPosting","title":"Analyst","@id":"#job"}</script>'
    )
    detail = "https://www.linkedin.com/jobs/view/12345/"
    search = "https://www.linkedin.com/jobs/search/"
    assert parse_saved_page(html, detail)[0]["source_url"] == detail
    assert parse_saved_page(html, search) == []
    assert parse_saved_page(html + html, detail) == []


def test_merge_preserves_evidence_and_order_across_reimport():
    url = "https://id.jobstreet.com/id/job/44"
    saved = {
        "url": url,
        "title": "Analyst",
        "description": "Research",
        "verification": "Saved JobPosting",
        "page_status": "Saved JobPosting",
        "location": "",
    }
    search = {
        "url": "https://example.org/result/11",
        "source_url": url,
        "location": "Jakarta",
        "title": "Index title",
    }
    anchor = {
        "url": "https://id.jobstreet.com/job/44?ref=search",
        "title": "Link",
        "page_status": "Saved page",
    }
    second = {"url": "https://www.linkedin.com/jobs/view/44", "title": "Other job"}
    for existing, imported in [([search, second], [saved, anchor]), ([saved, second], [search, anchor])]:
        rows = merge_saved_listings(existing, imported)
        assert rows == [saved | {"source_url": url, "location": "Jakarta"}, second]
        assert merge_saved_listings(rows, imported) == rows
