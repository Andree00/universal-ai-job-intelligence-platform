"""A single operating-system user owns one SQLite workspace."""

import hashlib
import json
import math
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

STATUSES = (
    "Discovered",
    "Saved",
    "Planning to Apply",
    "Applied",
    "Assessment",
    "Interview",
    "Final Interview",
    "Offer",
    "Accepted",
    "Rejected",
    "Withdrawn",
    "Archived",
)
ARRANGEMENTS = ("Remote", "Hybrid", "Onsite", "Flexible", "Unknown")
LIFECYCLES = (
    "Newly Discovered",
    "Verified Active",
    "Likely Active",
    "Unverified",
    "Updated",
    "Potentially Closed",
    "Confirmed Closed",
    "Archived",
)
DEFAULTS = {
    "keywords": [],
    "excluded_keywords": [],
    "employers": [],
    "excluded_employers": [],
    "locations": [],
    "arrangements": [],
    "work_authorizations": [],
    "residence": "",
    "min_salary": 0,
    "currency": "USD",
    "period": "annual",
    "include_unknown_salary": True,
    "boards": [],
    "interval_hours": 0,
    "timezone": "UTC",
    "notifications": True,
    "auto_export": False,
    "expand_queries": True,
    "max_requests": 60,
    "max_attempts": 3,
    "max_runtime_seconds": 180,
}


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def local_folder():
    if explicit := os.environ.get("JOBINTEL_HOME"):
        return Path(explicit).expanduser().resolve()
    root = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    return (Path(root) if root else Path.home() / ".local" / "share") / "JobIntelligence"


def canonical_url(url):
    parts = urlsplit(url)
    if (
        parts.scheme.lower() not in ("http", "https")
        or not parts.hostname
        or parts.username
        or parts.password
    ):
        raise ValueError("A valid public listing URL is required.")
    tracking = {"gh_src", "lever-source", "lever-origin", "referrer", "source", "trk"}
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in tracking
    ]
    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path.rstrip("/") or "/",
            urlencode(sorted(query)),
            "",
        )
    )


def validate_preferences(prefs):
    result = {**DEFAULTS, **prefs}
    for key in (
        "keywords",
        "excluded_keywords",
        "employers",
        "excluded_employers",
        "locations",
        "arrangements",
        "work_authorizations",
    ):
        if not isinstance(result[key], list) or not all(isinstance(s, str) for s in result[key]):
            raise ValueError(f"{key} must be a list of text values.")
        result[key] = list(dict.fromkeys(s.strip() for s in result[key] if s.strip()))
    if not set(result["arrangements"]).issubset(ARRANGEMENTS):
        raise ValueError("Choose a supported work arrangement.")
    for name in ("min_salary", "interval_hours"):
        number = float(result[name] or 0)
        if not math.isfinite(number) or number < 0:
            raise ValueError(f"{name} must be a finite nonnegative number.")
        result[name] = number
    for key in ("preferred_salary_min", "preferred_salary_max"):
        amount = float(result.get(key) or 0)
        if not math.isfinite(amount) or amount < 0:
            raise ValueError("Preferred salary amounts must be finite and nonnegative.")
        result[key] = amount or None
    if (
        result["preferred_salary_max"] is not None
        and result["preferred_salary_min"] is not None
        and result["preferred_salary_max"] < result["preferred_salary_min"]
    ):
        raise ValueError("The upper end of the preferred salary range must reach the lower end.")
    if result["period"] not in ("annual", "monthly", "hourly"):
        raise ValueError("Choose an annual, monthly or hourly salary period.")
    result["currency"] = str(result["currency"]).strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", result["currency"]):
        raise ValueError("Enter a three-letter currency code.")
    try:
        ZoneInfo(result["timezone"])
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        raise ValueError("Choose a valid IANA time zone.") from None
    from .sources import SOURCES

    if not isinstance(result["boards"], list) or len(result["boards"]) > 25:
        raise ValueError("Configure up to 25 employer boards.")
    boards = []
    for row in result["boards"]:
        if not isinstance(row, dict) or row.get("source") not in SOURCES:
            raise ValueError("Unrecognized job board source.")
        board = str(row.get("board", "")).strip()
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}", board):
            raise ValueError("Use an employer board identifier, such as acme.")
        entry = {"source": row["source"], "board": board}
        if entry not in boards:
            boards.append(entry)
    result["boards"] = boards
    for name, maximum in (("max_requests", 500), ("max_runtime_seconds", 1800), ("max_attempts", 3)):
        if not isinstance(result[name], int) or not 1 <= result[name] <= maximum:
            raise ValueError(f"{name} must be an integer from 1 to {maximum}.")
    return result


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profiles(id INTEGER PRIMARY KEY,name TEXT NOT NULL,data TEXT NOT NULL,
 created_at TEXT NOT NULL,active INTEGER NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS one_active ON profiles(active) WHERE active=1;
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY,data TEXT NOT NULL,first_seen TEXT NOT NULL,
 last_seen TEXT NOT NULL,lifecycle TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS refs(source TEXT NOT NULL, board TEXT NOT NULL, external_id TEXT NOT NULL,
 job_id INTEGER NOT NULL REFERENCES jobs ON DELETE CASCADE,canonical TEXT NOT NULL,
 data TEXT NOT NULL,first_seen TEXT NOT NULL,last_seen TEXT NOT NULL,
 PRIMARY KEY(source,board,external_id));
CREATE INDEX IF NOT EXISTS ref_url ON refs(canonical);
CREATE INDEX IF NOT EXISTS ref_requisition ON refs(json_extract(data,'$.requisition_id'));
CREATE TABLE IF NOT EXISTS changes(id INTEGER PRIMARY KEY,job_id INTEGER REFERENCES jobs ON DELETE CASCADE,
 at TEXT NOT NULL, event TEXT NOT NULL,data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS applications(job_id INTEGER PRIMARY KEY REFERENCES jobs ON DELETE CASCADE,data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reviews(job_id INTEGER PRIMARY KEY REFERENCES jobs ON DELETE CASCADE,
 fingerprint TEXT NOT NULL,reviewed_at TEXT NOT NULL,evidence TEXT NOT NULL,data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY,started_at TEXT NOT NULL,finished_at TEXT,
 status TEXT NOT NULL,data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS leases(name TEXT PRIMARY KEY,token TEXT NOT NULL,expires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY,created_at TEXT NOT NULL, job_id INTEGER REFERENCES jobs ON DELETE CASCADE,
 kind TEXT NOT NULL,message TEXT NOT NULL,dedup TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS ai_cache(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ai_pending(key TEXT PRIMARY KEY,token TEXT NOT NULL,expires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ai_usage(id INTEGER PRIMARY KEY,at TEXT NOT NULL,model TEXT NOT NULL,
 reserved_usd REAL NOT NULL,input_tokens INTEGER,output_tokens INTEGER);
"""


class Store:
    def __init__(self, path=None):
        self.path = Path(path) if path else local_folder() / "workspace.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        if os.name != "nt":
            self.path.chmod(0o600)

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def get_setting(self, key, default=None):
        with self.connection() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_setting(self, key, value):
        with self.connection(True) as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, encode(value)))

    def preferences(self):
        return {**DEFAULTS, **self.get_setting("preferences", {}), **self.get_setting("fx", {})}

    def save_preferences(self, prefs):
        self.set_setting(
            "preferences", validate_preferences({k: v for k, v in prefs.items() if not k.startswith("_")})
        )

    def profiles(self):
        with self.connection() as db:
            return [
                {
                    **json.loads(r["data"]),
                    "id": r["id"],
                    "name": r["name"],
                    "created_at": r["created_at"],
                    "active": bool(r["active"]),
                }
                for r in db.execute("SELECT * FROM profiles ORDER BY id DESC")
            ]

    def active_profile(self):
        return next((r for r in self.profiles() if r["active"]), {})

    def save_profile(self, name, profile):
        if not str(name).strip() or not any(
            profile.get(k) for k in ("text", "skills", "experience", "titles", "education", "credentials")
        ):
            raise ValueError("Enter a profile name and professional information.")
        with self.connection(True) as db:
            db.execute("UPDATE profiles SET active=0 WHERE active=1")
            # Retired CV IDs may still be referenced by an application.
            highest = db.execute("""SELECT max(n) FROM (
                SELECT max(id) AS n FROM profiles UNION ALL
                SELECT CAST(value AS INTEGER) FROM settings WHERE key='last_profile_id' UNION ALL
                SELECT max(CAST(json_extract(data,'$.profile_id') AS INTEGER)) FROM applications)""").fetchone()[
                0
            ]
            profile_id = (highest or 0) + 1
            db.execute("INSERT OR REPLACE INTO settings VALUES('last_profile_id',?)", (encode(profile_id),))
            db.execute(
                "INSERT INTO profiles(id,name,data,created_at,active) VALUES(?,?,?,?,1)",
                (profile_id, name.strip(), encode(profile), now()),
            )
            return profile_id

    def activate_profile(self, profile_id):
        with self.connection(True) as db:
            if not db.execute("SELECT 1 FROM profiles WHERE id=?", (profile_id,)).fetchone():
                raise ValueError("Profile no longer exists.")
            db.execute("UPDATE profiles SET active=0 WHERE active=1")
            db.execute("UPDATE profiles SET active=1 WHERE id=?", (profile_id,))

    def delete_profile(self, profile_id):
        with self.connection(True) as db:
            db.execute("DELETE FROM profiles WHERE id=?", (profile_id,))
            if not db.execute("SELECT 1 FROM profiles WHERE active=1").fetchone():
                db.execute("UPDATE profiles SET active=1 WHERE id=(SELECT max(id) FROM profiles)")
            db.execute("DELETE FROM ai_cache")
            db.execute(
                "INSERT OR REPLACE INTO settings VALUES('ai_generation',?)", (encode(uuid.uuid4().hex),)
            )

    def jobs(self, *, include_expired=False):
        with self.connection() as db:
            sources = {}
            verified = dict(
                db.execute("""SELECT job_id,max(at) FROM changes WHERE event IN
                ('Verified Active','Confirmed Closed') GROUP BY job_id""")
            )
            for r in db.execute("SELECT * FROM refs ORDER BY first_seen,source"):
                ref = json.loads(r["data"])
                sources.setdefault(r["job_id"], []).append(
                    {
                        k: ref.get(k)
                        for k in ("source", "source_id", "source_url", "url", "verification", "board")
                    }
                    | {"last_seen": r["last_seen"]}
                )
            rows = db.execute("""SELECT j.*, a.data AS app, r.data AS reviewed,r.evidence,r.reviewed_at,r.fingerprint
                FROM jobs j LEFT JOIN applications a ON a.job_id=j.id LEFT JOIN reviews r ON r.job_id=j.id
                ORDER BY j.id DESC""")
            result = []
            stamp = now()
            refresh_cutoff = (datetime.now(UTC) - timedelta(hours=24)).isoformat(timespec="seconds")
            for r in rows:
                job_data = json.loads(r["data"])
                stale = job_data["source"] == "Get on Board" and not any(
                    ref["source"] == "Get on Board"
                    and ref["source_id"] == job_data["source_id"]
                    and ref["last_seen"] > refresh_cutoff
                    for ref in sources[r["id"]]
                )
                if stale:
                    if not include_expired or not r["app"]:
                        continue
                    job_data = {k: job_data[k] for k in ("source", "source_id", "url", "source_url")}
                    job_data.update(title="Listing awaiting refresh", employer="Get on Board", description="")
                expired = (
                    job_data.get("source") == "Himalayas"
                    and job_data.get("deadline")
                    and job_data["deadline"] <= stamp
                )
                if expired and not include_expired:
                    continue
                app = json.loads(r["app"] or "{}")
                current = not stale and r["fingerprint"] == hashlib.sha256(r["data"].encode()).hexdigest()
                fields = json.loads(r["reviewed"] or "{}") if current else {}
                result.append(
                    {
                        **job_data,
                        **fields,
                        "review_current": current,
                        "reviewed_at": r["reviewed_at"],
                        "review_evidence": None if stale else r["evidence"],
                        "source_fingerprint": hashlib.sha256(r["data"].encode()).hexdigest(),
                        "id": r["id"],
                        "first_seen": r["first_seen"],
                        "last_seen": r["last_seen"],
                        "last_verified": verified.get(r["id"]),
                        "lifecycle": "Confirmed Closed"
                        if expired
                        else "Unverified"
                        if stale
                        else r["lifecycle"],
                        "sources": sources[r["id"]],
                        "application": app,
                        "status": app.get("status", "Discovered"),
                        "notes": app.get("notes", ""),
                    }
                )
            return result

    def upsert(self, db, job, board, stamp):
        source, external_id = job["source"], str(job["source_id"])
        canonical = canonical_url(job["url"])
        job = {**job, "board": board}
        disclosed = any(job.get(k) is not None for k in ("salary_min", "salary_max"))
        if disclosed and job.get("verification") == "Public job feed":
            job.update(salary_source=source + " listing", salary_confidence="Published by job index")
        elif disclosed and source != "Manual":
            job.update(salary_source="Employer-advertised", salary_confidence="Published structured amount")
        elif disclosed:
            job.update(salary_source="User-entered listing", salary_confidence="Unverified")
        else:
            job.update(salary_source="Undisclosed", salary_confidence="Unknown")
        data = encode(job)
        ref = db.execute(
            "SELECT job_id,data FROM refs WHERE source=? AND board=? AND external_id=?",
            (source, board, external_id),
        ).fetchone()
        if ref:
            job_id = ref["job_id"]
            event = "updated" if ref["data"] != data else "seen"
        else:
            # Distinct IDs on the same employer board can represent separate requisitions.
            same_url = db.execute(
                """SELECT DISTINCT r.job_id FROM refs r WHERE r.canonical=?
                AND (?='Manual' OR NOT EXISTS(SELECT 1 FROM refs s WHERE s.job_id=r.job_id AND s.source=? AND s.board=?))""",
                (canonical, source, source, board),
            ).fetchall()
            if not same_url and job.get("requisition_id") and job.get("description") and job.get("location"):
                # A requisition can have multiple openings. Cross-check title, location, employer and text.
                from difflib import SequenceMatcher

                candidates = db.execute(
                    """SELECT job_id,data FROM refs WHERE json_extract(data,'$.requisition_id')=?
                       AND NOT EXISTS(SELECT 1 FROM refs other WHERE other.job_id=refs.job_id AND
                       other.source=? AND other.board=?)""",
                    (job["requisition_id"], source, board),
                ).fetchall()
                matches = set()
                words = job["description"].casefold().split()[:400]
                for candidate in candidates:
                    other = json.loads(candidate["data"])
                    if len(words) >= 12 and all(
                        str(job[k]).strip().casefold() == str(other.get(k, "")).strip().casefold()
                        for k in ("employer", "location", "title")
                    ):
                        similarity = SequenceMatcher(
                            None, words, other.get("description", "").casefold().split()[:400]
                        ).ratio()
                        if similarity >= 0.9:
                            matches.add(candidate["job_id"])
                same_url = [(i,) for i in matches]
            if len(same_url) == 1:
                job_id, event = same_url[0][0], "linked"
            else:
                job_id = db.execute(
                    "INSERT INTO jobs(data,first_seen,last_seen,lifecycle) VALUES(?,?,?,?)",
                    (data, stamp, stamp, "Newly Discovered"),
                ).lastrowid
                event = "new"
        db.execute(
            """INSERT INTO refs VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(source,board,external_id) DO UPDATE SET canonical=excluded.canonical,
            data=excluded.data,last_seen=excluded.last_seen""",
            (source, board, external_id, job_id, canonical, data, stamp, stamp),
        )
        if event in ("updated", "linked", "new"):
            db.execute(
                "INSERT INTO changes(job_id,at,event,data) VALUES(?,?,?,?)", (job_id, stamp, event, data)
            )
        old = db.execute("SELECT data,lifecycle FROM jobs WHERE id=?", (job_id,)).fetchone()
        current = json.loads(old["data"])
        # A manual cross-reference can add provenance without displacing the employer's record.
        manual = job.get("verification") == "Unverified" or source.casefold().startswith("manual")
        same_primary = (current.get("source"), current.get("board"), str(current.get("source_id"))) == (
            source,
            board,
            external_id,
        )
        primary = same_primary or (not manual and current.get("verification") == "Unverified")
        db.execute(
            "UPDATE jobs SET data=?,last_seen=?,lifecycle=? WHERE id=?",
            (
                data if primary else old["data"],
                stamp,
                "Updated"
                if event == "updated" and primary and old["lifecycle"] not in ("Archived", "Confirmed Closed")
                else old["lifecycle"],
                job_id,
            ),
        )
        return job_id, event

    def save_application(self, job_id, application):
        with self.connection(True) as db:
            if not db.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
                raise ValueError("Job no longer exists.")
            row = db.execute("SELECT data FROM applications WHERE job_id=?", (job_id,)).fetchone()
            data = {**(json.loads(row[0]) if row else {}), **application}
            if data.get("status", "Discovered") not in STATUSES:
                raise ValueError("Choose a supported application stage.")
            db.execute("INSERT OR REPLACE INTO applications VALUES(?,?)", (job_id, encode(data)))

    def review_requirements(self, job_id, fields, evidence, expected_fingerprint):
        from .review import validate_review

        fields = validate_review(fields, evidence)
        with self.connection(True) as db:
            row = db.execute("SELECT data FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise ValueError("Job no longer exists.")
            fingerprint = hashlib.sha256(row["data"].encode()).hexdigest()
            if expected_fingerprint != fingerprint:
                raise ValueError("The listing changed. Reopen it and review the latest source.")
            stamp = now()
            db.execute(
                "INSERT OR REPLACE INTO reviews VALUES(?,?,?,?,?)",
                (job_id, fingerprint, stamp, evidence.strip(), encode(fields)),
            )
            db.execute(
                "INSERT INTO changes(job_id,at,event,data) VALUES(?,?,?,?)",
                (
                    job_id,
                    stamp,
                    "Requirements reviewed",
                    encode({"fields": fields, "evidence": evidence.strip()}),
                ),
            )

    def history(self, job_id):
        with self.connection() as db:
            return [
                dict(r) | {"data": json.loads(r["data"])}
                for r in db.execute("SELECT * FROM changes WHERE job_id=? ORDER BY id DESC", (job_id,))
            ]

    def set_lifecycle(self, job_id, state, evidence):
        if state not in LIFECYCLES or not str(evidence or "").strip():
            raise ValueError("Select a vacancy state and record the supporting evidence.")
        with self.connection(True) as db:
            if not db.execute("UPDATE jobs SET lifecycle=? WHERE id=?", (state, job_id)).rowcount:
                raise ValueError("Job no longer exists.")
            db.execute(
                "INSERT INTO changes(job_id,at,event,data) VALUES(?,?,?,?)",
                (job_id, now(), state, encode({"evidence": evidence.strip(), "origin": "User review"})),
            )
            if state == "Confirmed Closed":
                _prefs = db.execute("SELECT value FROM settings WHERE key='preferences'").fetchone()
                prefs = json.loads(_prefs[0]) if _prefs else {}
                if prefs.get("notifications", True) and state in prefs.get("alert_kinds", [state]):
                    db.execute(
                        "INSERT OR IGNORE INTO alerts(created_at,job_id,kind,message,dedup) VALUES(?,?,?,?,?)",
                        (now(), job_id, state, evidence.strip(), f"closed/{job_id}/{evidence.strip()}"),
                    )

    def runs(self):
        with self.connection() as db:
            return [
                {**json.loads(r["data"]), **{k: r[k] for k in ("id", "started_at", "finished_at", "status")}}
                for r in db.execute("SELECT * FROM runs ORDER BY id DESC")
            ]

    def alerts(self):
        with self.connection() as db:
            return [dict(r) for r in db.execute("SELECT * FROM alerts ORDER BY id DESC")]

    def backup(self):
        dest = self.path.parent / "backups" / f"workspace-{uuid.uuid4().hex}.sqlite3"
        dest.parent.mkdir(exist_ok=True, mode=0o700)
        with self.connection() as db:
            other = sqlite3.connect(dest)
            try:
                db.backup(other)
            finally:
                other.close()
        if os.name != "nt":
            dest.chmod(0o600)
        return str(dest)

    def export_private(self):
        return {
            "profiles": self.profiles(),
            "preferences": self.preferences(),
            "jobs": self.jobs(include_expired=True),
            "research": self.runs(),
            "alerts": self.alerts(),
            "saved_filters": self.get_setting("saved_filters", {}),
            "history": self._all_changes(),
            "benchmarks": self.get_setting("benchmarks", []),
            "ai_options": self.get_setting("ai_options", {}),
            "email_preferences": self.get_setting("email", {}),
        }

    def _all_changes(self):
        with self.connection() as db:
            return [
                dict(r) | {"data": json.loads(r["data"])}
                for r in db.execute("SELECT * FROM changes ORDER BY id")
            ]

    def erase_private(self):
        with self.connection(True) as db:
            db.execute("PRAGMA secure_delete=ON")
            if db.execute("SELECT 1 FROM leases WHERE expires>?", (now(),)).fetchone():
                raise ValueError("Wait for the active search to finish before clearing the workspace.")
            for table in (
                "jobs",
                "profiles",
                "runs",
                "settings",
                "leases",
                "ai_cache",
                "ai_usage",
                "ai_pending",
            ):
                db.execute(f"DELETE FROM {table}")
            db.execute("INSERT INTO settings VALUES('ai_generation',?)", (encode(uuid.uuid4().hex),))
        with self.connection() as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.execute("VACUUM")

    @contextmanager
    def run_lease(self):
        token = uuid.uuid4().hex
        stamp = now()
        expires = (datetime.now(UTC) + timedelta(hours=2)).isoformat(timespec="seconds")
        with self.connection(True) as db:
            db.execute("DELETE FROM leases WHERE expires<=?", (stamp,))
            if not db.execute(
                "INSERT OR IGNORE INTO leases VALUES('discovery',?,?)", (token, expires)
            ).rowcount:
                raise ValueError("Another discovery run is already active.")
            db.execute("UPDATE runs SET status='Interrupted',finished_at=? WHERE status='Running'", (stamp,))
        try:
            yield
        finally:
            with self.connection(True) as db:
                db.execute("DELETE FROM leases WHERE name='discovery' AND token=?", (token,))
