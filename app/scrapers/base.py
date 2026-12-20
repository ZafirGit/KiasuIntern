"""Shared scraper pieces: the Posting record, a polite HTTP client, and URL canonicalisation."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx
from bs4 import BeautifulSoup

from ..config import USER_AGENT


@dataclass
class Posting:
    uid: str
    source: str
    company: str
    title: str
    url: str
    location: str = ""
    apply_url: str = ""
    description: str = ""
    category: str = ""
    terms: list[str] = field(default_factory=list)
    posted_at: str | None = None
    deadline: str | None = None
    active: bool = True
    board: str | None = None
    external_id: str | None = None
    is_intern: bool = False          # the source itself labels it an internship


def client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=httpx.Timeout(30.0, connect=15.0),
        follow_redirects=True,
    )


def polite_get(c: httpx.Client, url: str, delay: float = 0.25, **kw) -> httpx.Response:
    """GET with a small delay and one retry on 429/5xx."""
    for attempt in range(3):
        time.sleep(delay)
        r = c.get(url, **kw)
        if r.status_code in (429, 500, 502, 503, 504) and attempt < 2:
            time.sleep(2 * (attempt + 1))
            continue
        return r
    return r


def epoch_to_iso(v) -> str | None:
    """Epoch seconds/ms -> ISO datetime in UTC. Exactly-midnight values are date-only feeds,
    so those become a plain date (no made-up time)."""
    if v in (None, "", 0):
        return None
    try:
        v = float(v)
        if v > 1e12:  # milliseconds
            v /= 1000
        dt = datetime.fromtimestamp(v, tz=timezone.utc).replace(microsecond=0)
        if dt.hour == 0 and dt.minute == 0 and dt.second == 0:
            return dt.date().isoformat()
        return dt.isoformat()
    except Exception:
        return None


def iso_ts(v) -> str | None:
    """Normalise an ISO timestamp to UTC, keeping the time if the source gave one."""
    if not v:
        return None
    s = str(v).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return dt.date().isoformat() if dt.time() == datetime.min.time() else dt.replace(microsecond=0).isoformat()
        return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    except Exception:
        return s[:10] if re.match(r"\d{4}-\d{2}-\d{2}", s) else None


iso_date = iso_ts  # backwards-compatible name


def html_to_text(html: str) -> str:
    if not html:
        return ""
    import html as _html
    if "&lt;" in html and "<" not in html:
        html = _html.unescape(html)
    soup = BeautifulSoup(html, "html.parser")
    for li in soup.find_all("li"):
        li.insert_before("\n• ")
    text = soup.get_text("\n")
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


# ------------------------------------------------------------- canonical IDs
_GH = re.compile(r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_app\?for=)?([\w-]+)/jobs/(\d+)", re.I)
_GH_EMBED = re.compile(r"greenhouse\.io/embed/job_app\?(?:.*&)?for=([\w-]+)&(?:.*&)?token=(\d+)", re.I)
_GH_JID = re.compile(r"[?&]gh_jid=(\d+)", re.I)
_LEVER = re.compile(r"jobs\.(?:eu\.)?lever\.co/([\w.-]+)/([0-9a-f-]{36})", re.I)
_ASHBY = re.compile(r"jobs\.ashbyhq\.com/([\w.%-]+)/([0-9a-f-]{36})", re.I)
_SR = re.compile(r"jobs\.smartrecruiters\.com/([\w-]+)/(\d+)", re.I)


def ats_from_url(url: str) -> tuple[str, str, str] | None:
    """Return (ats, board_slug, job_id) if the URL is a known public ATS posting."""
    if not url:
        return None
    m = _GH.search(url) or _GH_EMBED.search(url)
    if m:
        return "greenhouse", m.group(1).lower(), m.group(2)
    m = _LEVER.search(url)
    if m:
        return "lever", m.group(1).lower(), m.group(2).lower()
    m = _ASHBY.search(url)
    if m:
        return "ashby", m.group(1), m.group(2).lower()
    m = _SR.search(url)
    if m:
        return "smartrecruiters", m.group(1), m.group(2)
    m = _GH_JID.search(url)
    if m:
        return "greenhouse", "", m.group(1)
    return None


def canonical_uid(url: str, fallback: str) -> str:
    a = ats_from_url(url)
    if a:
        return f"{a[0]}:{a[2]}"
    return fallback
