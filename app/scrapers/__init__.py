"""Runs all enabled sources, keeps the postings that match your keywords and stores them."""
from __future__ import annotations

import json
import threading
import traceback

from .. import db
from ..matching import detect_terms, internship_period, location_allowed, match_keywords
from ..settings import get_companies, get_discovered, get_settings, set_discovered
from .base import Posting, ats_from_url
from .sources import SCRAPERS, discover_companies

_lock = threading.Lock()
_state = {"running": False, "log": [], "run_id": None}


def state() -> dict:
    return {"running": _state["running"], "log": _state["log"][-80:], "run_id": _state["run_id"]}


def _log(msg: str) -> None:
    _state["log"].append(msg)
    print(f"[scrape] {msg}", flush=True)


def _upsert(p: Posting, matched: list[str], company_names: dict) -> bool:
    """Insert or merge a posting. Returns True if it is new."""
    now = db.now_iso()
    if p.board and p.board in company_names:
        p.company = company_names[p.board]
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
                   posted_at, deadline, source_active, matched_keywords, first_seen, last_seen)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (p.uid, p.source, p.board, p.external_id, p.company, p.title, p.location, p.url, p.apply_url,
             p.description, p.category, json.dumps(terms), per.get("start"), per.get("end"),
             int(bool(per.get("estimated"))), per.get("basis"), p.posted_at, p.deadline, int(p.active),
             json.dumps(matched), now, now))
        return True
    old_terms = db.jloads(existing["terms"], [])
    merged_terms = list(dict.fromkeys(old_terms + terms))
    # Prefer a timestamp with a time of day over a bare date.
    if p.posted_at and existing.get("posted_at") and "T" in existing["posted_at"] and "T" not in p.posted_at:
        p.posted_at = existing["posted_at"]
    db.execute(
        """UPDATE jobs SET
              board=COALESCE(board, ?), company=CASE WHEN source='simplify' THEN company ELSE COALESCE(NULLIF(?, ''), company) END,
              title=?, location=COALESCE(NULLIF(?, ''), location), url=COALESCE(NULLIF(?, ''), url),
              apply_url=COALESCE(NULLIF(?, ''), apply_url), description=COALESCE(NULLIF(?, ''), description),
              category=COALESCE(NULLIF(?, ''), category), terms=?, posted_at=COALESCE(?, posted_at),
              deadline=COALESCE(?, deadline), source_active=?, matched_keywords=?, last_seen=?
           WHERE uid=?""",
        (p.board, p.company, p.title, p.location, p.url, p.apply_url, p.description, p.category,
         json.dumps(merged_terms), p.posted_at, p.deadline, int(p.active), json.dumps(matched), now, p.uid))
    refresh_period(p.uid)
    return False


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


def run_scrape(trigger: str = "manual") -> dict:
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
        ctx = {"settings": settings, "boards": boards, "_simplify_postings": []}
        kw, it, ex = settings["keywords"], settings["intern_terms"], settings["exclude_keywords"]
        locs = settings.get("locations") or []
        from datetime import date, timedelta
        closed_cutoff = (date.today() - timedelta(days=int(settings.get("keep_closed_days") or 60))).isoformat()
        company_names: dict[str, str] = {}

        order = ["simplify", "greenhouse", "lever", "ashby", "smartrecruiters", "mycareersfuture"]
        for name in order:
            if not enabled.get(name):
                continue
            if name == "greenhouse" and settings.get("auto_discover_companies"):
                disc = discover_companies(ctx) if ctx["_simplify_postings"] else get_discovered()
                if ctx["_simplify_postings"]:
                    set_discovered(disc)
                for ats, slugs in disc.items():
                    base = [s.lower() for s in boards.get(ats, [])]
                    boards[ats] = boards.get(ats, []) + [s for s in slugs if s.lower() not in base]
                _log("boards to check: " + ", ".join(f"{k}={len(v)}" for k, v in boards.items()))
            src = {"fetched": 0, "matched": 0, "new": 0, "errors": [], "boards": 0}
            _log(f"{name}: starting")
            try:
                for batch in SCRAPERS[name](ctx, _log):
                    src["boards"] += 1
                    if batch.error:
                        src["errors"].append(batch.error)
                        continue
                    src["fetched"] += len(batch.postings)
                    if name == "simplify":
                        ctx["_simplify_postings"].extend(batch.postings)
                        for p in batch.postings:
                            a = ats_from_url(p.url)
                            if a and a[1]:
                                company_names.setdefault(f"{a[0]}:{a[1].lower()}", p.company)
                    seen_uids = []
                    for p in batch.postings:
                        seen_uids.append(p.uid)
                        if not location_allowed(p.location, locs):
                            continue
                        matched = match_keywords(p.title, kw, it, ex)
                        if not matched:
                            continue
                        if not p.active and (p.posted_at or "") < closed_cutoff and \
                                not db.query_one("SELECT 1 FROM jobs WHERE uid=?", (p.uid,)):
                            continue  # long-closed posting we never stored: skip it
                        src["matched"] += 1
                        if _upsert(p, matched, company_names):
                            src["new"] += 1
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


def run_scrape_async(trigger: str = "manual") -> bool:
    if _state["running"]:
        return False
    threading.Thread(target=run_scrape, args=(trigger,), daemon=True).start()
    return True
