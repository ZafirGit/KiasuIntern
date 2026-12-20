"""Keyword matching, internship-term parsing and expired / out-of-timeframe status."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

_WORD = re.compile(r"[a-z0-9+#]+")

# Light stemming so "engineer" matches "engineering", "manager" matches "management", etc.
_STEMS = [
    ("engineering", "engineer"), ("engineers", "engineer"),
    ("management", "manag"), ("manager", "manag"), ("managers", "manag"),
    ("developer", "develop"), ("development", "develop"),
    ("analytics", "analy"), ("analyst", "analy"), ("analysis", "analy"),
    ("scientist", "scien"), ("science", "scien"),
    ("operations", "operation"), ("ops", "operation"),
    ("internship", "intern"), ("interns", "intern"),
    ("programme", "program"),
    ("ml", "machine learning"), ("swe", "software engineer"), ("pm", "product manag"),
]
_STEM_MAP = dict(_STEMS)

_FILLER = {"and", "&", "of", "the", "a", "an", "for", "to", "in", "-", "/"}


def _norm_tokens(text: str) -> list[str]:
    toks = []
    for t in _WORD.findall((text or "").lower()):
        t = _STEM_MAP.get(t, t)
        toks.extend(t.split())
    return [t for t in toks if t not in _FILLER]


def _strip_intern_terms(tokens: list[str], intern_terms: list[str]) -> list[str]:
    stop = set()
    for term in intern_terms:
        toks = _norm_tokens(term)
        if len(toks) == 1:  # multi-word terms like "summer analyst" must not strip "analyst" from keywords
            stop.update(toks)
    stop.update({"intern", "summer", "winter", "fall", "spring", "autumn"})
    return [t for t in tokens if t not in stop and not t.isdigit()]


def is_internship(title: str, intern_terms: list[str]) -> bool:
    t = " " + (title or "").lower() + " "
    for term in intern_terms:
        term = term.lower().strip()
        if not term:
            continue
        if re.search(r"(?<![a-z])" + re.escape(term) + r"(?![a-z])", t) or (term == "intern" and "internship" in t):
            return True
    return False


def match_keywords(title: str, keywords: list[str], intern_terms: list[str], exclude: list[str],
                   is_intern: bool = False) -> list[str]:
    """Return the keywords that match a title. A keyword matches when every
    meaningful word of it (ignoring 'intern') appears in the title. `is_intern` is for sources
    that label a posting as an internship even when its title doesn't say so."""
    if not is_intern and not is_internship(title, intern_terms):
        return []
    low = (title or "").lower()
    for ex in exclude:
        ex = ex.strip().lower()
        if ex and re.search(r"(?<![a-z])" + re.escape(ex) + r"(?![a-z])", low):
            return []
    title_toks = set(_norm_tokens(title))

    def has(tok: str) -> bool:
        return tok in title_toks or (len(tok) >= 4 and any(t.startswith(tok) for t in title_toks))

    hits = []
    for kw in keywords:
        core = _strip_intern_terms(_norm_tokens(kw), intern_terms)
        if not core:
            continue
        if all(has(tok) for tok in core):
            hits.append(kw)
    return hits


# ---------------------------------------------------------------- locations
def location_allowed(location: str, allowed: list[str]) -> bool:
    """True if the posting's location mentions one of the allowed places (e.g. Singapore)."""
    allowed = [a.strip().lower() for a in allowed or [] if a.strip()]
    if not allowed:
        return True
    low = (location or "").lower()
    return any(a in low for a in allowed)


# ---------------------------------------------------------------- terms / dates
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_TERM_RE = re.compile(r"\b(spring|summer|fall|autumn|winter)\s*[''`]?\s*(20\d\d|\d\d)\b", re.I)

# "12 May 2027 - 15 Aug 2027", "May to August 2027", "May 12 – Aug 15, 2027", "Jan-Jun 2027"
_RANGE_RE = re.compile(
    rf"(?:{_DAY}\s+)?{_MON}(?:\s+{_DAY})?,?\s*(20\d\d)?\s*(?:-|–|—|to|till|until|through)\s*"
    rf"(?:{_DAY}\s+)?{_MON}(?:\s+{_DAY})?,?\s*(20\d\d)", re.I)
# "12/05/2027 - 15/08/2027" (Singapore day/month order)
_NUM_RANGE_RE = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](20\d\d)\s*(?:-|–|to)\s*(\d{1,2})[/.](\d{1,2})[/.](20\d\d)\b")
# "starting May 2027", "commencing 12 January 2027", "start date: Jan 2027", "from June 2027"
_START_RE = re.compile(
    rf"(?:start(?:ing)?(?: date)?|commenc(?:e|ing)|from|beginning|intake)\s*(?:in|on|:|from)?\s*(?:{_DAY}\s+)?{_MON}\s*(?:{_DAY},?\s*)?(20\d\d)",
    re.I)
_DUR_RE = re.compile(r"\b(\d{1,2})\s*(?:-|–|to)?\s*(\d{1,2})?\s*(months?|weeks?)\b", re.I)
_MONTH_YEAR_RE = re.compile(rf"\b{_MON}\s+(20\d\d)\b", re.I)

# What a season usually means for internships, as (start month, end month, year offset of start).
_SEASONS = {"spring": (1, 5), "summer": (5, 8), "fall": (9, 12), "autumn": (9, 12), "winter": (1, 4)}


def _last_day(y: int, m: int) -> int:
    import calendar
    return calendar.monthrange(y, m)[1]


def _mk(y, m, d, end=False) -> date | None:
    try:
        y, m = int(y), int(m)
        d = int(d) if d else (_last_day(y, m) if end else 1)
        return date(y, m, min(d, _last_day(y, m)))
    except (TypeError, ValueError):
        return None


def _mon(s: str) -> int:
    return _MONTHS[s[:3].lower()]


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    return date(y, m, min(d.day, _last_day(y, m)))


def internship_period(title: str, description: str = "", terms: list[str] | None = None) -> dict | None:
    """Work out the internship's start and end dates.

    Uses exact dates from the posting when it states them; otherwise converts a season such as
    "Summer 2027" into dates (marked estimated). Returns {"start", "end", "estimated", "basis"}.
    """
    text = f"{title}\n{(description or '')[:8000]}"
    m = _NUM_RANGE_RE.search(text)
    if m:
        s, e = _mk(m.group(3), m.group(2), m.group(1)), _mk(m.group(6), m.group(5), m.group(4))
        if s and e and s < e:
            return {"start": s.isoformat(), "end": e.isoformat(), "estimated": False, "basis": m.group(0)}
    for m in _RANGE_RE.finditer(text):
        d1a, m1, d1b, y1, d2a, m2, d2b, y2 = m.groups()
        y2 = int(y2)
        mm1, mm2 = _mon(m1), _mon(m2)
        y1 = int(y1) if y1 else (y2 - 1 if mm1 > mm2 else y2)
        s = _mk(y1, mm1, d1a or d1b)
        e = _mk(y2, mm2, d2a or d2b, end=True)
        if s and e and s < e and (e - s).days < 400:
            return {"start": s.isoformat(), "end": e.isoformat(), "estimated": False, "basis": m.group(0)}
    m = _START_RE.search(text)
    if m:
        d1a, mon, d1b, yr = m.groups()
        s = _mk(yr, _mon(mon), d1a or d1b)
        if s:
            dm = _DUR_RE.search(text)
            e = None
            if dm:
                n = int(dm.group(2) or dm.group(1))
                if dm.group(3).lower().startswith("month") and 1 <= n <= 12:
                    e = _add_months(s, n) - timedelta(days=1)
                elif dm.group(3).lower().startswith("week") and 4 <= n <= 52:
                    e = s + timedelta(weeks=n) - timedelta(days=1)
            return {"start": s.isoformat(), "end": e.isoformat() if e else None, "estimated": False, "basis": m.group(0)}
    seasons = list(terms or []) + [f"{a} {b}" for a, b in _TERM_RE.findall(title)]
    for t in seasons:
        parts = t.lower().split()
        if len(parts) == 2 and parts[0] in _SEASONS and parts[1].isdigit():
            yr = int(parts[1]) if len(parts[1]) == 4 else 2000 + int(parts[1])
            a, b = _SEASONS[parts[0]]
            return {"start": _mk(yr, a, 1).isoformat(), "end": _mk(yr, b, None, end=True).isoformat(),
                    "estimated": True, "basis": t}
        if len(parts) == 2 and parts[0][:3] in _MONTHS and parts[1].isdigit():  # "Jan 2027"
            s = _mk(int(parts[1]), _mon(parts[0]), 1)
            return {"start": s.isoformat(), "end": None, "estimated": True, "basis": t}
    return None


def detect_terms(*texts: str) -> list[str]:
    """Season labels found in text (kept only to help estimate dates)."""
    found = []
    for text in texts:
        for season, yr in _TERM_RE.findall(text or ""):
            yr = int(yr) if len(yr) == 4 else 2000 + int(yr)
            label = f"{season.capitalize()} {yr}"
            if label not in found:
                found.append(label)
    return found


def parse_date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).date()
    except Exception:
        try:
            return date.fromisoformat(str(s)[:10])
        except Exception:
            return None


def _sg(d: date) -> str:
    return f"{d.day} {d.strftime('%b %Y')}"


def posting_status(job: dict, settings: dict, today: date | None = None) -> tuple[str, list[str]]:
    """Return (status, reasons). status is 'expired', 'out_of_timeframe' or 'active'."""
    today = today or date.today()
    reasons: list[str] = []

    deadline = parse_date(job.get("deadline"))
    if not job.get("source_active", 1):
        reasons.append("Closed by the source")
    if deadline and deadline < today:
        reasons.append(f"Deadline passed ({_sg(deadline)})")
    if reasons:
        return "expired", reasons

    posted = parse_date(job.get("posted_at"))
    within = int(settings.get("posted_within_days") or 0)
    if posted and within and posted < today - timedelta(days=within):
        reasons.append(f"Posted {(today - posted).days} days ago (limit {within})")

    wf = parse_date(settings.get("start_window_from"))
    wt = parse_date(settings.get("start_window_to"))
    start = parse_date(job.get("period_start"))
    if start and (wf or wt):
        # A little slack for estimated dates ("Summer" might start in late April).
        slack = timedelta(days=31 if job.get("period_estimated") else 0)
        if (wf and start < wf - slack) or (wt and start > wt + slack):
            reasons.append(f"Starts {_sg(start)}, outside your start window")
    if reasons:
        return "out_of_timeframe", reasons
    return "active", []
