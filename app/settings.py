"""User-editable settings, stored as JSON in the settings table."""
from __future__ import annotations

import copy
import json
from datetime import date

from . import db

_this_year = date.today().year

DEFAULTS: dict = {
    # ---- What to look for -------------------------------------------------
    "keywords": [
        "software engineer intern",
        "software engineering intern",
        "software developer intern",
        "backend engineer intern",
        "frontend engineer intern",
        "full stack intern",
        "data engineer intern",
        "data engineering intern",
        "data science intern",
        "data analyst intern",
        "machine learning intern",
        "ai engineer intern",
        "product manager intern",
        "product management intern",
        "associate product manager intern",
        "technical program manager intern",
        "business analyst intern",
        "business intelligence intern",
        "strategy and operations intern",
        "business development intern",
        "strategy intern",
        "operations intern",
        "growth intern",
        "product marketing intern",
        "ux designer intern",
        "quantitative developer intern",
        "solutions engineer intern",
        "cloud engineer intern",
        "devops intern",
        "security engineer intern",
    ],
    # Words that mean "this is an internship". A title must contain one of these.
    "intern_terms": ["intern", "internship", "co-op", "coop", "industrial attachment", "placement", "trainee", "summer analyst"],
    # Titles containing any of these are dropped.
    "exclude_keywords": ["senior", "staff", "principal", "director", "mechanical", "electrical engineer",
                          "civil", "nurse", "pharmacist", "phd"],
    # Only postings whose location mentions one of these are kept (Singapore only by default).
    "locations": ["Singapore"],

    # ---- Timeframe ---------------------------------------------------------
    "posted_within_days": 45,
    # Closed postings older than this are not imported at all (keeps the list readable).
    "keep_closed_days": 60,
    # Internship start window you are targeting (inclusive). Postings whose term starts
    # outside this window are highlighted as "out of timeframe".
    "start_window_from": f"{_this_year + 1}-05-01",
    "start_window_to": f"{_this_year + 1}-08-31",

    # ---- Sources -----------------------------------------------------------
    "sources": {
        # Singapore job portals
        "mycareersfuture": True,
        "internsg": True,
        "careersgov": True,
        "gradsingapore": True,
        "email_alerts": True,       # LinkedIn / Indeed / JobStreet alert emails (needs Gmail connected)
        # Companies' own career sites
        "greenhouse": True,
        "lever": True,
        "ashby": True,
        "smartrecruiters": True,
        "workday": True,
        "successfactors": True,
        "workable": True,
        "amazon": True,
        # Job boards, opt-in (CLAUDE.md rule 6): logged-out, slow, at most every few hours
        "indeed_search": False,     # Indeed search results through python-jobspy
        "linkedin_search": False,   # LinkedIn search results through python-jobspy (blocks after a few requests)
        "jobstreet_web": False,     # JobStreet search results (has always been blocked)
    },
    "job_boards": {
        "searches": ["software engineer intern", "data intern", "cybersecurity intern"],
        "max_pages": 2,             # per search, at most 5
        "min_hours": 4,             # each board runs at most this often
        "hours_old": 72,            # only postings from the last 3 days
    },

    # ---- Schedule ----------------------------------------------------------
    "daily_scrape_enabled": True,
    "daily_scrape_time": "07:30",   # local time on your laptop

    # ---- Replies to your applications (Gmail) -------------------------------
    "gmail_check_minutes": 10,
    "notify_desktop": True,         # Windows notification when a company replies

    # ---- AI ---------------------------------------------------------------
    "model": "claude-opus-5-5",

    # ---- Agents ------------------------------------------------------------
    "auto_submit": False,           # if False the agent stops before the final Submit for your review
    "headless": False,              # show the browser window so you can watch / take over
    "browser_channel": "",          # "", "msedge" or "chrome"; "" = Playwright's bundled Chromium
    "use_ai_for_unknown_fields": True,
    # Field categories the agent will NEVER fill itself; it asks you each time.
    "sensitive_categories": {
        "address": True,
        "government_id": True,      # NRIC / FIN / passport / SSN / national ID
        "date_of_birth": True,
        "demographics": True,       # gender, race, ethnicity, religion, veteran, disability
        "financial": True,          # bank, credit card, salary history
        "credentials": True,        # passwords, security questions
        "salary_expectation": True,
        "work_authorization": False,  # set True if you want to answer visa questions yourself every time
    },
}

# Non-sensitive profile the agents can use freely. Sensitive values are never stored.
PROFILE_DEFAULTS: dict = {
    "first_name": "", "last_name": "", "preferred_name": "", "email": "", "phone": "",
    "city": "Singapore", "country": "Singapore",
    "linkedin": "", "github": "", "portfolio": "",
    "school": "", "degree": "", "major": "", "graduation_date": "", "gpa": "",
    "current_year_of_study": "",
    "work_authorization_note": "",
    "earliest_start_date": "", "internship_duration": "",
    "how_did_you_hear": "Company careers page",
    "extra_answers": "",  # free text: anything else agents may use, e.g. "Willing to relocate: Yes"
    "master_resume_text": "",
    "master_resume_file": "",
}


def _get(key: str, defaults: dict) -> dict:
    row = db.query_one("SELECT value FROM settings WHERE key=?", (key,))
    data = copy.deepcopy(defaults)
    if row:
        stored = db.jloads(row["value"], {})
        if isinstance(stored.get("sources"), dict):  # leave out sources that no longer exist
            stored["sources"] = {k: v for k, v in stored["sources"].items() if k in defaults["sources"]}
        for k, v in stored.items():
            if isinstance(v, dict) and isinstance(data.get(k), dict):
                data[k].update(v)
            else:
                data[k] = v
    return data


def _put(key: str, value: dict) -> None:
    db.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)),
    )


def upgrade() -> None:
    """Once: LinkedIn and Indeed used to share the "jobspy" switch. Indeed keeps its setting. LinkedIn and JobStreet
    are switched off because they block the app (owner's choice, 22 Dec 2026); they can be turned on again."""
    if db.query_one("SELECT 1 FROM settings WHERE key='board_switches'"):
        return
    row = db.query_one("SELECT value FROM settings WHERE key='settings'")
    stored = db.jloads(row["value"], {}) if row else {}
    if isinstance(stored.get("sources"), dict):
        src = stored["sources"]
        src["indeed_search"] = bool(src.pop("jobspy", src.get("indeed_search")))
        src["linkedin_search"] = src["jobstreet_web"] = False
        _put("settings", stored)
    _put("board_switches", {"done": True})


def get_settings() -> dict:
    return _get("settings", DEFAULTS)


def update_settings(patch: dict) -> dict:
    s = get_settings()
    for k, v in patch.items():
        if k in DEFAULTS:
            s[k] = v
    _put("settings", s)
    return s


def get_profile() -> dict:
    return {k: v for k, v in _get("profile", PROFILE_DEFAULTS).items() if k in PROFILE_DEFAULTS}


def update_profile(patch: dict) -> dict:
    p = get_profile()
    for k, v in patch.items():
        if k in PROFILE_DEFAULTS:
            p[k] = v
    _put("profile", p)
    return p


def get_companies() -> dict:
    """ATS company slugs to poll: {"greenhouse": [...], "lever": [...], ...}."""
    from .scrapers.companies import SEED_COMPANIES
    row = db.query_one("SELECT value FROM settings WHERE key='companies'")
    stored = db.jloads(row["value"], {}) if row else {}
    return {k: stored[k] if k in stored else list(v) for k, v in SEED_COMPANIES.items()}


def set_companies(companies: dict) -> None:
    clean = {k: sorted({s.strip() for s in v if s and s.strip()}) for k, v in companies.items()}
    _put("companies", clean)
