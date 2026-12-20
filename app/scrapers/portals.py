"""Singapore job portals.

* mycareersfuture – the government job portal (public search API, used by its own website)
* internsg        – INTERNSG listing pages
* careersgov      – Careers@Gov: every public-sector opening, read from its front page in one request
* gradsingapore   – gradsingapore job pages
* email_alerts    – LinkedIn, Indeed, JobStreet, Glints and NodeFlair postings, read from the alert emails
                    they send you (see email_alerts.py)

We deliberately do NOT scrape LinkedIn, Indeed, Glassdoor or JobStreet: their terms forbid automated
collection. NodeFlair, Glints and Prosple block automated visitors, and we don't work around that.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, datetime
from typing import Iterator

import httpx
from bs4 import BeautifulSoup

from .base import Posting, client, epoch_to_iso, html_to_text, iso_date, polite_get
from .common import SGT, Batch, Log, real_time, stored, wanted

HTML = {"Accept": "text/html"}

# ------------------------------------------------------------ MyCareersFuture
MCF_API = "https://api.mycareersfuture.gov.sg/v2"
_INTERN_LEVELS = {"Fresh/entry level", "Non-executive"}


def mcf_posted(meta: dict) -> str | None:
    """newPostingDate is date-only; createdAt has the exact time (UTC). Use createdAt when it is the same day."""
    new = iso_date(meta.get("newPostingDate") or meta.get("originalPostingDate"))
    created = iso_date(meta.get("createdAt"))
    if created and "T" in created:
        sg_day = datetime.fromisoformat(created).astimezone(SGT).date().isoformat()
        if not new or new[:10] in (created[:10], sg_day):
            return created
    return new


def mcf_detail(uuid: str, c: httpx.Client | None = None) -> dict | None:
    """Exact posting time, closing date and description: the search results leave these out."""
    if c is None:
        with client() as own:
            return mcf_detail(uuid, own)
    r = polite_get(c, f"{MCF_API}/jobs/{uuid}", delay=0.3)
    if r.status_code != 200:
        return None
    j = r.json()
    meta = j.get("metadata") or {}
    return {"posted_at": mcf_posted(meta), "deadline": iso_date(meta.get("expiryDate")),
            "description": html_to_text(j.get("description") or "")}


def _mcf_posting(j: dict) -> Posting:
    uuid, meta, addr = j["uuid"], j.get("metadata") or {}, j.get("address") or {}
    types = {t.get("employmentType") for t in j.get("employmentTypes") or [] if isinstance(t, dict)}
    levels = {x.get("position") for x in j.get("positionLevels") or [] if isinstance(x, dict)}
    url = meta.get("jobDetailsUrl") or f"https://www.mycareersfuture.gov.sg/job/{uuid}"
    return Posting(
        uid=f"mcf:{uuid}", source="mycareersfuture", board="mycareersfuture:all", external_id=uuid,
        company=((j.get("postedCompany") or {}).get("name") or (j.get("hiringCompany") or {}).get("name") or ""),
        title=j.get("title") or "", url=url, apply_url=url,
        location=(addr.get("overseasCountry") or "Overseas") if addr.get("isOverseas") else "Singapore",
        category=", ".join(x.get("category", "") for x in (j.get("categories") or []) if isinstance(x, dict)),
        posted_at=mcf_posted(meta),
        # Many employers tick "internship" for ordinary jobs, even manager roles. Only trust it when it is the one
        # type chosen for an entry-level role. (A title that says "intern" is kept either way.)
        is_intern=types == {"Internship/Attachment"} and bool(levels) and levels <= _INTERN_LEVELS
        and not re.search(r"\bmanager\b", j.get("title") or "", re.I))


def scrape_mycareersfuture(ctx: dict, log: Log) -> Iterator[Batch]:
    b = Batch(source="mycareersfuture", board="mycareersfuture:all")
    # First everything the employer tagged as an internship, then anything else that says "intern".
    searches = [("", ["Internship/Attachment"], 40), ("intern", [], 50), ("internship", [], 10)]
    seen: set[str] = set()
    with client() as c:
        for q, types, max_pages in searches:
            try:
                for page in range(max_pages):
                    time.sleep(0.5)
                    r = c.post(f"{MCF_API}/search", params={"limit": 100, "page": page},
                               json={"sessionId": "", "search": q, "categories": [], "employmentTypes": types,
                                     "postingCompany": [], "sortBy": ["new_posting_date"]})
                    r.raise_for_status()
                    d = r.json()
                    rows = d.get("results") or []
                    for j in rows:
                        if j.get("uuid") and j["uuid"] not in seen:
                            seen.add(j["uuid"])
                            b.postings.append(_mcf_posting(j))
                    if not rows or (page + 1) * 100 >= int(d.get("total") or 0):
                        break
                else:
                    b.complete = False  # more results than we read
            except (httpx.HTTPError, ValueError) as e:
                b.complete = False
                log(f"mycareersfuture: search '{q or 'internships'}' failed: {e}")
                if not b.postings:
                    b.error = str(e)
        n = 0
        for p in b.postings:
            if not wanted(ctx, p):
                continue
            old = stored(p.uid)
            if old and old["deadline"] and old["n"] and (old["posted_at"] or "")[:10] >= (p.posted_at or "")[:10]:
                continue
            try:
                d = mcf_detail(p.external_id, c)
            except (httpx.HTTPError, ValueError):
                continue
            if d:
                p.posted_at, p.deadline, p.description = d["posted_at"] or p.posted_at, d["deadline"], d["description"]
                n += 1
        log(f"mycareersfuture: read {n} postings in full")
    if b.postings:
        b.error = None
    yield b


# ------------------------------------------------------------------ INTERNSG
INTERNSG = "https://www.internsg.com"


def day_month(text: str, today: date | None = None) -> str | None:
    """'19 Dec' -> ISO date. The listing has no year: it is the latest such day that isn't in the future."""
    today = today or datetime.now(SGT).date()
    for y in (today.year, today.year - 1):
        try:
            d = datetime.strptime(f"{text.strip()} {y}", "%d %b %Y").date()
        except ValueError:
            continue
        if d <= today:
            return d.isoformat()
    return None


def parse_internsg(html: str) -> list[Posting]:
    out = []
    for a in BeautifulSoup(html, "html.parser").select("a.job-listing-row"):
        cols = a.find_all("div", recursive=False)
        title, company = a.select_one(".job-listing-title"), a.select_one(".job-listing-company")
        if len(cols) < 4 or not title or not company or "Intern/TS" not in cols[2].get_text(" "):
            continue
        for badge in company.select(".badge"):
            badge.decompose()
        place = cols[1].select_one(".job-listing-dt")
        loc = (place.get_text("|", strip=True).split("|")[0] if place else "").strip()
        period = cols[2].select_one(".job-listing-dt")
        slug = a["href"].rstrip("/").rsplit("/", 1)[-1]
        out.append(Posting(
            uid=f"internsg:{slug}", source="internsg", board="internsg:all", external_id=slug,
            company=company.get_text(" ", strip=True), title=title.get_text(" ", strip=True), url=a["href"], apply_url=a["href"],
            location=re.sub(r"\bSG$", "Singapore", loc),
            # "From Jan 2027, For At Least 6 Months": the internship dates are read from this line
            description="Job period: " + period.get_text(" ", strip=True) if period else "",
            posted_at=day_month(cols[3].get_text(strip=True)), is_intern=True))
    return out


def newest_only(postings: list[Posting]) -> list[Posting]:
    """Some companies list the same role again every week: keep the latest one."""
    best: dict[tuple, Posting] = {}
    for p in postings:
        k = (p.company.lower(), p.title.lower())
        if k not in best or (p.posted_at or "") > (best[k].posted_at or ""):
            best[k] = p
    return list(best.values())


def internsg_description(url: str, c: httpx.Client | None = None) -> str:
    if c is None:
        with client() as own:
            return internsg_description(url, own)
    r = polite_get(c, url, delay=1.0, headers=HTML)
    if r.status_code != 200:
        return ""
    out = []
    for f in BeautifulSoup(r.text, "html.parser").select(".isg-field"):
        k, v = f.find("dt"), f.find("dd")
        if k and v and k.get_text(strip=True) not in ("Map", "Address"):
            out.append(f"{k.get_text(strip=True)}: {html_to_text(str(v))}")
    return "\n\n".join(out)


def scrape_internsg(ctx: dict, log: Log) -> Iterator[Batch]:
    b = Batch(source="internsg", board="internsg:all", complete=False)
    with client() as c:
        try:
            page = last = 1
            while page <= last:
                r = polite_get(c, f"{INTERNSG}/jobs/" + (f"{page}/" if page > 1 else ""), delay=1.0, headers=HTML)
                r.raise_for_status()
                b.postings += parse_internsg(r.text)
                if page == 1:  # its page links end at the last current page; later pages are an archive of old listings
                    last = min(max([int(n) for n in re.findall(r"/jobs/(\d+)/", r.text)] or [1]), 120)
                page += 1
            b.complete = last > 1 and len(b.postings) > 100
        except httpx.HTTPError as e:
            b.error = str(e)
        if not b.postings:
            b.error = b.error or "no listings found: the page layout may have changed"
        elif b.error:
            log(f"internsg: stopped early: {b.error}")
            b.error = None
        b.postings = newest_only(b.postings)
        for p in b.postings:
            short, p.description = p.description, ""  # keeps the full text of postings we already have
            if wanted(ctx, p) and not stored(p.uid):
                try:
                    p.description = internsg_description(p.url, c) or short
                except httpx.HTTPError:
                    p.description = short
                m = re.search(r"Date Listed: (\d{1,2} \w{3} 20\d\d)", p.description)
                if m and not p.posted_at:  # the list leaves out the date of older postings
                    p.posted_at = datetime.strptime(m.group(1), "%d %b %Y").date().isoformat()
    yield b


# --------------------------------------------------------------- Careers@Gov
CAREERSGOV = "https://jobs.careers.gov.sg"


def parse_careersgov(html: str) -> list[Posting]:
    """The front page carries the full list as data for its own search box."""
    chunks = re.findall(r'self\.__next_f\.push\((\[1,".*?"\])\)</script>', html, re.S)
    text = "".join(json.loads(x)[1] for x in chunks)
    dec, out = json.JSONDecoder(), {}
    for m in re.finditer(r'\{"id":"', text):
        try:
            j, _ = dec.raw_decode(text, m.start())
        except ValueError:
            continue
        src = j.get("jobSource")
        if not src or src == "greenhouse" or not j.get("name"):
            continue  # the Greenhouse ones are GovTech's, which we read from GovTech's own board (with exact times)
        url = f"{CAREERSGOV}/jobs/{src}/{j['id']}"
        close = j.get("closingTimestamp") or 0
        dept = str(j.get("department") or "")
        out[j["id"]] = Posting(
            uid=f"careersgov:{j['id']}", source="careersgov", board="careersgov:all", external_id=j["id"],
            company=j.get("agency") or "Singapore Public Service", title=j["name"], url=url, apply_url=url, location="Singapore",
            category="" if dept.startswith("$") else dept, posted_at=epoch_to_iso(j.get("activityTimestamp")),
            # year 9999 means "open until filled"
            deadline=datetime.fromtimestamp(close / 1000, SGT).date().isoformat() if 0 < close < 4e12 else None,
            is_intern=j.get("employmentType") in ("Internship", "Traineeship"))
    return list(out.values())


def scrape_careersgov(ctx: dict, log: Log) -> Iterator[Batch]:
    b = Batch(source="careersgov", board="careersgov:all")
    try:
        with client() as c:
            r = polite_get(c, CAREERSGOV + "/", headers=HTML)
            r.raise_for_status()
        b.postings = parse_careersgov(r.text)
        if len(b.postings) < 100:  # normally about 2,000: don't mark everything closed because of a half-loaded page
            b.error = f"only {len(b.postings)} openings found: the page layout may have changed"
    except Exception as e:  # noqa: BLE001
        b.error = str(e)
    yield b


# ------------------------------------------------------------- gradsingapore
def scrape_gradsingapore(ctx: dict, log: Log) -> Iterator[Batch]:
    b = Batch(source="gradsingapore", board="gradsingapore:all")
    base = "https://gradsingapore.com/jobs/"
    with client() as c:
        try:
            r = polite_get(c, "https://gradsingapore.com/sitemap.xml", headers={"Accept": "*/*"})
            r.raise_for_status()
            slugs = list(dict.fromkeys(re.findall(r"<loc>https://gradsingapore\.com/jobs/([\w%-]*intern[\w%-]*)</loc>", r.text)))
            for slug in slugs[:150]:
                uid, url = f"gradsingapore:{slug}", base + slug
                old = stored(uid)
                if old:  # still listed: nothing to read again
                    p = Posting(uid=uid, source="", url=url, title=old["title"], company=old["company"],
                                location=old["location"] or "Singapore", is_intern=True)
                else:
                    p = parse_jobposting(polite_get(c, url, delay=0.7, headers=HTML).text)
                if p:
                    p.uid, p.source, p.board, p.external_id = uid, "gradsingapore", b.board, slug
                    p.url = p.apply_url = url
                    b.postings.append(p)
        except Exception as e:  # noqa: BLE001
            b.error = str(e)
    yield b


def parse_jobposting(html: str) -> Posting | None:
    """The schema.org JobPosting data that a job page publishes for search engines."""
    for s in BeautifulSoup(html, "html.parser").find_all("script", type="application/ld+json"):
        try:
            j = json.loads(s.string or s.get_text())
        except ValueError:
            continue
        if not isinstance(j, dict) or j.get("@type") != "JobPosting":
            continue
        places = j.get("jobLocation") or []
        loc = []
        for pl in places if isinstance(places, list) else [places]:
            a = (pl or {}).get("address") or {}
            loc.append(a if isinstance(a, str) else ", ".join(
                a[k] for k in ("addressLocality", "addressCountry") if isinstance(a.get(k), str) and a[k]))
        place = "; ".join(x for x in loc if x)
        return Posting(uid="", source="", url="", company=(j.get("hiringOrganization") or {}).get("name") or "",
                       title=j.get("title") or "", description=html_to_text(j.get("description") or ""),
                       location=re.sub(r"\bSG\b", "Singapore", place) or "Singapore",
                       posted_at=real_time(iso_date(j.get("datePosted"))), deadline=(iso_date(j.get("validThrough")) or "")[:10] or None,
                       is_intern="INTERN" in str(j.get("employmentType")).upper())
    return None


# ------------------------------------------------------------- email alerts
def scrape_email_alerts(ctx: dict, log: Log) -> Iterator[Batch]:
    from .. import gmail
    from . import email_alerts
    b = Batch(source="email_alerts", board=None, complete=False)
    if not gmail.connected():
        log("email alerts: skipped, Gmail is not connected (see the Applications page)")
    else:
        try:
            b.postings = email_alerts.scrape(ctx, log)
        except gmail.GmailError as e:
            b.error = str(e)
    yield b
