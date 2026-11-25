"""One discovery workflow for the UI, CLI and scheduler."""

import os
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import getonboard, himalayas, public_feeds, sources
from .intelligence import assess, generate_queries, matches_search
from .notifications import KINDS, new_alert_kind
from .reports import csv_zip, report_groups, xlsx_bytes
from .store import encode, now

PUBLIC_SOURCES = {
    **public_feeds.PUBLIC_LINKS,
    "Himalayas": himalayas.HOME,
    getonboard.SOURCE: getonboard.HOME,
}


def _summary(trigger, queries, boards):
    return {
        "trigger": trigger,
        "queries": queries,
        "boards": boards,
        "sources": [],
        "errors": [],
        "seen": 0,
        "new": 0,
        "updated": 0,
        "matched": 0,
        "job_ids": [],
    }


def _start(store, data):
    with store.connection(True) as db:
        return db.execute(
            "INSERT INTO runs(started_at,status,data) VALUES(?,'Running',?)", (now(), encode(data))
        ).lastrowid


def _save_progress(db, run_id, summary):
    db.execute("UPDATE runs SET data=? WHERE id=?", (encode(summary), run_id))


def _finish(store, run_id, summary):
    if summary["errors"]:
        status = "Partial" if any(not s.get("error") for s in summary["sources"]) else "Failed"
    else:
        status = "Completed"
    with store.connection(True) as db:
        db.execute(
            "UPDATE runs SET status=?,finished_at=?,data=? WHERE id=?",
            (status, now(), encode(summary), run_id),
        )
    return {**summary, "id": run_id, "status": status}


def _alert(db, job_id, kind, message, key):
    db.execute(
        "INSERT OR IGNORE INTO alerts(created_at,job_id,kind,message,dedup) VALUES(?,?,?,?,?)",
        (now(), job_id, kind, message, key),
    )


def _save_board(store, run_id, summary, source, board, jobs, prefs, profile, manual=False, access=None):
    stamp = now()
    counts = {
        "source": source,
        "board": board,
        "seen": len(jobs),
        "matched": 0,
        "new": 0,
        "updated": 0,
        "error": "",
    }
    ids = []
    if access:
        counts["access"] = access
    with store.connection(True) as db:
        known = {
            r[0]
            for r in db.execute("SELECT external_id FROM refs WHERE source=? AND board=?", (source, board))
        }
        for job in jobs:
            match = manual or matches_search(prefs, job)
            if not match and str(job["source_id"]) not in known:
                continue
            job_id, event = store.upsert(db, job, board, stamp)
            if match:
                ids.append(job_id)
                counts["matched"] += 1
            if event in ("new", "updated"):
                counts[event] += 1
            if prefs.get("notifications", True) and event in ("new", "updated"):
                title = f"{job['employer']} · {job['title']}"
                if event == "updated" and "Updated" in prefs.get("alert_kinds", KINDS):
                    _alert(db, job_id, "Updated", title, f"update/{job_id}/{run_id}")
                elif event == "new" and match:
                    result = assess(profile, prefs, job)
                    kind = new_alert_kind(job, result, prefs)
                    if kind:
                        _alert(db, job_id, kind, title, f"new/{job_id}")
        combined = {
            **summary,
            "sources": [*summary["sources"], counts],
            "job_ids": list(dict.fromkeys([*summary["job_ids"], *ids])),
        }
        for key in ("new", "matched", "seen", "updated"):
            combined[key] = summary[key] + counts[key]
        _save_progress(db, run_id, combined)
    summary.update(combined)


def discover(store, *, trigger="manual", only_if_due=False):
    with store.run_lease():
        prefs, profile = store.preferences(), store.active_profile()
        if only_if_due and not scheduled_due(store, prefs):
            return {"status": "Skipped", "errors": []}
        boards = prefs["boards"]
        targets = [*boards, *({"source": source, "board": ""} for source in PUBLIC_SOURCES)]
        queries = generate_queries(profile, prefs)
        summary = _summary(trigger, queries, boards)
        run_id = _start(store, summary)
        effective = {**prefs, "queries": queries}
        try:
            with sources.request_budget(
                int(prefs.get("max_requests", 60)),
                int(prefs.get("max_runtime_seconds", 180)),
                int(prefs.get("max_attempts", 3)),
            ) as budget:
                for board in targets:
                    source, slug = board["source"], board["board"]
                    try:
                        before = budget.requests_used
                        if source == "Himalayas":
                            jobs = himalayas.collect(store, queries)
                        elif source == getonboard.SOURCE:
                            jobs = getonboard.collect(store, queries)
                        elif source in public_feeds.AUTO_SOURCES:
                            jobs = public_feeds.collect_public(source, store)
                        else:
                            jobs = sources.collect(source, slug)
                        access = "Online" if budget.requests_used > before else "Cached feed"
                        _save_board(
                            store, run_id, summary, source, slug, jobs, effective, profile, access=access
                        )
                    except (ValueError, OSError) as exc:
                        label = f"{source} / {slug}" if slug else source
                        message = f"{label}: {exc}"
                        summary["errors"].append(message)
                        summary["sources"].append(
                            {
                                "source": source,
                                "board": slug,
                                "seen": 0,
                                "new": 0,
                                "matched": 0,
                                "updated": 0,
                                "error": str(exc),
                            }
                        )
                        with store.connection(True) as db:
                            _save_progress(db, run_id, summary)
                summary["http_requests"] = budget.requests_used
            if (
                trigger == "scheduled"
                and prefs.get("auto_export")
                and any(not s.get("error") for s in summary["sources"])
            ):
                # Finish first so research history in exports includes this run.
                _finish(store, run_id, summary)
                summary["exports"] = export_run(store, run_id)
        except (OSError, ValueError) as exc:
            summary["errors"].append(str(exc))
        except Exception:
            summary["errors"].append(
                "Unexpected internal failure. Completed source transactions were preserved."
            )
            _finish(store, run_id, summary)
            raise
        return _finish(store, run_id, summary)


def import_jobs(store, data):
    with store.run_lease():
        rows = sources.import_csv(data)
        summary = _summary("import", [], [])
        run_id = _start(store, summary)
        try:
            _save_board(
                store,
                run_id,
                summary,
                "Manual",
                "",
                rows,
                store.preferences(),
                store.active_profile(),
                manual=True,
            )
        except (ValueError, OSError) as exc:
            summary["errors"].append(str(exc))
        return _finish(store, run_id, summary)


def scheduled_due(store, prefs=None, instant=None):
    prefs = prefs or store.preferences()
    interval = float(prefs.get("interval_hours") or 0)
    if interval <= 0:
        return False
    runs = (r for r in store.runs() if r.get("trigger") == "scheduled" and r.get("finished_at"))
    last = next(runs, None)
    instant = instant or datetime.now(UTC)
    return last is None or instant >= datetime.fromisoformat(last["finished_at"]) + timedelta(hours=interval)


def follow_up_alerts(store):
    prefs = store.preferences()
    if not prefs.get("notifications", True) or "Follow-up" not in prefs.get("alert_kinds", KINDS):
        return
    today = datetime.now(ZoneInfo(prefs["timezone"])).date()
    with store.connection(True) as db:
        import json

        for row in db.execute(
            "SELECT a.job_id,a.data,j.data AS job FROM applications a JOIN jobs j ON j.id=a.job_id"
        ):
            app = json.loads(row["data"])
            if app.get("status") in ("Archived", "Withdrawn", "Rejected", "Accepted") or not app.get(
                "follow_up"
            ):
                continue
            try:
                due = date.fromisoformat(str(app["follow_up"])[:10])
            except ValueError:
                continue
            if due <= today:
                job = json.loads(row["job"])
                _alert(
                    db,
                    row["job_id"],
                    "Follow-up",
                    f"{job['employer']} · {job['title']} · due {due}",
                    f"follow-up/{row['job_id']}/{due}",
                )


def export_run(store, run_id):
    folder = store.path.parent / "exports"
    folder.mkdir(exist_ok=True, mode=0o700)
    groups = report_groups(store)
    paths = []
    for ext, render in (("zip", csv_zip), ("xlsx", xlsx_bytes)):
        dest = folder / f"research-{run_id}.{ext}"
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
            tmp = Path(temp.name)
        try:
            tmp.write_bytes(render(groups))
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
        paths.append(str(dest))
    return paths
