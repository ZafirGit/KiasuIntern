"""FastAPI app: web UI + JSON API + daily scheduler."""
from __future__ import annotations

import json
import os
import re
import shutil
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import applications, contacts, db, documents, gmail, letter_style, llm, notify, outreach, scrapers
from .agent import runner
from .config import ROOT, SCREENSHOT_DIR, UPLOAD_DIR
from .matching import internship_period, location_allowed, match_keywords, posting_status
from .scrapers.companies import CHECK_YOURSELF
from .settings import (DEFAULTS, get_companies, get_profile, get_settings, set_companies, update_profile,
                       update_settings, upgrade)

scheduler = BackgroundScheduler()


def schedule_daily() -> None:
    s = get_settings()
    if scheduler.get_job("daily_scrape"):
        scheduler.remove_job("daily_scrape")
    if not s.get("daily_scrape_enabled"):
        return
    try:
        hh, mm = [int(x) for x in str(s.get("daily_scrape_time", "07:30")).split(":")[:2]]
    except ValueError:
        hh, mm = 7, 30
    scheduler.add_job(lambda: scrapers.run_scrape("daily"), CronTrigger(hour=hh, minute=mm),
                      id="daily_scrape", misfire_grace_time=6 * 3600, coalesce=True)


def schedule_gmail() -> None:
    """Look for replies every few minutes while the app is running (does nothing until Gmail is connected)."""
    try:
        every = max(2, int(get_settings().get("gmail_check_minutes") or 10))
    except (TypeError, ValueError):
        every = 10
    scheduler.add_job(gmail.check_mail, "interval", minutes=every, id="gmail", replace_existing=True,
                      next_run_time=datetime.now() + timedelta(seconds=15), coalesce=True, max_instances=1)


def _catch_up() -> None:
    """If the laptop was off at scrape time, scrape shortly after the app starts."""
    s = get_settings()
    if not s.get("daily_scrape_enabled"):
        return
    last = db.query_one("SELECT started_at FROM scrape_runs WHERE status='ok' ORDER BY id DESC LIMIT 1")
    if last:
        t = datetime.fromisoformat(last["started_at"])
        if datetime.now(timezone.utc) - t < timedelta(hours=20):
            return
    scheduler.add_job(lambda: scrapers.run_scrape("catch-up"), "date",
                      run_date=datetime.now() + timedelta(seconds=20), id="catch_up", replace_existing=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    upgrade()
    scrapers.discover.seed()
    runner.recover_stale_runs()
    applications.backfill()
    rematch()  # applies current keyword/location rules to postings stored by older versions
    for j in db.query("SELECT uid FROM jobs WHERE period_start IS NULL AND (period_basis IS NULL)"):
        scrapers.refresh_period(j["uid"])
    scheduler.start()
    schedule_daily()
    schedule_gmail()
    _catch_up()
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="KiasuIntern", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(ROOT / "static")), name="static")
# A fake job posting + application form to try the agent safely: send an agent to
# http://127.0.0.1:8765/demo/posting.html
app.mount("/demo", StaticFiles(directory=str(ROOT / "tests" / "mock_site"), html=True), name="demo")
templates = Jinja2Templates(directory=str(ROOT / "templates"))
# Added to script and style links, so the browser never pairs a new page with an old, cached script.
templates.env.globals["assets"] = str(int(max(p.stat().st_mtime for p in (ROOT / "static").iterdir())))


@app.exception_handler(gmail.GmailError)
async def gmail_error(_req: Request, exc: gmail.GmailError):
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.exception_handler(llm.LLMError)
async def llm_error(_req: Request, exc: llm.LLMError):
    return JSONResponse({"error": str(exc)}, status_code=400)


# ------------------------------------------------------------------- pages
def _page(request: Request, name: str, **ctx):
    ctx.setdefault("active", name.split(".")[0])
    return templates.TemplateResponse(request, name, ctx)


@app.get("/", response_class=HTMLResponse)
def page_jobs(request: Request):
    return _page(request, "jobs.html", settings=get_settings(), statuses=applications.JOB_STATUSES)


@app.get("/job/{job_id}", response_class=HTMLResponse)
def page_job(request: Request, job_id: int):
    job = db.query_one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise HTTPException(404)
    return _page(request, "job.html", job_id=job_id, active="jobs", statuses=applications.JOB_STATUSES)


@app.get("/tracker", response_class=HTMLResponse)
def page_tracker(request: Request):
    return _page(request, "tracker.html", statuses=applications.TRACKED)


@app.get("/tracker/{app_id}", response_class=HTMLResponse)
def page_tracked_job(request: Request, app_id: int):
    if not applications.get(app_id):
        return RedirectResponse("/tracker")
    return _page(request, "tracked_job.html", app_id=app_id, active="tracker", statuses=applications.TRACKED)


@app.get("/applications")
def page_applications(request: Request):
    """The old address of the Job Tracker (bookmarks and earlier notifications)."""
    return RedirectResponse("/tracker")


@app.get("/agents", response_class=HTMLResponse)
def page_agents(request: Request):
    return _page(request, "agents.html")


@app.get("/profile", response_class=HTMLResponse)
def page_profile(request: Request):
    return _page(request, "profile.html")


@app.get("/profile/letter-style", response_class=HTMLResponse)
def page_letter_style(request: Request):
    return _page(request, "letter_style.html", active="profile")


@app.get("/contacts", response_class=HTMLResponse)
def page_contacts(request: Request):
    return _page(request, "contacts.html")


@app.get("/emails", response_class=HTMLResponse)
def page_emails(request: Request):
    return _page(request, "emails.html")


@app.get("/settings", response_class=HTMLResponse)
def page_settings(request: Request):
    return _page(request, "settings.html")


@app.get("/screenshots/{name}")
def screenshot(name: str):
    p = SCREENSHOT_DIR / Path(name).name
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p)


# -------------------------------------------------------------------- jobs
def _decorate(job: dict, s: dict) -> dict:
    job["terms_list"] = db.jloads(job.get("terms"), [])
    job["matched"] = db.jloads(job.get("matched_keywords"), [])
    st, reasons = posting_status(job, s)
    job["status"], job["status_reasons"] = st, reasons
    job.pop("description", None)
    # Agents never open LinkedIn, Indeed and similar boards: you apply to those yourself.
    job["agent_ok"] = bool(job.get("apply_url") or job.get("url")) and not documents.no_automation(job.get("apply_url") or job["url"])
    return job


def _tracked_ids() -> dict[int, int]:
    """Posting id -> tracker id, for postings that are in the tracker."""
    marks = ",".join("?" * len(applications.TRACKED))
    return {r["job_id"]: r["id"] for r in db.query(
        f"SELECT a.id, a.job_id FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.app_status IN ({marks})", applications.TRACKED)}


@app.get("/api/jobs")
def api_jobs(q: str = "", show_expired: bool = True, show_oot: bool = True,
             app_status: str = "", source: str = "", sort: str = "posted", limit: int = 3000):
    s = get_settings()
    sql = "SELECT * FROM jobs WHERE matched_keywords IS NOT NULL AND matched_keywords <> '[]'"
    params: list = []
    if q:
        sql += " AND (title LIKE ? OR company LIKE ? OR location LIKE ?)"
        params += [f"%{q}%"] * 3
    if app_status:
        sql += " AND app_status = ?"
        params.append(app_status)
    else:
        sql += " AND app_status <> 'ignored'"
    if source:
        sql += " AND source = ?"
        params.append(source)
    order = {"posted": "posted_at IS NULL, posted_at DESC, first_seen DESC", "company": "company COLLATE NOCASE, title",
             "start": "period_start IS NULL, period_start, COALESCE(posted_at, first_seen) DESC",
             "seen": "first_seen DESC"}.get(sort, "posted_at IS NULL, posted_at DESC, first_seen DESC")
    sql += f" ORDER BY {order} LIMIT ?"
    params.append(limit)
    rows = [_decorate(r, s) for r in db.query(sql, params)]
    tracked = _tracked_ids()
    for r in rows:
        r["application_id"] = tracked.get(r["id"])
    counts = {"active": 0, "out_of_timeframe": 0, "expired": 0}
    for r in rows:
        counts[r["status"]] += 1
    if not show_expired:
        rows = [r for r in rows if r["status"] != "expired"]
    if not show_oot:
        rows = [r for r in rows if r["status"] != "out_of_timeframe"]
    last = db.query_one("SELECT * FROM scrape_runs ORDER BY id DESC LIMIT 1")
    return {"jobs": rows, "counts": counts, "last_scrape": last}


@app.get("/api/jobs/{job_id}")
def api_job(job_id: int):
    job = db.query_one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise HTTPException(404)
    desc = job.get("description")
    job = _decorate(job, get_settings())
    job["description"] = desc
    job["documents"] = db.query("SELECT * FROM documents WHERE job_id=? ORDER BY id DESC", (job_id,))
    job["runs"] = db.query("SELECT * FROM agent_runs WHERE job_id=? ORDER BY id DESC", (job_id,))
    job["application_id"] = _tracked_ids().get(job_id)
    job["no_automation"] = documents.no_automation(job.get("url") or "")
    return job


@app.post("/api/jobs/{job_id}")
def api_job_update(job_id: int, body: dict = Body(...)):
    if "app_status" in body:
        try:
            applications.set_job_status(job_id, body["app_status"])
        except ValueError as e:
            raise HTTPException(400, str(e))
    allowed = {"notes", "deadline", "period_start", "period_end"}
    for k, v in body.items():
        if k in allowed:
            db.execute(f"UPDATE jobs SET {k}=? WHERE id=?", (v or None, job_id))
    if "period_start" in body or "period_end" in body:  # you corrected the dates by hand
        db.execute("UPDATE jobs SET period_estimated=0, period_basis='set by you' WHERE id=?", (job_id,))
    return {"ok": True}


@app.post("/api/jobs/{job_id}/track")
def api_job_track(job_id: int):
    """Add to Job Tracker. No agent starts."""
    _job(job_id)
    return {"application_id": applications.track(job_id)}


@app.put("/api/jobs/{job_id}/description")
def api_job_set_description(job_id: int, body: dict = Body(...)):
    """A description you pasted, for postings the app may not read itself."""
    job = _job(job_id)
    if not (body.get("description") or "").strip():
        raise HTTPException(400, "Paste the job description first")
    applications.set_description(job_id, body["description"])
    scrapers.refresh_period(job["uid"])
    return {"ok": True}


@app.post("/api/jobs/{job_id}/description")
def api_job_fetch_description(job_id: int):
    job = db.query_one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise HTTPException(404)
    job["description"], job["description_by_you"] = "", 0
    text = documents.ensure_description(job)
    return {"description": text}


@app.post("/api/jobs")
def api_job_add(body: dict = Body(...)):
    """Add a posting by hand (e.g. one you found on LinkedIn)."""
    title, company, url = body.get("title", "").strip(), body.get("company", "").strip(), body.get("url", "").strip()
    if not (title and company and url):
        raise HTTPException(400, "title, company and url are required")
    from .scrapers.base import canonical_uid
    uid = canonical_uid(url, "manual:" + re.sub(r"\W+", "", url)[-60:])
    now = db.now_iso()
    per = {"start": body.get("period_start") or None, "end": body.get("period_end") or None,
           "estimated": False, "basis": "set by you"}
    if not per["start"]:
        per = internship_period(title, body.get("description", "")) or {}
    db.execute(
        "INSERT OR IGNORE INTO jobs(uid, source, company, title, location, url, apply_url, description, terms, "
        "period_start, period_end, period_estimated, period_basis, posted_at, "
        "deadline, matched_keywords, first_seen, last_seen, app_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (uid, "manual", company, title, body.get("location", "Singapore"), url, url, body.get("description", ""),
         "[]", per.get("start"), per.get("end"), int(bool(per.get("estimated"))), per.get("basis"),
         body.get("posted_at") or None, body.get("deadline") or None, json.dumps(["added manually"]), now, now, "new"))
    job = db.query_one("SELECT id FROM jobs WHERE uid=?", (uid,))
    applications.track(job["id"])  # you found it yourself, so you mean to apply
    return job


# ------------------------------------------------------------------ scrape
@app.post("/api/scrape")
def api_scrape():
    started = scrapers.run_scrape_async("manual")
    return {"started": started, **scrapers.state()}


@app.get("/api/job_boards")
def api_job_boards():
    from .scrapers.jobboards import overview
    return {"boards": overview(get_settings()), "running": scrapers.state()["running"]}


@app.post("/api/job_boards/run")
def api_job_boards_run(body: dict = Body(...)):
    """Run one opt-in job board now (still at most every few hours: a board that ran recently is skipped)."""
    src = body.get("source")
    if src not in (*scrapers.BOARD_SOURCES, "email_alerts"):
        raise HTTPException(400, "Unknown job board")
    if not (get_settings().get("sources") or {}).get(src):
        raise HTTPException(400, "Turn this source on in Settings first")
    if src == "email_alerts" and not gmail.connected():
        raise HTTPException(400, "Connect Gmail on the Job Tracker page first")
    started = scrapers.run_scrape_async(f"manual: {src}", only=[src])
    return {"started": started, **scrapers.state()}


@app.get("/api/scrape")
def api_scrape_state():
    st = scrapers.state()
    st["history"] = db.query("SELECT * FROM scrape_runs ORDER BY id DESC LIMIT 15")
    job = scheduler.get_job("daily_scrape")
    st["next_run"] = job.next_run_time.isoformat() if job and job.next_run_time else None
    return st


# ---------------------------------------------------------------- settings
@app.get("/api/settings")
def api_settings():
    from .config import ENV_FILE
    return {"settings": get_settings(), "defaults": DEFAULTS, "companies": get_companies(),
            "check_yourself": [{"name": n, "url": u} for n, u in CHECK_YOURSELF], "gmail": gmail.status(), "llm_available": llm.available(), "ai": llm.describe(),
            "env_file": str(ENV_FILE), "env_file_exists": ENV_FILE.exists(),
            "search_provider": contacts.search_provider(), "smtp_configured": outreach.smtp_configured()}


@app.post("/api/settings")
def api_settings_save(body: dict = Body(...)):
    s = update_settings(body)
    schedule_daily()
    if "gmail_check_minutes" in body:
        schedule_gmail()
    if any(k in body for k in ("keywords", "intern_terms", "exclude_keywords", "locations")):
        rematch()
    return {"ok": True, "settings": s}


def rematch() -> int:
    """Re-check stored postings against the current keywords and locations."""
    s = get_settings()
    n = 0
    for r in db.query("SELECT id, title, location, is_intern FROM jobs WHERE source <> 'manual'"):
        m = match_keywords(r["title"], s["keywords"], s["intern_terms"], s["exclude_keywords"], bool(r["is_intern"]))
        if not location_allowed(r["location"] or "", s.get("locations") or []):
            m = []
        db.execute("UPDATE jobs SET matched_keywords=? WHERE id=?", (json.dumps(m), r["id"]))
        n += bool(m)
    return n


@app.post("/api/companies")
def api_companies(body: dict = Body(...)):
    set_companies(body)
    return {"ok": True, "companies": get_companies()}


@app.get("/api/coverage")
def api_coverage():
    """What happened the last time each company's career site was read, and how the job-alert emails are doing."""
    s = get_settings()
    return {"companies": scrapers.coverage.overview(get_companies(), s.get("sources") or {}),
            "alerts": db.query_one("SELECT message, counts, last_run FROM source_status WHERE source='email_alerts'"),
            "gmail": gmail.status(), "searches": (s.get("job_boards") or {}).get("searches") or []}


@app.get("/api/companies/suggestions")
def api_suggestions():
    return {**scrapers.discover.suggestions(), "search_provider": contacts.search_provider()}


@app.post("/api/companies/find")
def api_companies_find():
    """Look for the career sites of up to 50 companies from your postings (one web search each)."""
    if not contacts.search_provider():
        raise HTTPException(400, "Add a free TAVILY_API_KEY to .env first, then restart the app")
    return {"started": scrapers.discover.run_async(50)}


@app.post("/api/companies/suggestions")
def api_suggestions_decide(body: dict = Body(...)):
    """{"ids": [1, 2], "action": "add" | "dismiss"}. Companies are only ever added here, after you approve them."""
    if body.get("action") not in ("add", "dismiss"):
        raise HTTPException(400, "action must be add or dismiss")
    ids = [int(i) for i in body.get("ids") or []]
    return {"changed": scrapers.discover.decide(ids, body["action"] == "add")}


# ----------------------------------------------------------------- profile
@app.get("/api/profile")
def api_profile():
    return {"profile": get_profile()}


@app.post("/api/profile")
def api_profile_save(body: dict = Body(...)):
    return {"profile": update_profile(body)}


@app.post("/api/profile/resume")
def api_profile_resume(file: UploadFile = File(...)):
    ext = Path(file.filename or "resume.pdf").suffix.lower()
    if ext not in (".pdf", ".docx", ".txt", ".md"):
        raise HTTPException(400, "Upload a PDF, DOCX, TXT or MD file")
    name = f"master_resume{ext}"
    dest = UPLOAD_DIR / name
    with dest.open("wb") as fh:
        shutil.copyfileobj(file.file, fh)
    text = documents.extract_text(dest)
    update_profile({"master_resume_file": name, "master_resume_text": text})
    return {"text": text, "file": name}


# The experience bank: jobs, projects and more that the resume tailoring may swap in.
def _experience(body: dict) -> dict:
    e = {k: str(body.get(k) or "").strip() for k in ("kind", "title", "organisation", "location", "dates", "details")}
    if e["kind"] not in ("job", "project", "other"):
        raise HTTPException(400, "Choose a job, a project or something else")
    if not e["title"] or not e["details"]:
        raise HTTPException(400, "Fill in the title and what you did")
    return e


@app.get("/api/experience")
def api_experience():
    return db.query("SELECT * FROM experience_bank ORDER BY id DESC")


@app.post("/api/experience")
def api_experience_add(body: dict = Body(...)):
    e, now = _experience(body), db.now_iso()
    eid = db.execute("INSERT INTO experience_bank(kind, title, organisation, location, dates, details, created_at, updated_at) "
                     "VALUES(?,?,?,?,?,?,?,?)", (*e.values(), now, now))
    return db.query_one("SELECT * FROM experience_bank WHERE id=?", (eid,))


@app.put("/api/experience/{eid}")
def api_experience_save(eid: int, body: dict = Body(...)):
    if not db.query_one("SELECT 1 FROM experience_bank WHERE id=?", (eid,)):
        raise HTTPException(404)
    db.execute("UPDATE experience_bank SET kind=?, title=?, organisation=?, location=?, dates=?, details=?, updated_at=? WHERE id=?",
               (*_experience(body).values(), db.now_iso(), eid))
    return db.query_one("SELECT * FROM experience_bank WHERE id=?", (eid,))


@app.delete("/api/experience/{eid}")
def api_experience_delete(eid: int):
    db.execute("DELETE FROM experience_bank WHERE id=?", (eid,))
    return {"ok": True}


# The cover letter style survey
@app.get("/api/letter-style")
def api_letter_style():
    return {"rounds": letter_style.ROUNDS, "answers": letter_style.answers()}


@app.post("/api/letter-style")
def api_letter_style_answer(body: dict = Body(...)):
    try:
        return {"answers": letter_style.answer(str(body.get("round")), str(body.get("pick")))}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/letter-style")
def api_letter_style_clear():
    letter_style.clear()
    return {"ok": True}


# --------------------------------------------------------------- documents
def _job(job_id: int) -> dict:
    job = db.query_one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise HTTPException(404)
    return job


@app.post("/api/jobs/{job_id}/tailor")
def api_tailor(job_id: int):
    doc = documents.tailor_resume(_job(job_id))
    applications.track(job_id)
    return doc


@app.post("/api/jobs/{job_id}/cover")
def api_cover(job_id: int, body: dict = Body(default={})):
    doc = documents.cover_letter(_job(job_id), body.get("instructions", ""))
    applications.track(job_id)
    return doc


@app.get("/api/docs")
def api_docs():
    return db.query("SELECT d.id, d.kind, d.title, d.updated_at, d.job_id, j.company, j.title AS job_title "
                    "FROM documents d LEFT JOIN jobs j ON j.id=d.job_id ORDER BY d.id DESC LIMIT 200")


@app.get("/api/docs/{doc_id}")
def api_doc(doc_id: int):
    d = db.query_one("SELECT * FROM documents WHERE id=?", (doc_id,))
    if not d:
        raise HTTPException(404)
    return d


@app.put("/api/docs/{doc_id}")
def api_doc_save(doc_id: int, body: dict = Body(...)):
    db.execute("UPDATE documents SET content=?, updated_at=? WHERE id=?", (body.get("content", ""), db.now_iso(), doc_id))
    return {"ok": True}


@app.delete("/api/docs/{doc_id}")
def api_doc_delete(doc_id: int):
    db.execute("DELETE FROM documents WHERE id=?", (doc_id,))
    return {"ok": True}


@app.get("/api/docs/{doc_id}/{fmt}")
def api_doc_export(doc_id: int, fmt: str):
    d = db.query_one("SELECT * FROM documents WHERE id=?", (doc_id,))
    if not d:
        raise HTTPException(404)
    if fmt == "docx":
        p = documents.export_docx(d)
    elif fmt == "pdf":
        p = documents.export_pdf(d)
    else:
        raise HTTPException(400)
    return FileResponse(p, filename=p.name)


# ------------------------------------------------------------------ agents
@app.post("/api/jobs/{job_id}/apply")
def api_apply(job_id: int):
    _job(job_id)
    try:
        return {"run_id": runner.enqueue(job_id)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/apply_url")
def api_apply_url(body: dict = Body(...)):
    url = (body.get("url") or "").strip()
    if not url.startswith("http"):
        raise HTTPException(400, "Enter a full URL starting with http")
    try:
        return {"run_id": runner.enqueue(None, url)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/agents")
def api_agents():
    runs = db.query("SELECT r.*, j.company, j.title FROM agent_runs r LEFT JOIN jobs j ON j.id=r.job_id "
                    "ORDER BY r.id DESC LIMIT 100")
    pending = db.query("SELECT run_id, COUNT(*) n FROM input_requests WHERE status='pending' GROUP BY run_id")
    pmap = {p["run_id"]: p["n"] for p in pending}
    tracked = _tracked_ids()
    for r in runs:
        r["pending_inputs"] = pmap.get(r["id"], 0)
        r["application_id"] = tracked.get(r["job_id"])
    return runs


@app.get("/api/agents/{run_id}")
def api_agent(run_id: int):
    r = db.query_one("SELECT r.*, j.company, j.title FROM agent_runs r LEFT JOIN jobs j ON j.id=r.job_id WHERE r.id=?",
                     (run_id,))
    if not r:
        raise HTTPException(404)
    r["events"] = db.query("SELECT * FROM agent_events WHERE run_id=? ORDER BY id", (run_id,))
    reqs = db.query("SELECT * FROM input_requests WHERE run_id=? AND status='pending' ORDER BY id", (run_id,))
    for q in reqs:
        q["options"] = db.jloads(q["options"], [])
    r["requests"] = reqs
    r["application_id"] = _tracked_ids().get(r["job_id"])
    return r


@app.post("/api/agents/{run_id}/answers")
def api_agent_answers(run_id: int, body: dict = Body(...)):
    try:
        runner.submit_answers(run_id, body.get("answers", {}), body.get("skipped", []))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/agents/{run_id}/command")
def api_agent_command(run_id: int, body: dict = Body(...)):
    cmd = body.get("command")
    if cmd not in ("continue", "submit", "i_submitted", "cancel"):
        raise HTTPException(400, "unknown command")
    try:
        runner.send_command(run_id, cmd)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.get("/api/status")
def api_status():
    waiting = db.query_one("SELECT COUNT(*) n FROM agent_runs WHERE status IN ('waiting_input','waiting_user','ready_to_submit')")
    job = scheduler.get_job("daily_scrape")
    drafts = db.query_one("SELECT COUNT(*) n FROM emails WHERE status='draft'")
    return {"agents_waiting": waiting["n"] if waiting else 0, "scrape_running": scrapers.state()["running"],
            "drafts": drafts["n"] if drafts else 0,
            "replies": db.query_one("SELECT COUNT(*) n FROM mail_messages WHERE seen=0")["n"],
            "next_run": job.next_run_time.isoformat() if job and job.next_run_time else None}


# ------------------------------------------------------------- applications
@app.get("/api/applications")
def api_applications():
    inbox = db.query(
        "SELECT m.*, a.company, a.role, COALESCE(j.app_status, a.status) AS status FROM mail_messages m "
        "LEFT JOIN applications a ON a.id=m.application_id LEFT JOIN jobs j ON j.id=a.job_id "
        "WHERE m.seen=0 ORDER BY m.received_at DESC LIMIT 100")
    for m in inbox:
        m["gmail_url"] = gmail.gmail_link(m["gmail_id"])
    return {"applications": applications.all_applications(), "inbox": inbox, "gmail": gmail.status()}


def _application(app_id: int) -> dict:
    a = applications.get(app_id)
    if not a:
        raise HTTPException(404, "Application not found")
    for m in a["messages"]:
        m["gmail_url"] = gmail.gmail_link(m["gmail_id"])
    return a


@app.get("/api/applications/{app_id}")
def api_application(app_id: int):
    return _application(app_id)


@app.post("/api/applications")
def api_application_add(body: dict = Body(...)):
    try:
        app_id = applications.create(body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if body.get("message_id"):  # added from an email the app found
        db.execute("UPDATE mail_messages SET application_id=?, seen=1 WHERE id=? AND application_id IS NULL",
                   (app_id, int(body["message_id"])))
    gmail.link_unmatched(app_id)
    return _application(app_id)


@app.put("/api/applications/{app_id}")
def api_application_save(app_id: int, body: dict = Body(...)):
    _application(app_id)
    try:
        applications.update(app_id, body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _application(app_id)


@app.delete("/api/applications/{app_id}")
def api_application_delete(app_id: int):
    applications.delete(app_id)
    return {"ok": True}


@app.post("/api/applications/{app_id}/posting")
def api_application_posting(app_id: int, body: dict = Body(default={})):
    """A job added by hand gets its own posting, so its resume, contacts and emails can be kept with it."""
    try:
        return {"job_id": applications.make_posting(app_id, body.get("description") or "")}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/mail/{mid}/seen")
def api_mail_seen(mid: int):
    db.execute("UPDATE mail_messages SET seen=1 WHERE id=?", (mid,))
    return {"ok": True}


# ------------------------------------------------------------------- Gmail
@app.get("/gmail/connect")
def gmail_connect():
    return RedirectResponse(gmail.auth_url())


@app.get("/gmail/callback")
def gmail_callback(state: str = "", code: str = "", error: str = ""):
    """Google sends you back here after you allow (or refuse) read-only access."""
    from urllib.parse import quote
    msg = ""
    if error or not code:
        msg = "Gmail was not connected: access was not allowed."
    else:
        try:
            gmail.finish_sign_in(code, state)
            scheduler.add_job(gmail.check_mail, kwargs={"full": True}, id="gmail_first", replace_existing=True)
        except gmail.GmailError as e:
            msg = str(e)
    return RedirectResponse("/tracker?" + (f"gmail_error={quote(msg)}" if msg else "gmail=connected"))


@app.post("/api/gmail/check")
def api_gmail_check():
    if not gmail.connected():
        raise HTTPException(400, "Connect Gmail first")
    r = gmail.check_mail(full=True)
    if r.get("error"):
        raise HTTPException(400, r["error"])
    return r


@app.post("/api/gmail/disconnect")
def api_gmail_disconnect():
    gmail.disconnect()
    return gmail.status()


@app.post("/api/notify/test")
def api_notify_test():
    if not notify.toast("KiasuIntern", "Notifications are working. You'll see one like this when a company replies."):
        raise HTTPException(400, "Windows didn't accept the notification. Check Settings → System → Notifications.")
    return {"ok": True}


# ---------------------------------------------------------------- contacts
@app.get("/api/outreach/status")
def api_outreach_status():
    return {"ai": llm.describe(), "search_provider": contacts.search_provider(),
            "smtp_configured": outreach.smtp_configured(), "smtp_user": os.environ.get("SMTP_USER", "")}


@app.get("/api/contacts")
def api_contacts(job_id: int | None = None):
    sql = ("SELECT c.*, j.title AS job_title, j.company AS job_company FROM contacts c "
           "LEFT JOIN jobs j ON j.id=c.job_id")
    params: list = []
    if job_id:
        sql += " WHERE c.job_id=?"
        params.append(job_id)
    sql += " ORDER BY c.job_id DESC, CASE c.confidence WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, c.id"
    return db.query(sql, params)


@app.post("/api/jobs/{job_id}/find_contacts")
def api_find_contacts(job_id: int):
    return contacts.find_contacts(_job(job_id))


@app.get("/api/jobs/{job_id}/search_links")
def api_search_links(job_id: int):
    j = _job(job_id)
    return contacts.manual_search_links(j["company"], j["title"])


@app.post("/api/contacts")
def api_contact_add(body: dict = Body(...)):
    job = _job(int(body.get("job_id") or 0))
    cid = db.execute("INSERT INTO contacts(job_id, company, name, title, email, linkedin_url, source_kind, source_url, "
                     "confidence, notes, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     (job["id"], job["company"], body.get("name", ""), body.get("title", ""), body.get("email", ""),
                      body.get("linkedin_url", ""), "manual", body.get("source_url", ""), "high", body.get("notes", ""),
                      db.now_iso()))
    return db.query_one("SELECT * FROM contacts WHERE id=?", (cid,))


@app.put("/api/contacts/{cid}")
def api_contact_update(cid: int, body: dict = Body(...)):
    for k in ("name", "title", "email", "linkedin_url", "notes"):
        if k in body:
            db.execute(f"UPDATE contacts SET {k}=? WHERE id=?", (body[k], cid))
    return {"ok": True}


@app.delete("/api/contacts/{cid}")
def api_contact_delete(cid: int):
    db.execute("DELETE FROM contacts WHERE id=?", (cid,))
    return {"ok": True}


# ------------------------------------------------------------------ emails
def _email(eid: int) -> dict:
    e = db.query_one("SELECT e.*, j.company, j.title AS job_title FROM emails e LEFT JOIN jobs j ON j.id=e.job_id "
                     "WHERE e.id=?", (eid,))
    if not e:
        raise HTTPException(404)
    e["gmail_url"] = outreach.gmail_compose_url(e)
    e["mailto_url"] = outreach.mailto_url(e)
    return e


@app.get("/api/emails")
def api_emails(job_id: int | None = None):
    where = "WHERE e.job_id=? " if job_id else ""
    return db.query("SELECT e.id, e.job_id, e.to_email, e.to_name, e.subject, e.status, e.updated_at, e.sent_at, "
                    f"j.company, j.title AS job_title FROM emails e LEFT JOIN jobs j ON j.id=e.job_id {where}ORDER BY e.id DESC",
                    (job_id,) if job_id else ())


@app.get("/api/emails/{eid}")
def api_email(eid: int):
    return _email(eid)


@app.post("/api/emails/draft")
def api_email_draft(body: dict = Body(...)):
    job = _job(int(body.get("job_id") or 0))
    contact = db.query_one("SELECT * FROM contacts WHERE id=?", (body["contact_id"],)) if body.get("contact_id") else None
    if not job.get("description"):
        documents.ensure_description(job)
        job = _job(job["id"])
    e = outreach.draft_email(job, contact, body.get("instructions", ""))
    applications.track(job["id"])
    return _email(e["id"])


@app.put("/api/emails/{eid}")
def api_email_save(eid: int, body: dict = Body(...)):
    e = _email(eid)
    if e["status"] == "sent":
        raise HTTPException(400, "This email was already sent")
    for k in ("to_email", "to_name", "subject", "body", "attach_resume"):
        if k in body:
            v = int(bool(body[k])) if k == "attach_resume" else body[k]
            db.execute(f"UPDATE emails SET {k}=?, updated_at=? WHERE id=?", (v, db.now_iso(), eid))
    return _email(eid)


@app.post("/api/emails/{eid}/send")
def api_email_send(eid: int, body: dict = Body(...)):
    """Sends ONE draft, only when you press Send and confirm in the app."""
    if body.get("confirm") is not True:
        raise HTTPException(400, "Sending needs your confirmation")
    e = _email(eid)
    if e["status"] == "sent":
        raise HTTPException(400, "Already sent")
    try:
        outreach.send_email(e)
    except Exception as ex:  # noqa: BLE001
        db.execute("UPDATE emails SET status='failed', error=?, updated_at=? WHERE id=?", (str(ex)[:500], db.now_iso(), eid))
        raise HTTPException(400, f"Not sent: {ex}")
    now = db.now_iso()
    db.execute("UPDATE emails SET status='sent', error=NULL, sent_at=?, updated_at=? WHERE id=?", (now, now, eid))
    return _email(eid)


@app.post("/api/emails/{eid}/status")
def api_email_status(eid: int, body: dict = Body(...)):
    st = body.get("status")
    if st not in ("draft", "sent", "opened_in_mail_app"):
        raise HTTPException(400)
    now = db.now_iso()
    db.execute("UPDATE emails SET status=?, error='', sent_at=CASE WHEN ?='sent' THEN ? ELSE sent_at END, updated_at=? WHERE id=?",
               (st, st, now, now, eid))
    return _email(eid)


@app.delete("/api/emails/{eid}")
def api_email_delete(eid: int):
    db.execute("DELETE FROM emails WHERE id=?", (eid,))
    return {"ok": True}
