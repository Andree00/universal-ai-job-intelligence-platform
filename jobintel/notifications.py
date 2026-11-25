"""Local alert preferences and optional TLS email digests."""

import json
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import parseaddr

from .store import encode, now

KINDS = (
    "Strong match",
    "High salary",
    "Preferred employer",
    "Keyword match",
    "Discovered",
    "Updated",
    "Follow-up",
    "Confirmed Closed",
)


def new_alert_kind(job, assessment, prefs):
    allowed = set(prefs.get("alert_kinds", KINDS))
    options = []
    if (
        assessment["priority"] == "Apply first"
        and assessment["eligibility"] == "Verified Eligible"
        and not assessment["gaps"]
    ):
        options.append("Strong match")
    if assessment["salary_detail"]["status"] == "Meets minimum":
        options.append("High salary")
    if any(k.casefold() in job["employer"].casefold() for k in prefs.get("employers", [])):
        options.append("Preferred employer")
    if any(
        k.casefold() in (job["title"] + " " + job.get("description", "")).casefold()
        for k in prefs.get("keywords", [])
    ):
        options.append("Keyword match")
    return next((k for k in (*options, "Discovered") if k in allowed), None)


def destination():
    host = os.environ.get("JOBINTEL_SMTP_HOST", "").strip()
    sender = os.environ.get("JOBINTEL_SMTP_FROM", "").strip()
    to = os.environ.get("JOBINTEL_SMTP_TO", "").strip()
    if not host or not all(
        "@" in x and parseaddr(x)[1] == x and "\n" not in x and "\r" not in x for x in (sender, to)
    ):
        return None
    try:
        port = int(os.environ.get("JOBINTEL_SMTP_PORT", "465"))
        if not 1 <= port <= 65535:
            return None
    except ValueError:
        return None
    return host, port, sender, to


def configure_email(store, enabled):
    dest = destination()
    if enabled and not dest:
        raise ValueError("Set the SMTP host, sender and recipient in the process environment first.")
    with store.connection(True) as db:
        current = db.execute("SELECT value FROM settings WHERE key='email'").fetchone()
        existing = json.loads(current[0]) if current else {}
        if enabled and existing.get("enabled") and existing.get("recipient") == dest[3]:
            return
        latest = db.execute("SELECT coalesce(max(id),0) FROM alerts").fetchone()[0]
        value = {
            "enabled": bool(enabled),
            "recipient": dest[3] if enabled else "",
            "cursor": latest,
            "outcome": "Waiting for new alerts" if enabled else "Disabled",
        }
        db.execute("INSERT OR REPLACE INTO settings VALUES('email',?)", (encode(value),))


def deliver_digest(store):
    dest = destination()
    config = store.get_setting("email", {})
    if not config.get("enabled") or not dest or config.get("recipient") != dest[3]:
        return
    host, port, sender, recipient = dest
    # Reserve the cursor before transmission. An ambiguous SMTP outcome must not trigger a second email.
    with store.connection(True) as db:
        saved = db.execute("SELECT value FROM settings WHERE key='email'").fetchone()
        config = json.loads(saved[0]) if saved else {}
        if not config.get("enabled") or config.get("recipient") != recipient:
            return
        alerts = db.execute(
            """SELECT a.id,a.kind,j.data FROM alerts a JOIN jobs j ON j.id=a.job_id
            WHERE a.id>? ORDER BY a.id LIMIT 50""",
            (config["cursor"],),
        ).fetchall()
        if not alerts:
            return
        config.update(cursor=alerts[-1]["id"], outcome="Delivery unconfirmed", attempted_at=now())
        db.execute("UPDATE settings SET value=? WHERE key='email'", (encode(config),))
    msg = EmailMessage()
    msg["Subject"] = f"Job research · {len(alerts)} new alerts"
    msg["From"], msg["To"] = sender, recipient
    lines = []
    for alert in alerts:
        job = json.loads(alert["data"])
        lines.append(f"{alert['kind']} · {job['employer']} · {job['title']}\n{job['url']}")
    msg.set_content("\n\n".join(lines))
    try:
        with smtplib.SMTP_SSL(host, port, timeout=12, context=ssl.create_default_context()) as smtp:
            if user := os.environ.get("JOBINTEL_SMTP_USER"):
                smtp.login(user, os.environ.get("JOBINTEL_SMTP_PASSWORD", ""))
            smtp.send_message(msg)
        outcome = "Accepted by mail server"
    except (OSError, smtplib.SMTPException):
        outcome = "Delivery unconfirmed. Alerts remain available on the dashboard."
    with store.connection(True) as db:
        saved = db.execute("SELECT value FROM settings WHERE key='email'").fetchone()
        if saved and json.loads(saved[0]) == config:
            db.execute(
                "UPDATE settings SET value=? WHERE key='email'", (encode({**config, "outcome": outcome}),)
            )
