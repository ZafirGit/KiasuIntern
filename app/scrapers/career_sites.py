"""Companies' own career sites that run on Workday, SAP SuccessFactors, Workable, or Amazon's own system.

Workday sites are only read when their robots.txt allows it: some companies (DBS, Thales) opt out, and then
nothing is fetched. All of this is low-volume, once a day, with a delay between requests.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta
from typing import Iterator
from urllib.parse import unquote, urljoin
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from .. import db
from ..config import USER_AGENT
from .base import Posting, client, html_to_text, iso_date, polite_get
from .common import SGT, Batch, Log, display_name, stored, wanted


# ------------------------------------------------------------------- Workday
class SlowDown(Exception):
    pass


def _wd_request(c: httpx.Client, method: str, url: str, **kw) -> httpx.Response:
    time.sleep(4)  # Workday limits visitors across all companies at once, so go slowly
    r = c.request(method, url, **kw)
    if r.status_code == 429:
        raise SlowDown()
    return r


def workday_places(facets: list, param: str | None = None) -> list[tuple[str, str, str]]:
    """Every Singapore entry in the site's filters, as (filter, id, name)."""
    out = []
    for f in facets or []:
        p = f.get("facetParameter") or param
        if f.get("values"):
            out += workday_places(f["values"], p)
        elif p and f.get("id") and "singapore" in str(f.get("descriptor", "")).lower():
            out.append((p, f["id"], f["descriptor"]))
    return out


def days_ago(text: str) -> str | None:
    """'Posted 5 Days Ago' -> a date. '30+ Days Ago' is not a date, so it gives None."""
    t = (text or "").lower()
    n = 0 if "today" in t else 1 if "yesterday" in t else None
    m = re.search(r"(\d+) days? ago", t)
    if m:
        n = int(m.group(1))
    return None if n is None else (datetime.now(SGT).date() - timedelta(days=n)).isoformat()


def _start_where_stopped(ats: str, entries: list[str]) -> list[str]:
    """Puts the companies that weren't reached last time first."""
    row = db.query_one("SELECT value FROM settings WHERE key=?", (f"{ats}_next",))
    nxt = db.jloads(row["value"], "") if row else ""
    return entries[entries.index(nxt):] + entries[:entries.index(nxt)] if nxt in entries else entries


def _save_stop(ats: str, entry: str) -> None:
    db.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (f"{ats}_next", json.dumps(entry)))


def scrape_workday(ctx: dict, log: Log) -> Iterator[Batch]:
    entries = _start_where_stopped("workday", ctx["boards"].get("workday", []))
    stopped_at = ""
    with client() as c:
        for entry in entries:
            b = Batch(source="workday", board=f"workday:{entry.lower()}")
            try:
                _read_workday(ctx, c, entry, b)
            except SlowDown:
                stopped_at = entry
                left = len(entries) - entries.index(entry)
                b.error, b.complete = f"Workday asked us to slow down: {left} company sites not read today, they go first next time", False
                b.postings = []
                b.waiting = [f"workday:{e.lower()}" for e in entries[entries.index(entry):]]
                log(f"workday: {b.error}")
                yield b
                break
            except Exception as e:  # noqa: BLE001
                b.error = f"{entry}: {e}"
            yield b
    _save_stop("workday", stopped_at)


def _read_workday(ctx: dict, c: httpx.Client, entry: str, b: Batch) -> None:
    m = re.fullmatch(r"([\w-]+)\.(wd\d+)/([\w-]+)", entry.strip())
    if not m:
        b.error = f"{entry}: should look like company.wd3/SiteName"
        return
    tenant, wd, site = m.groups()
    host = f"https://{tenant}.{wd}.myworkdayjobs.com"
    robots = RobotFileParser()
    r = _wd_request(c, "GET", host + "/robots.txt", headers={"Accept": "text/plain"})
    robots.parse(r.text.splitlines() if r.status_code == 200 else [])
    if not robots.can_fetch(USER_AGENT, f"{host}/{site}/"):
        b.error = f"{entry}: this company asks automated visitors to stay out, so it was skipped. Remove it from the list."
        return
    api = f"{host}/wday/cxs/{tenant}/{site}"
    r = _wd_request(c, "POST", api + "/jobs", json={"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""})
    if r.status_code != 200:
        b.error = f"{entry}: career site not found (HTTP {r.status_code})"
        return
    places = workday_places(r.json().get("facets"))
    if not places:
        return  # no openings in Singapore right now
    # Prefer the country filter; otherwise every office in Singapore.
    param = next((p for p, _, name in places if name.strip().lower() == "singapore" and "ountry" in p), places[0][0])
    facets = {param: [i for p, i, _ in places if p == param]}
    offset = 0
    while offset < 200:
        r = _wd_request(c, "POST", api + "/jobs",
                        json={"appliedFacets": facets, "limit": 20, "offset": offset, "searchText": "intern"})
        r.raise_for_status()
        rows = r.json().get("jobPostings") or []
        for j in rows:
            path = j.get("externalPath") or ""
            if not path:
                continue
            where, jid = j.get("locationsText") or "", path.rsplit("_", 1)[-1]
            url = f"{host}/{site}{path}"
            p = Posting(uid=f"workday:{tenant}:{jid.lower()}", source="workday", board=b.board, external_id=jid,
                        company=display_name(tenant), title=j.get("title") or "", url=url, apply_url=url,
                        location=where if "singapore" in where.lower() else f"Singapore ({where})" if where else "Singapore",
                        posted_at=days_ago(j.get("postedOn")))
            b.postings.append(p)
            if wanted(ctx, p) and not stored(p.uid):
                d = _wd_request(c, "GET", api + path)
                if d.status_code == 200:
                    info = d.json().get("jobPostingInfo") or {}
                    p.description = html_to_text(info.get("jobDescription") or "")
                    p.posted_at = p.posted_at or iso_date(info.get("startDate"))
                    p.deadline = iso_date(info.get("endDate"))
        offset += 20
        if len(rows) < 20:
            return
    b.complete = False


# ------------------------------------------------------------ SuccessFactors
def scrape_successfactors(ctx: dict, log: Log) -> Iterator[Batch]:
    with client() as c:
        c.headers["Accept"] = "text/html,application/xml"
        for entry in ctx["boards"].get("successfactors", []):
            host = re.sub(r"^https?://|/.*$", "", entry.strip()).lower()
            b = Batch(source="successfactors", board=f"successfactors:{host}")
            try:
                if not _sf_search(c, host, b):
                    _sf_sitemap(c, host, b)
                for p in b.postings:
                    if wanted(ctx, p) and not stored(p.uid):
                        _sf_detail(c, p)
            except Exception as e:  # noqa: BLE001
                b.error = f"{host}: {e}"
            yield b


def _sf_posting(host: str, href: str, title: str, location: str, posted: str | None = None) -> Posting:
    url = urljoin(f"https://{host}/", href)
    jid = url.rstrip("/").rsplit("/", 1)[-1]
    location = re.sub(r"(^|, )SG$", r"\1Singapore", location.strip())  # "Braddell, SG"
    if location == "Singapore, Singapore":
        location = "Singapore"
    return Posting(uid=f"successfactors:{host}:{jid}", source="successfactors", board=f"successfactors:{host}", external_id=jid,
                   company=display_name(host), title=title, url=url, apply_url=url, location=location, posted_at=posted)


def _sf_search(c: httpx.Client, host: str, b: Batch) -> bool:
    """Career sites with a plain results table. Returns False if this site doesn't have one."""
    seen, start, page_size = set(), 0, 0  # sites show 10 or 25 jobs per page
    while start < 500:
        r = polite_get(c, f"https://{host}/search/", delay=0.7,
                       params={"q": "intern", "locationsearch": "Singapore", "startrow": start})
        r.raise_for_status()
        rows = BeautifulSoup(r.text, "html.parser").select("tr.data-row")
        fresh = 0
        for row in rows:
            a = row.select_one("a.jobTitle-link")
            if not a or a["href"] in seen:
                continue
            seen.add(a["href"])
            fresh += 1
            loc, day = row.select_one(".jobLocation"), row.select_one(".jobDate")
            try:
                posted = datetime.strptime(day.get_text(strip=True), "%b %d, %Y").date().isoformat() if day else None
            except ValueError:
                posted = None
            b.postings.append(_sf_posting(host, a["href"], a.get_text(" ", strip=True),
                                          re.sub(r"\s+", " ", loc.get_text(" ", strip=True)) if loc else "Singapore", posted))
        page_size = page_size or len(rows)
        if not fresh or len(rows) < min(page_size, 10):
            return bool(seen)
        start += len(rows)
    b.complete = False
    return True


def _sf_sitemap(c: httpx.Client, host: str, b: Batch) -> None:
    """Newer career sites draw the results with JavaScript, but list every job page in their sitemap."""
    r = polite_get(c, f"https://{host}/sitemap.xml", delay=0.7)
    r.raise_for_status()
    for href in re.findall(r"<loc>([^<]+/job/[^<]+)</loc>", r.text):
        title = unquote(href.rstrip("/").split("/")[-2]).replace("-", " ").strip()
        if title.lower().startswith("singapore "):
            title = title[10:].strip()
        elif not host.endswith(".sg"):
            continue  # an international employer's job somewhere else
        b.postings.append(_sf_posting(host, href, title, "Singapore"))
    if not b.postings:
        b.complete = False


def _sf_detail(c: httpx.Client, p: Posting) -> None:
    r = polite_get(c, p.url, delay=0.7)
    if r.status_code != 200:
        return
    s = BeautifulSoup(r.text, "html.parser")
    page_title = s.title.get_text() if s.title else ""
    if " Job Details |" in page_title:  # the address loses the title's punctuation
        p.title = page_title.split(" Job Details |")[0].strip() or p.title
    m = s.find("meta", itemprop="datePosted")
    if m and m.get("content"):
        try:
            p.posted_at = datetime.strptime(m["content"], "%a %b %d %H:%M:%S UTC %Y").date().isoformat()  # the time is a fixed 02:00
        except ValueError:
            pass
    body = s.select_one(".jobdescription") or s.select_one(".jobDisplay") or s.select_one("#content") or s.select_one("main")
    if body:
        for junk in body(["script", "style", "nav", "form"]):
            junk.decompose()
        p.description = html_to_text(str(body))


# ------------------------------------------------------------------ Workable
def scrape_workable(ctx: dict, log: Log) -> Iterator[Batch]:
    entries = _start_where_stopped("workable", ctx["boards"].get("workable", []))
    stopped_at = ""
    with client() as c:
        for slug in entries:
            b = Batch(source="workable", board=f"workable:{slug.lower()}")
            try:
                time.sleep(3)  # Workable also limits visitors across all companies
                r = c.get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}", params={"details": "true"})
                if r.status_code == 429:
                    stopped_at, left = slug, entries[entries.index(slug):]
                    b.error = f"Workable asked us to slow down: {len(left)} companies not read today, they go first next time"
                    b.waiting = [f"workable:{s.lower()}" for s in left]
                    log(f"workable: {b.error}")
                    yield b
                    break
                if r.status_code == 404:
                    b.error = f"{slug}: company not found"
                    yield b
                    continue
                r.raise_for_status()
                d = r.json()
                for j in d.get("jobs") or []:
                    url = j.get("url") or j.get("shortlink") or ""
                    b.postings.append(Posting(
                        uid=f"workable:{j.get('shortcode')}", source="workable", board=b.board, external_id=j.get("shortcode"),
                        company=d.get("name") or display_name(slug), title=j.get("title") or "", url=url,
                        apply_url=j.get("application_url") or url,
                        location=", ".join(x for x in (j.get("city"), j.get("country")) if x),
                        category=j.get("department") or "", description=html_to_text(j.get("description") or ""),
                        posted_at=iso_date(j.get("published_on"))))
            except Exception as e:  # noqa: BLE001
                b.error = f"{slug}: {e}"
            yield b
    if len(entries) > 1:  # not when Settings checks one suggested company
        _save_stop("workable", stopped_at)


# -------------------------------------------------------------------- Amazon
def scrape_amazon(ctx: dict, log: Log) -> Iterator[Batch]:
    b = Batch(source="amazon", board="amazon:sg")
    try:
        with client() as c:
            r = polite_get(c, "https://www.amazon.jobs/en/search.json", params={
                "base_query": "intern", "normalized_country_code[]": "SGP", "result_limit": 100, "sort": "recent"})
            r.raise_for_status()
        for j in r.json().get("jobs") or []:
            url = "https://www.amazon.jobs" + (j.get("job_path") or "")
            try:
                posted = datetime.strptime(re.sub(r"\s+", " ", j.get("posted_date") or ""), "%B %d, %Y").date().isoformat()
            except ValueError:
                posted = None
            text = "\n\n".join(html_to_text(j.get(k) or "") for k in ("description", "basic_qualifications", "preferred_qualifications"))
            jid = str(j.get("id_icims") or j.get("id"))
            b.postings.append(Posting(
                uid=f"amazon:{jid}", source="amazon", board=b.board, external_id=jid, company="Amazon",
                title=j.get("title") or "", url=url, apply_url=url, location="Singapore", category=j.get("job_category") or "",
                description=text, posted_at=posted))
    except Exception as e:  # noqa: BLE001
        b.error = str(e)
    yield b
