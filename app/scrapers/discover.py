"""Finds more companies whose own career site this app can read. You approve each one in Settings.

Names come from postings already stored that match your keywords (job portals, Indeed, alert emails). For each
company the app runs one web search (TAVILY_API_KEY or BRAVE_API_KEY), looks for a job system it can read in the
result addresses or on the company's own careers page, then reads that board once to see if it is hiring in
Singapore for your roles. LinkedIn, Indeed and JobStreet are never opened (CLAUDE.md rule 6).
"""
from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

from .. import db
from ..config import USER_AGENT
from ..matching import location_allowed, match_keywords
from ..settings import get_companies, get_settings, set_companies
from .companies import CHECK_YOURSELF, DISPLAY_NAMES, SUGGESTED, SUGGESTED_ON

COMPANY_SOURCES = ("greenhouse", "lever", "ashby", "smartrecruiters", "workable", "successfactors", "workday", "amazon")
RECRUITERS = re.compile(r"recruit|employment|manpower|staffing|\btalent\b|\bhr\b|job ?hub", re.I)
RETRY_DAYS = 30  # look again at a company where nothing useful was found after this long

# How each job system's addresses look. Workday also needs the site name after the host.
_SYSTEMS = [
    ("greenhouse", re.compile(r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_(?:board|app)(?:/js)?\?(?:[^\"'\s]*&)?for=)?([\w-]+)", re.I)),
    ("lever", re.compile(r"jobs\.lever\.co/([\w.-]+)", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([\w.-]+)", re.I)),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)", re.I)),
    ("workable", re.compile(r"apply\.workable\.com/([\w-]+)", re.I)),
]
_WORKDAY = re.compile(r"([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)")
_NOT_A_SLUG = {"embed", "j", "api", "view", "jobs", "search", "js", "wday", "oneclick-ui"}

class SlowDown(Exception):
    """The job system asked us to slow down: leave the company for another day."""


_lock = threading.Lock()
_state = {"running": False, "done": 0, "total": 0, "found": 0, "error": ""}


def state() -> dict:
    return dict(_state)


def core(name: str) -> str:
    from ..gmail import company_core
    return company_core(name)


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def detect(text: str) -> list[tuple[str, str]]:
    """Every job board address in a link or page, as (system, name)."""
    out = []
    for ats, pat in _SYSTEMS:
        out += [(ats, m) for m in pat.findall(text or "") if m.lower() not in _NOT_A_SLUG]
    out += [("workday", f"{t}.{wd}/{site}") for t, wd, site in _WORKDAY.findall(text or "") if site.lower() not in _NOT_A_SLUG]
    return list(dict.fromkeys(out))


def same_company(name: str, slug: str) -> bool:
    """Is this job board really this company's? 'FOMO Pay' and 'fomo-pay-2' yes, 'Sea' and 'seagate' no."""
    return _alike(_squash(core(name)), re.sub(r"\d+$", "", _squash(slug.split(".wd")[0])))


def _alike(a: str, b: str) -> bool:
    if not a or not b:
        return False
    short, long = sorted((a, b), key=len)
    return a == b or (len(short) >= 4 and long.startswith(short) and len(short) / len(long) >= 0.5)


# ------------------------------------------------------------------ which companies
def covered() -> set[str]:
    """Companies whose own site is already read, plus the "check these yourself" ones."""
    marks = ",".join("?" * len(COMPANY_SOURCES))
    names = [r["company"] for r in db.query(f"SELECT DISTINCT company FROM jobs WHERE source IN ({marks})", COMPANY_SOURCES)]
    names += [n for n, _ in CHECK_YOURSELF] + list(DISPLAY_NAMES.values())
    for ats, entries in get_companies().items():
        names += [e.split(".")[0] if ats in ("workday", "ashby") else e for e in entries if ats != "successfactors"]
    return {_squash(core(n)) for n in names}


def candidates(limit: int = 50) -> list[str]:
    """Companies with a stored posting in your roles that aren't covered or already looked at, most postings first."""
    have = covered()
    recent = (datetime.now(timezone.utc) - timedelta(days=RETRY_DAYS)).isoformat()
    have |= {_squash(r["core"]) for r in db.query(
        "SELECT core FROM company_suggestions WHERE status<>'none' OR checked_at>?", (recent,))}
    marks = ",".join("?" * len(COMPANY_SOURCES))
    out: dict[str, str] = {}
    for r in db.query(f"""SELECT company, COUNT(*) AS n FROM jobs WHERE source NOT IN ({marks}, 'manual', 'careersgov')
                          AND matched_keywords NOT IN ('', '[]') GROUP BY company ORDER BY n DESC, company""", COMPANY_SOURCES):
        key = _squash(core(r["company"]))
        if key and not any(_alike(key, h) for h in have) and not RECRUITERS.search(r["company"]):
            out.setdefault(key, r["company"])
    return list(out.values())[:limit]


# ------------------------------------------------------------------ find and check one company
def _own_page(url: str) -> str:
    """A page on the company's own site, if its robots.txt allows it."""
    host = urlparse(url)._replace(path="", params="", query="", fragment="").geturl()
    try:
        with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=12, follow_redirects=True) as c:
            r = c.get(host + "/robots.txt")
            robots = RobotFileParser()
            robots.parse(r.text.splitlines() if r.status_code == 200 else [])
            if not robots.can_fetch(USER_AGENT, url):
                return ""
            r = c.get(url)
            return r.text[:600000] if r.status_code == 200 and "html" in r.headers.get("content-type", "") else ""
    except (httpx.HTTPError, ValueError):
        return ""


def check(ats: str, slug: str, settings: dict) -> dict | None:
    """Reads one job board with the normal scraper. None if it can't be read."""
    from .sources import SCRAPERS
    kw = settings["keywords"] + ((settings.get("job_boards") or {}).get("searches") or [])
    it, ex = settings["intern_terms"], settings["exclude_keywords"]
    interns, roles = [], []
    for batch in SCRAPERS[ats]({"settings": settings, "boards": {ats: [slug]}}, lambda _m: None):
        if batch.waiting:
            raise SlowDown(batch.error)
        if batch.error:
            return None
        for p in batch.postings:
            if location_allowed(p.location, settings.get("locations") or []) and match_keywords(p.title, kw, it, ex, True):
                roles.append(p.title)
                if match_keywords(p.title, kw, it, ex, p.is_intern):
                    interns.append(p.title)
    return {"interns": len(interns), "roles": len(roles), "example": (interns or roles or [""])[0][:160]}


def look_up(name: str, settings: dict) -> dict:
    """One web search for the company, then its job board if there is one the app can read."""
    from ..contacts import JOB_BOARDS, web_search
    short = core(name).title()
    results = web_search(f"{short} Singapore careers jobs", 10)
    boards = [b for r in results for b in detect(r["url"]) if same_company(name, b[1])]
    own = next((r["url"] for r in results if not any(j in r["url"].lower() for j in JOB_BOARDS)
                and same_company(name, re.sub(r"^(www|careers?|jobs)\.", "", urlparse(r["url"]).hostname or "").split(".")[0])), "")
    if not boards and own:
        boards = detect(_own_page(own))[:2]  # linked from the company's own page, so the name needn't match
    for ats, slug in boards:
        if ats == "workday":  # not read now: Workday limits visitors, so a check would use up the daily scrape's share
            m = re.match(r"([\w-]+)\.(wd\d+)/(.+)", slug)
            return {"ats": ats, "slug": slug, "status": "suggested", "example": "",
                    "careers_url": f"https://{m[1]}.{m[2]}.myworkdayjobs.com/{m[3]}"}
        found = check(ats, slug, settings)
        if found is not None:
            return {"ats": ats, "slug": slug, "careers_url": board_url(ats, slug), **found,
                    "status": "suggested" if found["roles"] else "none"}
    if "/job" in urlparse(own).path:  # one opening, which will close: link to the site instead
        own = urlparse(own)._replace(path="/", params="", query="", fragment="").geturl()
    return {"status": "manual" if own else "none", "careers_url": own}


def board_url(ats: str, slug: str) -> str:
    return {"greenhouse": "https://job-boards.greenhouse.io/{}", "lever": "https://jobs.lever.co/{}", "ashby": "https://jobs.ashbyhq.com/{}",
            "smartrecruiters": "https://careers.smartrecruiters.com/{}", "workable": "https://apply.workable.com/{}/",
            "successfactors": "https://{}"}[ats].format(slug)


def _save(name: str, d: dict) -> None:
    db.execute("""INSERT INTO company_suggestions(core, name, ats, slug, careers_url, interns, roles, example, status, checked_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?)
                  ON CONFLICT(core) DO UPDATE SET name=excluded.name, ats=excluded.ats, slug=excluded.slug,
                     careers_url=excluded.careers_url, interns=excluded.interns, roles=excluded.roles, example=excluded.example,
                     status=excluded.status, checked_at=excluded.checked_at
                  WHERE company_suggestions.status='none'""",
               (core(name), name, d.get("ats"), d.get("slug"), d.get("careers_url"), d.get("interns", 0), d.get("roles", 0),
                d.get("example", ""), d["status"], d.get("checked_at") or db.now_iso()))


def run(limit: int = 50) -> dict:
    """Looks up new companies, 4 at a time. One web search each. Never raises."""
    from ..contacts import search_provider
    if not _lock.acquire(blocking=False):
        return state()
    try:
        _state.update(running=True, done=0, total=0, found=0, error="")
        if not search_provider():
            _state["error"] = "Add a free TAVILY_API_KEY to .env first (see the setup guide)."
            return state()
        settings, names = get_settings(), candidates(limit)
        _state["total"] = len(names)

        def one(name: str) -> None:
            if _state["error"]:
                return
            try:
                d = look_up(name, settings)
                _save(name, d)
                _state["found"] += d["status"] == "suggested"
            except RuntimeError as e:  # the search service refused (wrong key, monthly limit): stop here
                _state["error"] = str(e)
            except Exception as e:  # noqa: BLE001
                print(f"[discover] {name}: {e}", flush=True)
            _state["done"] += 1

        with ThreadPoolExecutor(4) as ex:
            list(ex.map(one, names))
    except Exception as e:  # noqa: BLE001
        _state["error"] = str(e)[:300]
    finally:
        _state["running"] = False
        _lock.release()
    return state()


def run_async(limit: int = 50) -> bool:
    if _state["running"]:
        return False
    threading.Thread(target=run, args=(limit,), daemon=True).start()
    return True


# ------------------------------------------------------------------ your decision
def seed() -> None:
    """Puts the companies checked by hand (companies.SUGGESTED) in the list. Never changes one you already decided on."""
    have = covered()
    for ats, slug, name, interns, roles, example in SUGGESTED:
        if _squash(core(name)) not in have:
            db.execute("""INSERT OR IGNORE INTO company_suggestions(core, name, ats, slug, careers_url, interns, roles, example, status, checked_at)
                          VALUES(?,?,?,?,?,?,?,?,'suggested',?)""",
                       (core(name), name, ats, slug, board_url(ats, slug), interns, roles, example, SUGGESTED_ON))
    load_names()


def load_names() -> None:
    """Shows added companies by their real name instead of the one in the address."""
    for r in db.query("SELECT ats, slug, name FROM company_suggestions WHERE status='added' AND slug IS NOT NULL"):
        key = r["slug"].split(".")[0] if r["ats"] == "workday" else r["slug"]
        DISPLAY_NAMES.setdefault(key.lower(), r["name"])


def suggestions() -> dict:
    rows = db.query("SELECT * FROM company_suggestions WHERE status IN ('suggested','manual') ORDER BY interns DESC, roles DESC, name")
    return {"suggested": [r for r in rows if r["status"] == "suggested"],
            "manual": [r for r in rows if r["status"] == "manual"], "waiting": len(candidates(500)), **state()}


def decide(ids: list[int], add: bool) -> int:
    """Adds the companies to the career sites to check, or hides them."""
    companies, n = get_companies(), 0
    for i in ids:
        r = db.query_one("SELECT * FROM company_suggestions WHERE id=? AND status IN ('suggested','manual')", (i,))
        if not r or (add and not r["ats"]):
            continue
        if add and r["slug"].lower() not in [s.lower() for s in companies[r["ats"]]]:
            companies[r["ats"]].append(r["slug"])
        db.execute("UPDATE company_suggestions SET status=? WHERE id=?", ("added" if add else "dismissed", i))
        n += 1
    if add and n:
        set_companies(companies)
        load_names()
    return n
