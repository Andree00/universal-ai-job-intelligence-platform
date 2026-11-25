from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

from jobintel import getonboard, himalayas, sources
from jobintel.store import Store, now


def test_himalayas_revalidates_only_public_terms_and_skips_expired(tmp_path, monkeypatch):
    store = Store(tmp_path / "test.sqlite3")
    queries = ["Private Contact", "person@example.org", "Financial Accountant"]
    calls = []
    url = "https://himalayas.app/companies/example/jobs/financial-accountant"

    def request(address, deadline, *, validators):
        calls.append(parse_qs(urlsplit(address).query))
        if validators.get("etag"):
            return None
        validators["etag"] = '"fixture"'
        return {
            "jobs": [
                {
                    "title": "Financial Accountant",
                    "companyName": "Example",
                    "guid": url,
                    "locationRestrictions": ["Germany"],
                    "expiryDate": 2200000000,
                },
                {"title": "Expired", "companyName": "Example", "guid": url + "-old", "expiryDate": 1},
            ]
        }

    monkeypatch.setattr(sources, "_read_json", request)
    first = himalayas.collect(store, queries)
    assert len(first) == 1 and first[0]["eligible_countries"] == ["Germany"]
    assert himalayas.collect(store, queries) == first and calls[0] == calls[1]
    assert calls[0]["q"][0].casefold() in {"financial accountant", "accountant"}


def test_getonboard_source_identity_and_expired_display(tmp_path, monkeypatch):
    store = Store(tmp_path / "test.sqlite3")
    link = "https://www.getonbrd.com/jobs/finance/example"

    def request(address, deadline, *, validators):
        assert "private" not in address and "example.org" not in address
        return {
            "data": [
                {
                    "links": {"public_url": link},
                    "attributes": {
                        "title": "Accountant",
                        "company": {"data": {"attributes": {"name": "Example"}}},
                        "remote_modality": "hybrid",
                        "description": "Monthly closing.",
                    },
                }
            ]
        }

    monkeypatch.setattr(sources, "_read_json", request)
    job = getonboard.collect(store, ["Accountant", "private@example.org"])[0]
    assert job["arrangement"] == "Hybrid" and job["employer"] == "Example" and job["source_url"] == link
    with store.connection(True) as db:
        key, _ = store.upsert(db, job, "", now())
    store.save_application(key, {"status": "Applied", "notes": "Follow up"})
    assert store.jobs()[0]["title"] == "Accountant"
    with store.connection(True) as db:
        old = (datetime.now(UTC) - timedelta(hours=25)).isoformat()
        db.execute("UPDATE refs SET last_seen=?", (old,))
    assert store.jobs() == []
    record = store.jobs(include_expired=True)[0]
    assert record["title"] == "Listing awaiting refresh" and record["description"] == ""
    assert record["status"] == "Applied" and record["notes"] == "Follow up"
