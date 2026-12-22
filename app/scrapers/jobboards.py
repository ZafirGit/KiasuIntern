"""Opt-in job boards: LinkedIn + Indeed (through python-jobspy) and JobStreet.

CLAUDE.md rule 6: off by default, logged-out only (no credentials, cookies, proxies or CAPTCHA workarounds),
a random 3-10 s pause between requests, a low page cap, each board at most every few hours, and only
title / company / location / link / posted date / a short snippet are kept.

Each board ("linkedin_search", "indeed_search", "jobstreet_search") keeps its own status in the
source_status table, so a block on one board never stops the others or the rest of the scrape.
"""
from __future__ import annotations

import json
import random
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterator

from .. import db
from .base import Posting
from .common import Batch, Log
from .email_alerts import LINKS

DELAY = (3.0, 10.0)        # seconds between requests
SNIPPET = 500              # most characters of description kept
BLOCK_HOURS = 24           # wait this long after a board blocks us
BLOCK_RE = re.compile(r"\b(403|429|999)\b|blocked|captcha|too many requests|access denied|rate.?limit", re.I)

BOARDS = {  # board -> (label, the settings switch that turns it on)
    "indeed_search": ("Indeed", "indeed_search"),
    "linkedin_search": ("LinkedIn", "linkedin_search"),
    "jobstreet_search": ("JobStreet", "jobstreet_web"),
}
DEFAULTS = {"searches": ["software engineer intern", "data intern", "cybersecurity intern"],
            "max_pages": 2, "min_hours": 4, "hours_old": 72}


class Blocked(Exception):
    """The site refused us (403/429/999 or a CAPTCHA page). Stop this board for now."""


def pause() -> None:
    time.sleep(random.uniform(*DELAY))


def conf(settings: dict) -> dict:
    c = {**DEFAULTS, **(settings.get("job_boards") or {})}
    searches = [s.strip() for s in c.get("searches") or [] if str(s).strip()][:6]
    return {"searches": searches or DEFAULTS["searches"],
            "max_pages": max(1, min(5, int(c.get("max_pages") or 2))),
            "min_hours": max(2.0, float(c.get("min_hours") or 4)),
            "hours_old": max(24, min(24 * 30, int(c.get("hours_old") or 72)))}


# ------------------------------------------------------------------ status
def get_status(board: str) -> dict | None:
    r = db.query_one("SELECT * FROM source_status WHERE source=?", (board,))
    if r:
        r["counts"] = db.jloads(r.get("counts"), {})
    return r


def save_status(board: str, status: str, message: str = "", counts: dict | None = None, started: bool = False) -> None:
    now = db.now_iso()
    old = get_status(board) or {}
    db.execute(
        """INSERT INTO source_status(source, status, message, counts, last_run, last_ok) VALUES(?,?,?,?,?,?)
           ON CONFLICT(source) DO UPDATE SET status=excluded.status, message=excluded.message,
              counts=excluded.counts, last_run=excluded.last_run, last_ok=excluded.last_ok""",
        (board, status, message[:500], json.dumps(counts if counts is not None else old.get("counts") or {}),
         now if started else old.get("last_run"), now if status == "ok" else old.get("last_ok")))


def next_allowed(board: str, settings: dict) -> str | None:
    """When this board may run again (ISO, UTC), or None if it may run now."""
    st = get_status(board)
    if not st or not st.get("last_run") or st.get("status") in ("not_installed",):
        return None
    hours = BLOCK_HOURS if st["status"] == "blocked" else conf(settings)["min_hours"]
    nxt = datetime.fromisoformat(st["last_run"]) + timedelta(hours=hours)
    return nxt.isoformat() if nxt > datetime.now(timezone.utc) else None


def overview(settings: dict) -> list[dict]:
    on = settings.get("sources") or {}
    out = []
    for board, (label, switch) in BOARDS.items():
        st = get_status(board) or {}
        out.append({"board": board, "label": label, "source": switch, "enabled": bool(on.get(switch)),
                    "status": st.get("status") or "never", "message": st.get("message") or "",
                    "last_run": st.get("last_run"), "last_ok": st.get("last_ok"), "counts": st.get("counts") or {},
                    "next_allowed": next_allowed(board, settings)})
    return out


# ------------------------------------------------------------------ shared helpers
def snippet(text: str) -> str:
    t = re.sub(r"\s+", " ", re.sub(r"[#*_`>|\\]+", " ", text or "")).strip()
    return t if len(t) <= SNIPPET else t[:SNIPPET - 1].rstrip() + "…"


def job_key(url: str) -> tuple[str, str] | None:
    """('linkedin', '4012345678') from a job link, the same ids the job-alert emails use (so they merge)."""
    for site in ("linkedin", "indeed", "jobstreet"):
        m = LINKS[site][0].search(url or "")
        if m:
            return site, m.group(1)
    return None


def make_posting(url: str, title: str, company: str, location: str, posted_at: str | None, text: str) -> Posting | None:
    key = job_key(url)
    if not key or not (title or "").strip():
        return None
    site, jid = key
    link = LINKS[site][1].format(jid)
    return Posting(uid=f"{site}:{jid}", source=f"{site}_search", external_id=jid, company=(company or "").strip()[:120],
                   title=title.strip()[:200], url=link, apply_url=link,
                   location=(location or "Singapore").strip()[:120], posted_at=posted_at, description=snippet(text))


Work = Callable[[list, dict], None]  # fills (postings, counts); may raise Blocked


def run_board(board: str, settings: dict, log: Log, work: Work, force: bool = False) -> Iterator[Batch]:
    """Runs one board with the shared rules. Never raises: a block or error is logged and stored as its status."""
    nxt = None if force else next_allowed(board, settings)
    if nxt:
        sg = datetime.fromisoformat(nxt).astimezone(timezone(timedelta(hours=8)))
        log(f"{board}: skipped, next run allowed after {sg.day} {sg:%b %Y}, {sg.hour % 12 or 12}:{sg:%M} {sg:%p}".replace("AM", "am").replace("PM", "pm") + " SGT")
        return
    save_status(board, "running", "Running…", started=True)
    postings: list[Posting] = []
    counts: dict = {}
    error = None
    try:
        work(postings, counts)
        status, msg = "ok", f"{len(postings)} postings found"
    except Blocked as e:
        status, msg = "blocked", f"Blocked by the site ({e}). Skipped for {BLOCK_HOURS} h."
        error = f"blocked: {e}"
    except ImportError as e:
        status, msg = "not_installed", f"Not installed ({e}). Run: .venv\\Scripts\\pip install -r requirements.txt"
        error = msg
    except Exception as e:  # noqa: BLE001
        status, msg = "failed", f"Failed: {str(e)[:300]}"
        error = msg
    save_status(board, status, msg, counts)
    log(f"{board}: {msg}")
    if postings:
        yield Batch(source=board, board=None, postings=postings, complete=False)
    if error:
        yield Batch(source=board, board=None, error=error)


# ------------------------------------------------------------------ LinkedIn + Indeed (python-jobspy)
def _jobspy_location(loc) -> str:
    if isinstance(loc, dict):
        parts = []
        for k in ("city", "state", "country"):
            v = loc.get(k)
            v = getattr(v, "value", v)
            if isinstance(v, (tuple, list)):
                v = v[0] if v else ""
            if v and str(v).strip().lower() not in [p.lower() for p in parts]:
                parts.append(str(v).strip().title() if k == "country" else str(v).strip())
        return ", ".join(parts)
    return str(loc or "")


def _date(v) -> str | None:
    if v is None or (isinstance(v, float) and v != v):  # NaN / NaT
        return None
    try:
        s = v.isoformat()
    except Exception:  # noqa: BLE001
        s = str(v)
    return s[:10] if re.match(r"\d{4}-\d{2}-\d{2}", s or "") else None


def posting_from_jobspy(row: dict) -> Posting | None:
    """One row of JobSpy's results -> a Posting with only the fields we keep."""
    return make_posting(row.get("job_url") or "", row.get("title") or "", row.get("company") or "",
                        _jobspy_location(row.get("location")), _date(row.get("date_posted")),
                        row.get("description") or "")


def jobspy_work(site: str, settings: dict, log: Log) -> Work:
    def work(postings: list, counts: dict) -> None:
        from jobspy import scrape_jobs  # ImportError -> "not installed"
        try:  # LinkedIn pages: JobSpy's own pause, set to our 3-10 s
            from jobspy.linkedin import LinkedIn
            LinkedIn.delay = DELAY
        except Exception:  # noqa: BLE001
            pass
        c = conf(settings)
        per_page = 10 if site == "linkedin" else 25
        seen = set()
        for i, term in enumerate(c["searches"]):
            if i:
                pause()
            df = scrape_jobs(site_name=[site], search_term=term, location="Singapore", country_indeed="Singapore",
                             results_wanted=c["max_pages"] * per_page, hours_old=c["hours_old"],
                             fetch_description=False, description_format="markdown", verbose=0)
            rows = df.to_dict("records")
            counts[term] = len(rows)
            for r in rows:
                p = posting_from_jobspy(r)
                if p and p.uid not in seen:
                    seen.add(p.uid)
                    postings.append(p)
            err = (df.attrs.get("errors") or {}).get(site)
            if err:
                if BLOCK_RE.search(err):
                    raise Blocked(f"{site}: {err}")
                log(f"{site}_search: '{term}': {err}")
    return work


def scrape_indeed(ctx: dict, log: Log, force: bool = False) -> Iterator[Batch]:
    yield from run_board("indeed_search", ctx["settings"], log, jobspy_work("indeed", ctx["settings"], log), force)


def scrape_linkedin(ctx: dict, log: Log, force: bool = False) -> Iterator[Batch]:
    yield from run_board("linkedin_search", ctx["settings"], log, jobspy_work("linkedin", ctx["settings"], log), force)
