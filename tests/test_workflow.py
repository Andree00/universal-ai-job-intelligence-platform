import csv
import io
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
from openpyxl import load_workbook

from jobintel import service, sources
from jobintel.benchmarks import validate_reference
from jobintel.cli import tick
from jobintel.fx import parse_rates
from jobintel.reports import csv_bytes, csv_zip, report_groups, xlsx_bytes
from jobintel.store import Store

BOARD = {"source": "Greenhouse", "board": "example"}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(service.public_feeds, "collect_public", lambda *_: [])
    monkeypatch.setattr(service.himalayas, "collect", lambda *_: [])
    monkeypatch.setattr(service.getonboard, "collect", lambda *_: [])
    workspace = Store(tmp_path / "test.sqlite3")
    workspace.save_preferences({"boards": [BOARD], "keywords": ["teacher"], "expand_queries": False})
    return workspace


def vacancy(external="abc", title="Teacher", url=None):
    return {
        "source": "Greenhouse",
        "source_id": external,
        "title": title,
        "employer": "Test school",
        "url": url or f"https://example.org/jobs/{external}",
        "source_url": "https://example.org/feed",
        "description": "An education vacancy.",
        "verification": "Public ATS",
        "location": "Singapore",
        "arrangement": "Onsite",
        "salary_min": 5000,
        "salary_max": 6000,
        "currency": "SGD",
        "period": "monthly",
    }


def test_persistent_research_profile_and_applications(store, monkeypatch):
    profile_id = store.save_profile("Educator", {"titles": ["Teacher"], "skills": ["Teaching"]})
    earlier = store.save_profile("Other", {"titles": ["Other"]})
    store.activate_profile(profile_id)
    assert store.active_profile()["id"] == profile_id
    store.delete_profile(earlier)
    payload = [vacancy(), vacancy("2", "Bookkeeper")]
    monkeypatch.setattr(sources, "collect", lambda *args: payload)
    first = service.discover(store)
    assert (first["status"], first["seen"], first["matched"], first["new"]) == ("Completed", 2, 1, 1)
    assert first["queries"] == ["teacher"]
    job = store.jobs()[0]
    store.save_application(job["id"], {"status": "Applied", "notes": "Call Friday", "profile_id": profile_id})
    assert service.discover(store)["new"] == 0
    payload[0]["description"] += " Updated."
    assert service.discover(store)["updated"] == 1
    assert Store(store.path).jobs()[0]["notes"] == "Call Friday"
    assert [h["event"] for h in store.history(job["id"])] == ["updated", "new"]
    payload.clear()
    assert service.discover(store)["seen"] == 0
    assert store.jobs()[0]["lifecycle"] == "Updated"
    recovered = Store(store.backup())
    assert recovered.jobs() == store.jobs()
    assert recovered.active_profile() == store.active_profile()


def test_dedup_multiple_refs_and_review_staleness(store, monkeypatch):
    feed = [vacancy(), vacancy("xyz", url="https://example.org/jobs/abc")]
    monkeypatch.setattr(sources, "collect", lambda *_: feed)
    service.discover(store)
    assert len(store.jobs()) == 2  # Two explicit requisitions, same public link.
    extra = b"title,employer,url\nTeacher,Test school,https://example.org/unique\n"
    result = service.import_jobs(store, extra)
    job_id = result["job_ids"][0]
    feed.append(vacancy("unique", url="https://example.org/unique?utm_medium=post"))
    assert service.discover(store)["new"] == 0
    job = next(j for j in store.jobs() if j["id"] == job_id)
    assert len(job["sources"]) == 2
    assert job["salary_source"] == "Employer-advertised"
    store.review_requirements(
        job_id, {"mandatory_credentials": ["License A"]}, "Employer record", job["source_fingerprint"]
    )
    assert next(j for j in store.jobs() if j["id"] == job_id)["review_current"]
    feed[-1]["description"] = "Revised requirements"
    store.set_lifecycle(job_id, "Confirmed Closed", "Employer confirmed closure")
    service.discover(store)
    changed = next(j for j in store.jobs() if j["id"] == job_id)
    assert not changed["review_current"]
    assert changed["lifecycle"] == "Confirmed Closed"
    assert not changed.get("mandatory_credentials")
    with pytest.raises(ValueError, match="changed"):
        store.review_requirements(job_id, {}, "Outdated", job["source_fingerprint"])


def test_source_failure_isolation_interruption_and_concurrency(store, monkeypatch):
    store.save_preferences({"boards": [{"source": "Lever", "board": "bad"}, BOARD]})

    def collect(source, _):
        if source == "Lever":
            raise sources.SourceError("unavailable", "Simulated outage")
        return [vacancy()]

    monkeypatch.setattr(sources, "collect", collect)
    with store.run_lease(), pytest.raises(ValueError, match="already active"):
        service.discover(store)
    result = service.discover(store)
    assert result["status"] == "Partial" and result["new"] == 1
    assert result["sources"][0]["error"] and len(result["errors"]) == 1
    with store.connection(True) as db:
        db.execute("INSERT INTO runs(started_at,status,data) VALUES('2026-01-01','Running','{}')")
    service.discover(store)
    assert "Interrupted" in [r["status"] for r in store.runs()]


def test_cross_board_requisition_needs_corroborating_evidence(store, monkeypatch):
    text = "Teach and mentor students through weekly lessons assessing their understanding in a classroom"
    item = {**vacancy(), "requisition_id": "T-42", "description": text}
    store.save_preferences({"boards": [BOARD, {"source": "Lever", "board": "example"}]})

    def collect(source, _):
        if source == "Greenhouse":
            return [item]
        return [
            {**item, "source": "Lever", "source_id": "l1", "url": "https://example.org/elsewhere"},
            {
                **item,
                "source": "Lever",
                "source_id": "l2",
                "url": "https://example.org/other",
                "location": "Paris",
            },
        ]

    monkeypatch.setattr(sources, "collect", collect)
    assert service.discover(store)["new"] == 2
    primary = next(job for job in store.jobs() if job["location"] == "Singapore")
    assert primary["source"] == "Greenhouse" and len(primary["sources"]) == 2
    assert service.discover(store)["new"] == 0
    assert not store.jobs()[0].get("review_current")


def test_schedule_timing_alerts_and_automatic_export(store, monkeypatch):
    monkeypatch.setattr(sources, "collect", lambda *_: [vacancy()])
    assert tick(store)["status"] == "Skipped"
    store.save_preferences({**store.preferences(), "interval_hours": 24, "auto_export": True})
    assert tick(store)["new"] == 1
    assert tick(store)["status"] == "Skipped"
    assert len(list((store.path.parent / "exports").glob("*"))) == 2
    store.save_application(store.jobs()[0]["id"], {"status": "Interview", "follow_up": "2020-01-01"})
    tick(store)
    tick(store)
    assert len([a for a in store.alerts() if a["kind"] == "Follow-up"]) == 1
    tomorrow = datetime.now(UTC) + timedelta(hours=25)
    assert service.scheduled_due(store, instant=tomorrow)


def test_preferences_reject_invalid_and_erase_private(store):
    for vals in (
        {"min_salary": float("inf")},
        {"boards": [{"source": "Lever", "board": "a/b"}]},
        {"period": "guess"},
        {"currency": "dollars"},
        {"timezone": "Not/AZone"},
        {"max_requests": -3},
        {"arrangements": ["Other"]},
    ):
        with pytest.raises(ValueError):
            store.save_preferences(vals)
    store.save_profile("Career CV", {"titles": ["Teacher"]})
    data = b"title,employer,url\nTeacher,School,https://example.com/a\n"
    service.import_jobs(store, data)
    store.save_application(store.jobs()[0]["id"], {"status": "Saved", "notes": "personal note"})
    assert store.export_private()["jobs"][0]["notes"] == "personal note"
    store.erase_private()
    assert not any((store.jobs(), store.profiles(), store.runs(), store.alerts(), store._all_changes()))


def test_exports_keep_links_and_neutralize_formulas(store):
    rows = [{"title": "=SUM(1,2)", "employer": "École", "salary_min": -2, "url": "https://example.org"}]
    data = csv_bytes(rows)
    assert data.startswith(b"\xef\xbb\xbf")
    row = next(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    assert row["title"].startswith("'=") and row["employer"] == "École" and row["salary_min"] == "-2"
    sheets = {"All Jobs": rows, "Remote Jobs": []}
    with zipfile.ZipFile(io.BytesIO(csv_zip(sheets))) as z:
        assert set(z.namelist()) == {"All_Jobs.csv", "Remote_Jobs.csv"}
    wb = load_workbook(io.BytesIO(xlsx_bytes(sheets)))
    assert wb.sheetnames == list(sheets)
    assert wb.active["A2"].data_type == "s"
    assert wb.active.freeze_panes == "A2"
    service.import_jobs(store, b"title,employer,url\nEducator,School,https://example.org/teacher\n")
    actual = report_groups(store)
    assert actual["All Jobs"][0]["source_url"] == "https://example.org/teacher"
    assert actual["Salary Unknown"][0]["title"] == "Educator"
    assert not actual["Best Matches"]


def test_retired_cv_id_is_never_assigned_to_another_version(store):
    old = store.save_profile("Earlier", {"titles": ["Tutor"]})
    store.delete_profile(old)
    new = store.save_profile("Later", {"titles": ["Archivist"]})
    assert new > old


def test_preferred_band_validation_preserves_unspecified_bounds(store):
    with pytest.raises(ValueError, match="upper"):
        store.save_preferences({"preferred_salary_min": 20, "preferred_salary_max": 10})
    store.save_preferences({"preferred_salary_min": 10})
    assert store.preferences()["preferred_salary_max"] is None


def test_salary_references_and_fx():
    body = b'<root><day time="2026-01-10"><x currency="USD" rate="1.2"/><x currency="GBP" rate="0.8"/></day></root>'
    rates = parse_rates(body)
    assert rates["_fx_rates"]["GBP:USD"] == pytest.approx(1.5)
    assert rates["_fx_as_of"] == "2026-01-10"
    with pytest.raises(ValueError):
        parse_rates(b"<!DOCTYPE sample>")
    ref = {
        "location": "Ireland",
        "occupation": "Teacher",
        "currency": "EUR",
        "period": "annual",
        "salary_min": 10,
        "salary_max": 20,
        "observed_on": "2024-01-10",
        "source_url": "https://example.org/report",
    }
    assert validate_reference(ref)["salary_source"] == "User-entered external benchmark"
    with pytest.raises(ValueError):
        validate_reference({**ref, "salary_max": 8})
