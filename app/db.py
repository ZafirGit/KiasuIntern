"""SQLite storage. One short-lived connection per call keeps it safe across the
web server, the scheduler thread and the browser-agent thread."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterable

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT UNIQUE NOT NULL,          -- source:external_id
    source TEXT NOT NULL,
    board TEXT,                         -- e.g. greenhouse:stripe (used to detect closed postings)
    external_id TEXT,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT,
    url TEXT,
    apply_url TEXT,
    description TEXT,
    category TEXT,
    terms TEXT,                         -- JSON list, e.g. ["Summer 2027"] (only used to estimate dates)
    period_start TEXT,                  -- internship start date (ISO)
    period_end TEXT,                    -- internship end date (ISO)
    period_estimated INTEGER DEFAULT 0, -- 1 = converted from a season, not stated in the posting
    period_basis TEXT,                  -- the text the dates came from
    posted_at TEXT,                     -- ISO datetime (UTC) when the source gives a time, else ISO date
    deadline TEXT,                      -- ISO date if known
    source_active INTEGER DEFAULT 1,    -- source says it is open
    matched_keywords TEXT,              -- JSON list
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    is_intern INTEGER DEFAULT 0,        -- 1 = the source labels it an internship (the title may not)
    description_by_you INTEGER DEFAULT 0, -- 1 = you pasted the description; scrapes leave it alone
    app_status TEXT DEFAULT 'new',      -- new/saved (shown as "To apply")/applying/applied/assessment/interview/offer/rejected/withdrawn/ignored
    notes TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_jobs_posted ON jobs(posted_at);
CREATE INDEX IF NOT EXISTS idx_jobs_company ON jobs(company);

CREATE TABLE IF NOT EXISTS scrape_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    trigger TEXT,
    status TEXT,
    summary TEXT                        -- JSON: per-source counts and errors
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER,
    kind TEXT NOT NULL,                 -- resume / cover_letter
    title TEXT,
    content TEXT NOT NULL,              -- markdown
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Jobs, projects and other things you have done that are not in the master resume.
CREATE TABLE IF NOT EXISTS experience_bank (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,                 -- job / project (may be swapped into a resume) / other (cover letters only)
    title TEXT NOT NULL,
    organisation TEXT DEFAULT '',
    location TEXT DEFAULT '',
    dates TEXT DEFAULT '',              -- as you would write them on the resume
    details TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER,
    start_url TEXT,
    status TEXT NOT NULL,               -- queued/running/waiting_input/waiting_user/ready_to_submit/submitted/done/failed/cancelled
    current_url TEXT,
    ats TEXT,
    message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    ts TEXT NOT NULL,
    level TEXT,
    message TEXT,
    screenshot TEXT
);

-- Recruiter / HR contacts found for a posting (only from public sources, each with where it came from).
CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER,
    company TEXT,
    name TEXT,
    title TEXT,
    email TEXT,
    linkedin_url TEXT,
    source_kind TEXT,                   -- posting / company_site / web_search / manual / email_pattern_guess
    source_url TEXT,
    confidence TEXT,                    -- high / medium / low
    notes TEXT,
    created_at TEXT NOT NULL
);

-- Outreach emails. Nothing is ever sent unless you press Send on a draft.
CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER,
    contact_id INTEGER,
    to_email TEXT,
    to_name TEXT,
    subject TEXT,
    body TEXT,
    attach_resume INTEGER DEFAULT 0,
    status TEXT DEFAULT 'draft',        -- draft / sent / failed / opened_in_mail_app
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    sent_at TEXT
);

-- The job tracker. For a posting in this app (job_id set) the status and notes live in jobs.app_status and jobs.notes,
-- so the Postings page and the tracker can never disagree; `status` and `notes` are used for jobs added by hand.
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER UNIQUE,
    company TEXT NOT NULL,
    role TEXT,
    url TEXT,
    status TEXT DEFAULT 'applied',
    applied_at TEXT,                    -- ISO date (Singapore); empty until you have applied
    via_agent INTEGER DEFAULT 0,        -- 1 = an agent filled in the application
    next_step TEXT,
    next_step_date TEXT,                -- ISO date
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS application_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL,
    ts TEXT NOT NULL,
    message TEXT NOT NULL
);

-- Replies found in your Gmail. Only the sender, subject and Gmail's short preview are kept, never the full email.
CREATE TABLE IF NOT EXISTS mail_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gmail_id TEXT UNIQUE NOT NULL,
    thread_id TEXT,
    application_id INTEGER,             -- NULL = looks like an application you haven't added yet
    from_name TEXT,
    from_email TEXT,
    subject TEXT,
    snippet TEXT,
    category TEXT,                      -- received / assessment / interview / offer / rejected / reply
    received_at TEXT,
    seen INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

-- Questions the agent needs the user to answer. Sensitive answers are NEVER stored here:
-- only the question. The answer is handed to the agent in memory.
CREATE TABLE IF NOT EXISTS input_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    field_key TEXT NOT NULL,
    label TEXT NOT NULL,
    field_type TEXT,
    options TEXT,                       -- JSON list
    reason TEXT,                        -- sensitive / unknown / login / captcha
    sensitive INTEGER DEFAULT 0,
    status TEXT DEFAULT 'pending',      -- pending/answered/skipped
    created_at TEXT NOT NULL
);

-- Opt-in job boards (LinkedIn / Indeed / JobStreet): the last run of each board, for the dashboard.
CREATE TABLE IF NOT EXISTS source_status (
    source TEXT PRIMARY KEY,            -- linkedin_search / indeed_search / jobstreet_search / email_alerts
    status TEXT,                        -- running / ok / blocked / failed / not_installed
    message TEXT,
    counts TEXT,                        -- JSON: {search term: jobs found (or {"found", "total"})}
    last_run TEXT,                      -- when it last started (UTC); limits how often it runs
    last_ok TEXT
);

-- What happened the last time each company's career site was read (Settings -> Company coverage).
CREATE TABLE IF NOT EXISTS board_status (
    board TEXT PRIMARY KEY,             -- same as jobs.board, e.g. greenhouse:stripe
    status TEXT,                        -- ok / failed / waiting (not reached yet, goes first next time)
    message TEXT,
    jobs INTEGER,                       -- postings read
    singapore INTEGER,                  -- of those, in your locations
    matched INTEGER,                    -- of those, matching your keywords
    last_checked TEXT,
    last_ok TEXT
);

-- Companies you could add to the career sites to check. Nothing is added until you approve it.
CREATE TABLE IF NOT EXISTS company_suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    core TEXT UNIQUE NOT NULL,          -- the name without "Pte Ltd" etc., so a company is suggested once
    name TEXT NOT NULL,
    ats TEXT,                           -- greenhouse / lever / ... ; NULL if the app can't read its site
    slug TEXT,
    careers_url TEXT,
    interns INTEGER DEFAULT 0,          -- Singapore internships in your roles when it was checked
    roles INTEGER DEFAULT 0,            -- Singapore openings in your roles, internships included
    example TEXT,
    status TEXT NOT NULL,               -- suggested / added / dismissed / manual (check it yourself) / none (nothing useful found)
    checked_at TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def tx():
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


MIGRATIONS = {
    "jobs": {"period_start": "TEXT", "period_end": "TEXT", "period_estimated": "INTEGER DEFAULT 0",
             "period_basis": "TEXT", "board": "TEXT", "is_intern": "INTEGER DEFAULT 0", "description_by_you": "INTEGER DEFAULT 0"},
    "applications": {"via_agent": "INTEGER DEFAULT 0"},
}


def init_db() -> None:
    with tx() as c:
        c.executescript(SCHEMA)
        for table, cols in MIGRATIONS.items():
            have = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
            for col, typ in cols.items():
                if col not in have:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")


def query(sql: str, params: Iterable[Any] = ()) -> list[dict]:
    with tx() as c:
        return [dict(r) for r in c.execute(sql, tuple(params)).fetchall()]


def query_one(sql: str, params: Iterable[Any] = ()) -> dict | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: Iterable[Any] = ()) -> int:
    with tx() as c:
        cur = c.execute(sql, tuple(params))
        return cur.lastrowid


def jloads(s: str | None, default=None):
    if not s:
        return default
    try:
        return json.loads(s)
    except Exception:
        return default
