"""The application tracker: everything you have applied for, what stage it is at and what happened."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from . import db

SGT = timezone(timedelta(hours=8))

# Statuses that mean "I have applied", in the order an application usually moves through them.
TRACKED = ["applied", "assessment", "interview", "offer", "rejected", "withdrawn"]
JOB_STATUSES = ["new", "saved", "applying", *TRACKED, "ignored"]
_TRACKED_SQL = "(" + ",".join(f"'{s}'" for s in TRACKED) + ")"


def today() -> str:
    return datetime.now(SGT).date().isoformat()


def add_event(app_id: int, message: str) -> None:
    db.execute("INSERT INTO application_events(application_id, ts, message) VALUES(?,?,?)", (app_id, db.now_iso(), message))


def set_job_status(job_id: int, status: str, note: str = "") -> None:
    """Change a posting's status, keeping the tracker in step with it."""
    if status not in JOB_STATUSES:
        raise ValueError("Unknown status")
    job = db.query_one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise ValueError("Posting not found")
    db.execute("UPDATE jobs SET app_status=? WHERE id=?", (status, job_id))
    if status not in TRACKED:
        return
    app_id = _ensure_for_job(job)
    if job["app_status"] != status:
        add_event(app_id, f"Status: {status}" + (f". {note}" if note else ""))
    db.execute("UPDATE applications SET status=?, updated_at=? WHERE id=?", (status, db.now_iso(), app_id))


def _ensure_for_job(job: dict, applied_at: str | None = None) -> int:
    row = db.query_one("SELECT id FROM applications WHERE job_id=?", (job["id"],))
    if row:
        return row["id"]
    now = db.now_iso()
    return db.execute("INSERT INTO applications(job_id, company, role, url, applied_at, created_at, updated_at) "
                      "VALUES(?,?,?,?,?,?,?)", (job["id"], job["company"], job["title"], job["url"], applied_at or today(), now, now))


def backfill() -> None:
    """Postings already marked as applied before the tracker existed. The applied date is unknown, so it stays empty."""
    for j in db.query(f"SELECT * FROM jobs WHERE app_status IN {_TRACKED_SQL} AND id NOT IN "
                      "(SELECT job_id FROM applications WHERE job_id IS NOT NULL)"):
        app_id = _ensure_for_job(j)
        db.execute("UPDATE applications SET applied_at=NULL, status=? WHERE id=?", (j["app_status"], app_id))


def create(body: dict) -> int:
    """Add an application by hand."""
    company = (body.get("company") or "").strip()
    if not company:
        raise ValueError("Enter the company name")
    status = body.get("status") or "applied"
    if status not in TRACKED:
        raise ValueError("Unknown status")
    now = db.now_iso()
    app_id = db.execute(
        "INSERT INTO applications(company, role, url, status, applied_at, notes, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
        (company, (body.get("role") or "").strip(), safe_url(body.get("url")), status,
         body.get("applied_at") or today(), body.get("notes") or "", now, now))
    add_event(app_id, "Added by you")
    return app_id


def create_from_url(url: str, note: str) -> int:
    """An agent finished an application for a pasted address, so there is no posting to link to."""
    host = (urlparse(url).hostname or "Unknown company").removeprefix("www.")
    now = db.now_iso()
    app_id = db.execute("INSERT INTO applications(company, role, url, applied_at, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                        (host, "", url, today(), now, now))
    add_event(app_id, note)
    return app_id


def safe_url(url: str | None) -> str:
    """Only web addresses: these are shown as links."""
    url = (url or "").strip()
    if url and not url.lower().startswith(("http://", "https://")):
        raise ValueError("The link must start with http:// or https://")
    return url


_SELECT = (f"SELECT a.*, COALESCE(j.app_status, a.status) AS status, j.source AS job_source "
           "FROM applications a LEFT JOIN jobs j ON j.id = a.job_id "
           f"WHERE COALESCE(j.app_status, a.status) IN {_TRACKED_SQL}")


def all_applications() -> list[dict]:
    rows = db.query(_SELECT + " ORDER BY COALESCE(a.applied_at, a.created_at) DESC, a.id DESC")
    mail = {}
    for m in db.query("SELECT application_id, COUNT(*) n, SUM(seen=0) unseen, MAX(received_at) last FROM mail_messages "
                      "WHERE application_id IS NOT NULL GROUP BY application_id"):
        mail[m["application_id"]] = m
    for r in rows:
        m = mail.get(r["id"]) or {}
        r["replies"], r["unseen"], r["last_reply_at"] = m.get("n", 0), m.get("unseen") or 0, m.get("last")
    return rows


def get(app_id: int) -> dict | None:
    r = db.query_one(_SELECT + " AND a.id=?", (app_id,))
    if r:
        r["events"] = db.query("SELECT ts, message FROM application_events WHERE application_id=? ORDER BY id", (app_id,))
        r["messages"] = db.query("SELECT * FROM mail_messages WHERE application_id=? ORDER BY received_at DESC", (app_id,))
    return r


def update(app_id: int, body: dict) -> None:
    a = get(app_id)
    if not a:
        raise ValueError("Application not found")
    new_status = body.get("status")
    if new_status and new_status != a["status"]:
        if new_status not in TRACKED:
            raise ValueError("Unknown status")
        if a["job_id"]:
            set_job_status(a["job_id"], new_status)
        else:
            add_event(app_id, f"Status: {new_status}")
            db.execute("UPDATE applications SET status=? WHERE id=?", (new_status, app_id))
    if "url" in body:
        body = {**body, "url": safe_url(body["url"])}
    if "company" in body and not (body["company"] or "").strip():
        raise ValueError("Enter the company name")
    for k in ("company", "role", "url", "applied_at", "next_step", "next_step_date", "notes"):
        if k in body:
            db.execute(f"UPDATE applications SET {k}=? WHERE id=?", ((body[k] or "").strip() or ("" if k in ("role", "url", "notes") else None), app_id))
    db.execute("UPDATE applications SET updated_at=? WHERE id=?", (db.now_iso(), app_id))


def delete(app_id: int) -> None:
    """Remove from the tracker. A linked posting goes back to 'saved'; nothing is deleted from your Gmail."""
    a = get(app_id)
    if not a:
        return
    if a["job_id"]:
        db.execute("UPDATE jobs SET app_status='saved' WHERE id=?", (a["job_id"],))
    # Keep the record of which emails were seen, or the next check would bring them back as new.
    db.execute("UPDATE mail_messages SET application_id=NULL, seen=1 WHERE application_id=?", (app_id,))
    db.execute("DELETE FROM application_events WHERE application_id=?", (app_id,))
    db.execute("DELETE FROM applications WHERE id=?", (app_id,))
