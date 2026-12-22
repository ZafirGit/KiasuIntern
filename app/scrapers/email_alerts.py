"""Postings from the job-alert emails that LinkedIn, Indeed, JobStreet and others send you.

Those sites forbid automated visits, so the app never opens them: it only reads the emails already in your
inbox (Gmail must be connected on the Job Tracker page). Create the alerts on each site once, with the
keywords and "Singapore" as the location.
"""
from __future__ import annotations

import re
from urllib.parse import unquote

from bs4 import BeautifulSoup

from .base import Posting, html_to_text

SENDERS = "from:(linkedin.com OR indeed.com OR jobstreet.com OR jobstreet.com.sg OR glints.com OR nodeflair.com)"

# site -> (how its job links look, address to show)
LINKS = {
    "linkedin": (re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(?:[\w%-]*?-)?(\d{6,})", re.I), "https://www.linkedin.com/jobs/view/{}/"),
    "indeed": (re.compile(r"indeed\.com/[^\s\"']*[?&]jk=([0-9a-f]{16})", re.I), "https://sg.indeed.com/viewjob?jk={}"),
    "jobstreet": (re.compile(r"jobstreet\.com(?:\.sg)?/(?:[a-z]{2}/)?job/(\d{6,})", re.I), "https://sg.jobstreet.com/job/{}"),
    "glints": (re.compile(r"glints\.com/[^\s\"']*opportunities/jobs/(?:[\w%-]+/)?([0-9a-f]{8}-[0-9a-f-]{27})", re.I),
               "https://glints.com/sg/opportunities/jobs/{}"),
    "nodeflair": (re.compile(r"nodeflair\.com/jobs/(\d+)", re.I), "https://nodeflair.com/jobs/{}"),
}
_NOISE = re.compile(r"^(view( all)?( jobs?| details)?|see( all)? jobs?.*|apply( now)?|easily apply|easy apply|save( job)?|new|promoted|"
                    r"actively (recruiting|hiring).*|be an early applicant|\d+ (alumni|connections?|applicants?).*|"
                    r"(just posted|today|\d+ (hours?|days?) ago)|responsive employer|s?\$.*|sgd.*|[\W\d]*)$", re.I)


def sender_site(address: str) -> str | None:
    return next((s for s in LINKS if f"{s}.com" in (address or "").lower()), None)


def _job_link(href: str) -> tuple[str, str] | None:
    href = unquote(unquote(href or ""))  # links are often wrapped in a tracking address
    for site, (pat, _) in LINKS.items():
        m = pat.search(href)
        if m:
            return site, m.group(1).lower()
    return None


def _lines(el) -> list[str]:
    out = []
    for raw in el.get_text("\n").split("\n"):
        t = re.sub(r"[\s\u200b\u200c\u00ad\u034f]+", " ", raw).strip()
        if t and not _NOISE.match(t) and t not in out:
            out.append(t)
    return out


def parse_alert(html: str, text: str = "") -> list[Posting]:
    """Every posting in one alert email. Email layouts change, so this relies on the job links, not on styling."""
    soup = BeautifulSoup(html or "", "html.parser")
    for junk in soup(["style", "script", "head"]):
        junk.decompose()
    anchors: dict[tuple[str, str], list] = {}
    for a in soup.find_all("a", href=True):
        k = _job_link(a["href"])
        if k:
            anchors.setdefault(k, []).append(a)
    out = []
    for key, links in anchors.items():
        # The job's block is the largest element around its links that contains no other job's link.
        box = links[0]
        while box.parent is not None and box.parent.name not in ("body", "[document]"):
            if any(_job_link(a["href"]) not in (None, key) for a in box.parent.find_all("a", href=True)):
                break
            box = box.parent
        titled = [ls[0] for ls in (_lines(a) for a in links) if ls]
        rows = _lines(box)
        if len(anchors) == 1:  # a single-job email: the block would be the whole email
            title = titled[0] if titled else ""
            rows = rows[rows.index(title):][:4] if title in rows else []
        else:
            title = titled[0] if titled else (rows[0] if rows else "")
        p = _posting(key, title, rows[rows.index(title) + 1:] if title in rows else rows)
        if p:
            out.append(p)
    if not out and text:
        out = _from_text(text)
    return out


def _from_text(text: str) -> list[Posting]:
    """Plain-text alerts: title, company and location lines, then the link."""
    out, block = [], []
    for raw in text.splitlines():
        k = _job_link(raw) if "http" in raw else None
        line = re.sub(r"\s+", " ", raw).strip()
        if k:
            p = _posting(k, block[0], block[1:]) if block else None
            if p and all(p.uid != o.uid for o in out):
                out.append(p)
            block = []
        elif re.fullmatch(r"[-=_*]{4,}", line):
            block = []
        elif line and not _NOISE.match(line) and "http" not in line:
            block = (block + [line])[-3:]
    return out


def _posting(key: tuple[str, str], title: str, rest: list[str]) -> Posting | None:
    site, jid = key
    parts = [p.strip() for line in rest[:4] for p in re.split(r"\s+[·•|]\s+|\s+[-–]\s+(?=.*singapore)", line, flags=re.I) if p.strip()]
    if not title or not parts:
        return None
    company = parts[0]
    place = next((p for p in parts[1:] if "singapore" in p.lower()), parts[1] if len(parts) > 1 else "")
    return Posting(uid=f"{site}:{jid}", source=site, external_id=jid, company=company[:120], title=title[:200],
                   url=LINKS[site][1].format(jid), apply_url=LINKS[site][1].format(jid), location=place[:120])


def scrape(ctx: dict, log) -> list[Posting]:
    from .. import gmail
    from .jobboards import save_status  # shown in Settings, so an alert the app can't read is noticed
    days = int(ctx["settings"].get("posted_within_days") or 30)
    out: dict[str, Posting] = {}
    ids = gmail.search_ids(f"{SENDERS} newer_than:{min(days, 30)}d", limit=150)
    counts = {s: {"emails": 0, "with_jobs": 0, "jobs": 0} for s in LINKS}
    for mid in ids:
        m = gmail.read_message(mid)
        found = parse_alert(m["html"], m["text"] or html_to_text(m["html"]))
        site = sender_site(m["from_email"])
        if site:
            counts[site]["emails"] += 1
            counts[site]["with_jobs"] += bool(found)
        for p in found:
            if p.uid not in out:
                out[p.uid] = p
                counts[p.source]["jobs"] += 1
    save_status("email_alerts", "ok", f"{len(ids)} emails, {len(out)} postings in them", counts, started=True)
    log(f"email alerts: {len(ids)} emails, {len(out)} postings in them")
    return list(out.values())
