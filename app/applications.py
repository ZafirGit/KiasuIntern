"""The job tracker: every job you have chosen, what stage it is at and what happened.

A job is tracked from "to apply" onwards, whether you apply yourself or with an agent."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from . import db

SGT = timezone(timedelta(hours=8))

# Statuses shown in the tracker, in the order a job usually moves through them. "saved" is shown as "To apply".
TO_APPLY = ["saved", "applying"]
APPLIED = ["applied", "assessment", "interview", "offer", "rejected", "withdrawn"]
TRACKED = [*TO_APPLY, *APPLIED]
JOB_STATUSES = ["new", *TRACKED, "ignored"]
_TRACKED_SQL = "(" + ",".join(f"'{s}'" for s in TRACKED) + ")"
_LIVE_RUNS = "('queued','running','waiting_input','waiting_user','ready_to_submit')"


def today() -> str:
    return datetime.now(SGT).date().isoformat()


def add_event(app_id: int, message: str) -> None:
    db.execute("INSERT INTO application_events(application_id, ts, message) VALUES(?,?,?)", (app_id, db.now_iso(), message))


def set_job_status(job_id: int, status: str, note: str = "", via_agent: bool = False) -> None:
    """Change a posting's status, keeping the tracker in step with it."""
    if status not in JOB_STATUSES:
        raise ValueError("Unknown status")
    job = db.query_one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise ValueError("Posting not found")
    db.execute("UPDATE jobs SET app_status=? WHERE id=?", (status, job_id))
    if status in TRACKED:
        _record(_ensure_for_job(job), job["app_status"], status, note, via_agent)


def _record(app_id: int, old: str, new: str, note: str = "", via_agent: bool = False) -> None:
    """Write a status change to the tracker: the history, the applied date and whether an agent applied."""
    a = db.query_one("SELECT * FROM applications WHERE id=?", (app_id,))
    applied_at, agent = a["applied_at"], a["via_agent"]
    if new in TO_APPLY:
        applied_at, agent = None, 0
    elif old not in APPLIED:
        applied_at = applied_at or today()
    if via_agent:
        agent = 1
    if old != new:
        if new == "saved" and old not in TRACKED:
            message = "Added to Job Tracker"
        else:
            message = "Status: " + ("to apply" if new == "saved" else new)
        add_event(app_id, message + (f". {note}" if note else ""))
    elif via_agent and not a["via_agent"]:
        add_event(app_id, note)
    db.execute("UPDATE applications SET status=?, applied_at=?, via_agent=?, updated_at=? WHERE id=?",
               (new, applied_at, agent, db.now_iso(), app_id))


def track(job_id: int) -> int:
    """Put a posting in the tracker as "to apply", unless it is there already. Returns the tracker id."""
    job = db.query_one("SELECT app_status FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise ValueError("Posting not found")
    if job["app_status"] not in TRACKED:
        set_job_status(job_id, "saved")
    return db.query_one("SELECT id FROM applications WHERE job_id=?", (job_id,))["id"]


def agent_stopped(job_id: int, note: str) -> None:
    """An agent was cancelled or failed before the application went in: the job is "to apply" again."""
    if db.query_one(f"SELECT 1 FROM agent_runs WHERE job_id=? AND status IN {_LIVE_RUNS}", (job_id,)):
        return  # another agent is still on it
    if db.query_one("SELECT 1 FROM jobs WHERE id=? AND app_status='applying'", (job_id,)):
        set_job_status(job_id, "saved", note)


def _ensure_for_job(job: dict) -> int:
    row = db.query_one("SELECT id FROM applications WHERE job_id=?", (job["id"],))
    if row:
        return row["id"]
    now = db.now_iso()
    return db.execute("INSERT INTO applications(job_id, company, role, url, via_agent, created_at, updated_at) "
                      "VALUES(?,?,?,?,0,?,?)", (job["id"], job["company"], job["title"], job["url"], now, now))


def backfill() -> None:
    """Every posting with a tracked status has a tracker entry. An unknown applied date stays empty."""
    _upgrade()
    for j in db.query(f"SELECT * FROM jobs WHERE app_status IN {_TRACKED_SQL} AND id NOT IN "
                      "(SELECT job_id FROM applications WHERE job_id IS NOT NULL)"):
        db.execute("UPDATE applications SET status=? WHERE id=?", (j["app_status"], _ensure_for_job(j)))


def _upgrade() -> None:
    """Once, for data from before the Job Tracker: it held only jobs you had applied to."""
    if db.query_one("SELECT 1 FROM settings WHERE key='job_tracker'"):
        return
    # Tailored documents and emails now live inside a tracked job, so jobs that have them must be in the tracker.
    db.execute("UPDATE jobs SET app_status='saved' WHERE app_status='new' AND id IN "
               "(SELECT job_id FROM documents UNION SELECT job_id FROM emails)")
    # Agents that failed used to leave the posting at "applying".
    db.execute(f"UPDATE jobs SET app_status='saved' WHERE app_status='applying' AND id IN (SELECT job_id FROM agent_runs) "
               f"AND id NOT IN (SELECT job_id FROM agent_runs WHERE job_id IS NOT NULL AND status IN {_LIVE_RUNS})")
    db.execute("UPDATE applications SET via_agent=1 WHERE id IN "
               "(SELECT application_id FROM application_events WHERE message LIKE '%Submitted through an agent')")
    # A posting and its application had separate notes. Now there is one set, kept with the posting.
    for a in db.query("SELECT a.id, a.job_id, a.notes, j.notes AS job_notes FROM applications a JOIN jobs j ON j.id=a.job_id "
                      "WHERE a.notes <> ''"):
        db.execute("UPDATE jobs SET notes=? WHERE id=?", ("\n\n".join(filter(None, (a["job_notes"], a["notes"]))), a["job_id"]))
        db.execute("UPDATE applications SET notes='' WHERE id=?", (a["id"],))
    db.execute("INSERT INTO settings(key, value) VALUES('job_tracker', '1')")


def create(body: dict) -> int:
    """Add a job by hand."""
    company = (body.get("company") or "").strip()
    if not company:
        raise ValueError("Enter the company name")
    status = body.get("status") or "applied"
    if status not in TRACKED:
        raise ValueError("Unknown status")
    now = db.now_iso()
    app_id = db.execute(
        "INSERT INTO applications(company, role, url, status, applied_at, notes, via_agent, created_at, updated_at) VALUES(?,?,?,?,?,?,0,?,?)",
        (company, (body.get("role") or "").strip(), safe_url(body.get("url")), status,
         (body.get("applied_at") or today()) if status in APPLIED else None, body.get("notes") or "", now, now))
    add_event(app_id, "Added by you")
    return app_id


def create_from_url(url: str, note: str) -> int:
    """An agent finished an application for a pasted address, so there is no posting to link to."""
    host = (urlparse(url).hostname or "Unknown company").removeprefix("www.")
    now = db.now_iso()
    app_id = db.execute("INSERT INTO applications(company, role, url, applied_at, via_agent, created_at, updated_at) VALUES(?,?,?,?,1,?,?)",
                        (host, "", url, today(), now, now))
    add_event(app_id, note)
    return app_id


def make_posting(app_id: int, description: str = "") -> int:
    """Give a job added by hand its own posting, so its resume, contacts and emails have somewhere to live."""
    a = get(app_id)
    if not a:
        raise ValueError("Job not found")
    if a["job_id"]:
        return a["job_id"]
    if not (a["role"] or "").strip():
        raise ValueError("Fill in the role first (Overview)")
    from .scrapers.base import canonical_uid
    uid = canonical_uid(a["url"], f"manual:tracker-{app_id}") if a["url"] else f"manual:tracker-{app_id}"
    now = db.now_iso()
    job = db.query_one("SELECT * FROM jobs WHERE uid=?", (uid,))
    if job and db.query_one("SELECT 1 FROM applications WHERE job_id=?", (job["id"],)):
        raise ValueError("This posting is already in your Job Tracker. Use that entry and remove this one.")
    if not job:
        # No matched keywords: it is yours, not something the scraper found, so it stays off the Postings page.
        db.execute("INSERT INTO jobs(uid, source, company, title, location, url, apply_url, terms, matched_keywords, first_seen, last_seen) "
                   "VALUES(?,'manual',?,?,'Singapore',?,?,'[]','[]',?,?)", (uid, a["company"], a["role"], a["url"], a["url"], now, now))
        job = db.query_one("SELECT * FROM jobs WHERE uid=?", (uid,))
    db.execute("UPDATE jobs SET app_status=?, notes=? WHERE id=?",
               (a["status"], "\n\n".join(filter(None, (job["notes"], a["notes"]))), job["id"]))
    if description.strip():
        set_description(job["id"], description)
    db.execute("UPDATE applications SET job_id=?, notes='', updated_at=? WHERE id=?", (job["id"], now, app_id))
    return job["id"]


def set_description(job_id: int, text: str) -> None:
    """A description you pasted. Later scrapes leave it alone."""
    text = re.sub(r"\r\n?", "\n", text or "").strip()[:30000]
    db.execute("UPDATE jobs SET description=?, description_by_you=? WHERE id=?", (text, int(bool(text)), job_id))


def safe_url(url: str | None) -> str:
    """Only web addresses: these are shown as links."""
    url = (url or "").strip()
    if url and not url.lower().startswith(("http://", "https://")):
        raise ValueError("The link must start with http:// or https://")
    return url


# For a linked posting, the status and notes live with the posting. The newest agent run says whether one is working on it.
_SELECT = ("SELECT a.id, a.job_id, a.company, a.role, a.url, a.applied_at, a.via_agent, a.next_step, a.next_step_date, "
           "a.created_at, a.updated_at, COALESCE(j.app_status, a.status) AS status, COALESCE(j.notes, a.notes) AS notes, j.source AS job_source, "
           "j.deadline, j.period_start, j.period_end, j.period_estimated, "
           "(SELECT COUNT(*) FROM documents d WHERE d.job_id=a.job_id AND d.kind='resume') AS resumes, "
           "(SELECT COUNT(*) FROM documents d WHERE d.job_id=a.job_id AND d.kind='cover_letter') AS cover_letters, "
           "(SELECT COUNT(*) FROM emails e WHERE e.job_id=a.job_id AND e.status='sent') AS emails_sent, "
           "(SELECT COUNT(*) FROM emails e WHERE e.job_id=a.job_id AND e.status<>'sent') AS email_drafts, "
           "(SELECT MAX(id) FROM agent_runs r WHERE r.job_id=a.job_id) AS run_id, "
           "(SELECT status FROM agent_runs r WHERE r.job_id=a.job_id ORDER BY id DESC LIMIT 1) AS run_status "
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
            _record(app_id, a["status"], new_status)
    if "url" in body:
        body = {**body, "url": safe_url(body["url"])}
    if a["job_id"] and "notes" in body:
        body = dict(body)
        db.execute("UPDATE jobs SET notes=? WHERE id=?", ((body.pop("notes") or "").strip(), a["job_id"]))
    if "company" in body and not (body["company"] or "").strip():
        raise ValueError("Enter the company name")
    for k in ("company", "role", "url", "applied_at", "next_step", "next_step_date", "notes"):
        if k in body:
            db.execute(f"UPDATE applications SET {k}=? WHERE id=?", ((body[k] or "").strip() or ("" if k in ("role", "url", "notes") else None), app_id))
    db.execute("UPDATE applications SET updated_at=? WHERE id=?", (db.now_iso(), app_id))


def delete(app_id: int) -> None:
    """Remove from the tracker. A linked posting goes back to 'new' and keeps its notes, documents and emails;
    nothing is deleted from your Gmail."""
    a = get(app_id)
    if not a:
        return
    if a["job_id"]:
        db.execute("UPDATE jobs SET app_status='new' WHERE id=?", (a["job_id"],))
    # Keep the record of which emails were seen, or the next check would bring them back as new.
    db.execute("UPDATE mail_messages SET application_id=NULL, seen=1 WHERE application_id=?", (app_id,))
    db.execute("DELETE FROM application_events WHERE application_id=?", (app_id,))
    db.execute("DELETE FROM applications WHERE id=?", (app_id,))
