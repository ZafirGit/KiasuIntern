"""Runs all enabled sources, keeps the postings that match your keywords and stores them."""
from __future__ import annotations

import json
import re
import threading
import traceback
from datetime import date, datetime, timedelta

from .. import db
from ..matching import detect_terms, internship_period, location_allowed, match_keywords
from ..settings import get_companies, get_settings
from .base import Posting
from . import coverage, discover
from .sources import SCRAPERS

_lock = threading.Lock()
_state = {"running": False, "log": [], "run_id": None}


def state() -> dict:
    return {"running": _state["running"], "log": _state["log"][-80:], "run_id": _state["run_id"]}


def _log(msg: str) -> None:
    _state["log"].append(msg)
    print(f"[scrape] {msg}", flush=True)


def _upsert(p: Posting, matched: list[str]) -> bool:
    """Insert or merge a posting. Returns True if it is new."""
    now = db.now_iso()
    terms = list(dict.fromkeys(p.terms + detect_terms(p.title)))
    existing = db.query_one("SELECT * FROM jobs WHERE uid=?", (p.uid,))
    if not existing:
        if not p.description and p.url:
            p.description = fetch_description_api(p.url)
        if not terms and p.description:
            terms = detect_terms(p.description[:3000])
        per = internship_period(p.title, p.description, terms) or {}
        db.execute(
            """INSERT INTO jobs(uid, source, board, external_id, company, title, location, url, apply_url,
                   description, category, terms, period_start, period_end, period_estimated, period_basis,
                   posted_at, deadline, source_active, matched_keywords, is_intern, first_seen, last_seen)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (p.uid, p.source, p.board, p.external_id, p.company, p.title, p.location, p.url, p.apply_url,
             p.description, p.category, json.dumps(terms), per.get("start"), per.get("end"),
             int(bool(per.get("estimated"))), per.get("basis"), p.posted_at, p.deadline, int(p.active),
             json.dumps(matched), int(p.is_intern), now, now))
        return True
    old_terms = db.jloads(existing["terms"], [])
    merged_terms = list(dict.fromkeys(old_terms + terms))
    # Prefer a timestamp with a time of day over a bare date, unless the posting was re-posted on a later day.
    if p.posted_at and existing.get("posted_at") and "T" in existing["posted_at"] and "T" not in p.posted_at \
            and p.posted_at <= _sg_day(existing["posted_at"]):
        p.posted_at = existing["posted_at"]
    db.execute(
        """UPDATE jobs SET
              board=COALESCE(board, ?), company=COALESCE(NULLIF(?, ''), company),
              title=?, location=COALESCE(NULLIF(?, ''), location), url=COALESCE(NULLIF(?, ''), url),
              apply_url=COALESCE(NULLIF(?, ''), apply_url),
              description=CASE WHEN description_by_you=1 THEN description ELSE COALESCE(NULLIF(?, ''), description) END,
              category=COALESCE(NULLIF(?, ''), category), terms=?, posted_at=COALESCE(?, posted_at),
              deadline=COALESCE(?, deadline), source_active=?, matched_keywords=?, is_intern=?, last_seen=?
           WHERE uid=?""",
        (p.board, p.company, p.title, p.location, p.url, p.apply_url, p.description, p.category,
         json.dumps(merged_terms), p.posted_at, p.deadline, int(p.active), json.dumps(matched), int(p.is_intern), now, p.uid))
    refresh_period(p.uid)
    return False


def _sg_day(ts: str) -> str:
    return (datetime.fromisoformat(ts) + timedelta(hours=8)).date().isoformat()


def _duplicate(p: Posting) -> bool:
    """A posting (from an alert email or a job board) we already have from another source: same company + title."""
    def key(s: str) -> str:
        return re.sub(r"\b(pte|ltd|private|limited|singapore)\b|[^a-z0-9]", "", (s or "").lower())
    return any(key(r["company"]) == key(p.company) for r in db.query(
        "SELECT company FROM jobs WHERE uid<>? AND source_active=1 AND title=? COLLATE NOCASE", (p.uid, p.title)))


def refresh_period(uid: str) -> None:
    """Work out the internship dates again from the stored text. Dates you set by hand are never touched."""
    j = db.query_one("SELECT id, title, description, terms, period_basis FROM jobs WHERE uid=?", (uid,))
    if not j or j["period_basis"] == "set by you":
        return
    per = internship_period(j["title"], j.get("description") or "", db.jloads(j["terms"], [])) or {}
    db.execute("UPDATE jobs SET period_start=?, period_end=?, period_estimated=?, period_basis=? WHERE id=?",
               (per.get("start"), per.get("end"), int(bool(per.get("estimated"))), per.get("basis"), j["id"]))


def fetch_description_api(url: str) -> str:
    """Description via the ATS's public API only (fast, no browser). Empty if unknown."""
    try:
        from ..documents import description_from_api
        return description_from_api(url)
    except Exception:  # noqa: BLE001
        return ""


BOARD_SOURCES = ("indeed_search", "linkedin_search", "jobstreet_web")  # opt-in job boards: also checked for company + title duplicates


def run_scrape(trigger: str = "manual", only: list[str] | None = None) -> dict:
    if not _lock.acquire(blocking=False):
        return {"error": "A scrape is already running"}
    _state.update(running=True, log=[])
    run_id = db.execute("INSERT INTO scrape_runs(started_at, trigger, status) VALUES(?,?,?)",
                        (db.now_iso(), trigger, "running"))
    _state["run_id"] = run_id
    summary: dict = {"sources": {}, "new": 0, "matched": 0, "closed": 0}
    try:
        settings = get_settings()
        enabled = settings.get("sources", {})
        boards = get_companies()
        discover.load_names()
        ctx = {"settings": settings, "boards": boards}
        kw, it, ex = settings["keywords"], settings["intern_terms"], settings["exclude_keywords"]
        locs = settings.get("locations") or []
        closed_cutoff = (date.today() - timedelta(days=int(settings.get("keep_closed_days") or 60))).isoformat()
        # Postings stored before closures were tracked for this source.
        db.execute("UPDATE jobs SET board='mycareersfuture:all' WHERE source='mycareersfuture' AND board IS NULL")

        for name in SCRAPERS:
            if not enabled.get(name) or (only and name not in only):
                continue
            src = {"fetched": 0, "matched": 0, "new": 0, "errors": [], "boards": 0}
            _log(f"{name}: starting")
            try:
                for batch in SCRAPERS[name](ctx, _log):
                    src["boards"] += 1
                    if batch.error:
                        src["errors"].append(batch.error)
                        coverage.failed(batch)
                        continue
                    src["fetched"] += len(batch.postings)
                    seen_uids, local, before = [], 0, src["matched"]
                    for p in batch.postings:
                        seen_uids.append(p.uid)
                        if not location_allowed(p.location, locs):
                            continue
                        local += 1
                        matched = match_keywords(p.title, kw, it, ex, p.is_intern)
                        if not matched or ((name == "email_alerts" or name in BOARD_SOURCES) and _duplicate(p)):
                            continue
                        if not p.active and (p.posted_at or "") < closed_cutoff and \
                                not db.query_one("SELECT 1 FROM jobs WHERE uid=?", (p.uid,)):
                            continue  # long-closed posting we never stored: skip it
                        src["matched"] += 1
                        if _upsert(p, matched):
                            src["new"] += 1
                    coverage.read(batch, local, src["matched"] - before)
                    if batch.board and batch.complete:
                        # Anything we stored from this board that is no longer listed has closed.
                        rows = db.query("SELECT uid FROM jobs WHERE board=? AND source_active=1", (batch.board,))
                        gone = [r["uid"] for r in rows if r["uid"] not in set(seen_uids)]
                        for uid in gone:
                            db.execute("UPDATE jobs SET source_active=0 WHERE uid=?", (uid,))
                        summary["closed"] += len(gone)
                    if src["boards"] % 25 == 0 and batch.board:
                        _log(f"{name}: {src['boards']} boards checked, {src['matched']} matches so far")
            except Exception as e:  # noqa: BLE001
                src["errors"].append(f"crashed: {e}")
                traceback.print_exc()
            _log(f"{name}: fetched {src['fetched']}, matched {src['matched']}, new {src['new']}, "
                 f"errors {len(src['errors'])}")
            src["errors"] = src["errors"][:40]
            summary["sources"][name] = src
            summary["new"] += src["new"]
            summary["matched"] += src["matched"]
        status = "ok"
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        summary["fatal"] = str(e)
        status = "failed"
    finally:
        db.execute("UPDATE scrape_runs SET finished_at=?, status=?, summary=? WHERE id=?",
                   (db.now_iso(), locals().get("status", "failed"), json.dumps(summary), run_id))
        _state["running"] = False
        _lock.release()
    _log(f"done: {summary['new']} new postings, {summary['matched']} matching, {summary['closed']} closed")
    return summary


def run_scrape_async(trigger: str = "manual", only: list[str] | None = None) -> bool:
    if _state["running"]:
        return False
    threading.Thread(target=run_scrape, args=(trigger, only), daemon=True).start()
    return True
