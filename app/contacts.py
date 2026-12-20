"""Finding the recruiter / HR contact for a posting, from public sources only.

Where contacts come from (each result records its source so you can check it):
1. The posting itself: many Singapore postings list an HR email or contact person.
2. The company's own website: careers / contact / about pages often list a careers@ or hr@ address.
3. Web search (optional, needs TAVILY_API_KEY or BRAVE_API_KEY in .env): public LinkedIn
   profile titles such as "Jane Tan - Talent Acquisition - Acme | LinkedIn" and pages that
   mention the company's recruiting email. We only read search-result titles and snippets;
   LinkedIn itself is never opened or scraped (its terms forbid that).
4. Search links you can open yourself (LinkedIn people search, Google), when nothing is found.

Email addresses are only ever ones that appear publicly. If the company's email format is
known from a public address (e.g. jane.tan@acme.com), a recruiter's address may be suggested
from it, clearly marked as an unverified guess.
"""
from __future__ import annotations

import os
import re
import time
from urllib.parse import quote_plus, urljoin, urlparse

import httpx

from . import db, llm
from .config import USER_AGENT

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ROLE_WORDS = re.compile(r"(recruit|talent|human resources|\bhr\b|people|hiring|campus|university|early careers|"
                        r"graduate|intern(ship)? program|acquisition|staffing|people partner)", re.I)
HR_MAILBOX = re.compile(r"^(hr|careers?|jobs|recruit\w*|talent\w*|people|hiring|internships?|campus|graduates?|"
                        r"earlycareers|hr\.sg|sg\.hr|recruitment\.sg)\b", re.I)
JUNK_EMAIL = re.compile(r"(example\.|sentry|wixpress|noreply|no-reply|donotreply|privacy|abuse|webmaster|"
                        r"\.png|\.jpg|\.gif|\.svg|@2x|support@|sales@|press@|media@|legal@|security@|billing@)", re.I)
JOB_BOARDS = ("greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com", "myworkdayjobs.com", "workday.com",
              "mycareersfuture.gov.sg", "linkedin.com", "indeed.", "glassdoor.", "jobstreet.", "simplify.jobs",
              "workable.com", "icims.com", "taleo.net", "oraclecloud.com", "successfactors", "jobvite.com",
              "github.com", "wikipedia.org", "facebook.com", "instagram.com", "x.com", "twitter.com",
              "youtube.com", "crunchbase.com", "bloomberg.com", "tiktok.com", "nodeflair.com", "jobsdb.")


def search_provider() -> str | None:
    if (os.environ.get("TAVILY_API_KEY") or "").strip():
        return "tavily"
    if (os.environ.get("BRAVE_API_KEY") or "").strip():
        return "brave"
    return None


def web_search(query: str, n: int = 10) -> list[dict]:
    """Returns [{title, url, snippet}]. Empty list if no search key is configured."""
    prov = search_provider()
    try:
        if prov == "tavily":
            r = httpx.post("https://api.tavily.com/search", timeout=30,
                           headers={"Authorization": f"Bearer {os.environ['TAVILY_API_KEY'].strip()}"},
                           json={"query": query, "max_results": n, "search_depth": "basic"})
            r.raise_for_status()
            return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": x.get("content", "")}
                    for x in r.json().get("results", [])]
        if prov == "brave":
            r = httpx.get("https://api.search.brave.com/res/v1/web/search", timeout=30,
                          params={"q": query, "count": n},
                          headers={"X-Subscription-Token": os.environ["BRAVE_API_KEY"].strip(), "Accept": "application/json"})
            r.raise_for_status()
            return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": x.get("description", "")}
                    for x in (r.json().get("web") or {}).get("results", [])]
    except httpx.HTTPError as e:
        raise RuntimeError(f"Web search failed ({prov}): {e}") from e
    return []


def manual_search_links(company: str, title: str) -> list[dict]:
    q = quote_plus
    return [
        {"label": "LinkedIn: recruiters at this company (Singapore)",
         "url": f"https://www.linkedin.com/search/results/people/?keywords={q(company + ' recruiter OR talent acquisition Singapore')}"},
        {"label": "LinkedIn: people at this company in HR / university hiring",
         "url": f"https://www.linkedin.com/search/results/people/?keywords={q(company + ' university recruiting OR campus OR HR Singapore')}"},
        {"label": "Google: public LinkedIn profiles of recruiters",
         "url": f"https://www.google.com/search?q={q(f'site:linkedin.com/in {company} (recruiter OR \"talent acquisition\") Singapore')}"},
        {"label": "Google: the company's careers / HR email",
         "url": f"https://www.google.com/search?q={q(f'{company} Singapore careers OR recruitment email')}"},
        {"label": "Google: who posted this role",
         "url": f"https://www.google.com/search?q={q(f'{company} {title} Singapore hiring')}"},
    ]


# ------------------------------------------------------------------ helpers
def _domain(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _is_board(host: str) -> bool:
    return any(b in host for b in JOB_BOARDS)


def _root_domain(host: str) -> str:
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("com", "co", "org", "gov", "edu", "net") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])  # acme.com.sg
    return ".".join(parts[-2:])


def _clean_emails(text: str) -> list[str]:
    out = []
    for e in EMAIL_RE.findall(text or ""):
        e = e.strip(".").lower()
        if JUNK_EMAIL.search(e) or len(e) > 80:
            continue
        if e not in out:
            out.append(e)
    return out


def _fetch(url: str, client: httpx.Client) -> str:
    try:
        time.sleep(0.4)
        r = client.get(url)
        if r.status_code == 200 and "text/html" in r.headers.get("content-type", ""):
            return r.text[:400000]
    except httpx.HTTPError:
        pass
    return ""


def find_company_domain(job: dict) -> str | None:
    """The company's own website domain (not a job board)."""
    for u in (job.get("apply_url"), job.get("url")):
        h = _domain(u or "")
        if h and not _is_board(h):
            return _root_domain(h)
    desc = job.get("description") or ""
    for m in re.findall(r"https?://[^\s)\"'>]+", desc):
        h = _domain(m)
        if h and not _is_board(h):
            return _root_domain(h)
    if search_provider():
        for r in web_search(f"{job['company']} Singapore official website", 6):
            h = _domain(r["url"])
            if h and not _is_board(h):
                return _root_domain(h)
    # Last resort: try the obvious domains.
    slug = re.sub(r"[^a-z0-9]", "", re.sub(r"\b(pte|ltd|limited|inc|llc|singapore|sg|group|holdings|corp|co)\b", "",
                                         job["company"].lower()))
    if slug:
        with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=10, follow_redirects=True) as c:
            for d in (f"{slug}.com", f"{slug}.com.sg", f"{slug}.sg"):
                try:
                    r = c.head(f"https://{d}")
                    if r.status_code < 400:
                        return _root_domain(_domain(str(r.url)) or d)
                except httpx.HTTPError:
                    continue
    return None


def _company_site_emails(domain: str) -> list[tuple[str, str]]:
    """(email, page) pairs found on the company's careers/contact pages."""
    found: list[tuple[str, str]] = []
    paths = ["", "careers", "career", "jobs", "contact", "contact-us", "about", "about-us", "join-us", "sg/careers"]
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=15, follow_redirects=True) as c:
        home = f"https://{domain}/"
        html = _fetch(home, c)
        # Follow careers/contact links from the homepage too.
        links = set()
        for href in re.findall(r'href=["\']([^"\']+)["\']', html or ""):
            if re.search(r"(career|job|contact|join|hiring|people)", href, re.I):
                full = urljoin(home, href)
                if _root_domain(_domain(full)) == domain:
                    links.add(full.split("#")[0])
        pages = [home] + [urljoin(home, p) for p in paths[1:]] + sorted(links)[:6]
        seen = set()
        for u in pages[:14]:
            if u in seen:
                continue
            seen.add(u)
            text = html if u == home else _fetch(u, c)
            for e in _clean_emails(text.replace("[at]", "@").replace("(at)", "@")):
                if not any(e == x[0] for x in found):
                    found.append((e, u))
    return found


_LI_TITLE = re.compile(r"^(?P<name>[^|\-–]{3,60}?)\s*[-–|]\s*(?P<rest>.+?)\s*(?:\|\s*LinkedIn.*)?$", re.I)


def _parse_linkedin(result: dict, company: str) -> dict | None:
    url = result["url"]
    if "linkedin.com/in/" not in url:
        return None
    m = _LI_TITLE.match(result["title"].strip())
    if not m:
        return None
    name = m.group("name").strip()
    rest = m.group("rest").replace("| LinkedIn", "").strip(" -–|")
    blob = f"{rest} {result.get('snippet', '')}"
    if company.lower().split()[0] not in blob.lower():
        return None
    if not ROLE_WORDS.search(blob):
        return None
    sg = "singapore" in blob.lower()
    return {"name": name, "title": rest[:160], "linkedin_url": url.split("?")[0],
            "confidence": "high" if sg else "medium",
            "notes": ("Singapore-based. " if sg else "") + (result.get("snippet") or "")[:200]}


def _guess_email(name: str, known: list[str], domain: str) -> str | None:
    """Apply the company's email format (seen in a public personal address) to a name."""
    parts = [p for p in re.sub(r"[^a-z ]", "", name.lower()).split() if p]
    if len(parts) < 2 or not domain:
        return None
    first, last = parts[0], parts[-1]
    for e in known:
        local, _, dom = e.partition("@")
        if _root_domain(dom) != domain or HR_MAILBOX.match(local):
            continue
        if re.fullmatch(r"[a-z]+\.[a-z]+", local):
            return f"{first}.{last}@{dom}"
        if re.fullmatch(r"[a-z]+_[a-z]+", local):
            return f"{first}_{last}@{dom}"
        if re.fullmatch(r"[a-z][a-z]+", local) and len(local) > 6:
            return None  # can't tell the format from a single word
    return None


# ------------------------------------------------------------------- main
def find_contacts(job: dict) -> dict:
    company = job["company"]
    results: list[dict] = []
    log: list[str] = []

    def add(**c):
        key = (c.get("email") or "") + "|" + (c.get("linkedin_url") or "") + "|" + (c.get("name") or "")
        if any(((r.get("email") or "") + "|" + (r.get("linkedin_url") or "") + "|" + (r.get("name") or "")) == key
               for r in results):
            return
        results.append(c)

    # 1) The posting itself
    from .documents import ensure_description
    desc = ensure_description(job) if not job.get("description") else job["description"]
    for e in _clean_emails(desc):
        add(name="", title="Email listed in the job posting", email=e, source_kind="posting",
            source_url=job.get("url"), confidence="high", notes="")
    m = re.search(r"(?:contact|send (?:your )?(?:cv|resume)s? to|attention|attn)[:\s]+(?:(?:Mr|Ms|Mrs|Dr)\.?\s+)?"
                  r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3})", desc)
    if m:
        add(name=m.group(1), title="Named in the job posting", email="", source_kind="posting",
            source_url=job.get("url"), confidence="high", notes=m.group(0)[:150])
    log.append(f"Posting: {len([r for r in results if r['source_kind'] == 'posting'])} found")

    # 2) The company website
    domain = None
    try:
        domain = find_company_domain(job)
    except Exception as e:  # noqa: BLE001
        log.append(f"Company website lookup failed: {e}")
    site_emails: list[str] = []
    if domain:
        pairs = _company_site_emails(domain)
        for e, page in pairs:
            site_emails.append(e)
            if _root_domain(e.split("@")[1]) != domain and not HR_MAILBOX.match(e.split("@")[0]):
                continue
            hr = bool(HR_MAILBOX.match(e.split("@")[0]))
            add(name="", title="Careers / HR mailbox" if hr else "Email on the company website", email=e,
                source_kind="company_site", source_url=page, confidence="high" if hr else "low", notes="")
        log.append(f"Company website {domain}: {len(pairs)} email(s) found")
    else:
        log.append("Couldn't work out the company's website")

    # 3) Web search
    prov = search_provider()
    if prov:
        queries = [
            f'site:linkedin.com/in "{company}" (recruiter OR "talent acquisition" OR "university recruiting" OR "HR") Singapore',
            f'"{company}" Singapore talent acquisition recruiter internship',
            f'"{company}" Singapore careers recruitment email',
        ]
        n_li = 0
        for q in queries:
            try:
                for r in web_search(q, 10):
                    li = _parse_linkedin(r, company)
                    if li:
                        n_li += 1
                        add(email="", source_kind="web_search", source_url=r["url"], **li)
                        continue
                    for e in _clean_emails(f"{r.get('title','')} {r.get('snippet','')}"):
                        if domain and _root_domain(e.split("@")[1]) != domain:
                            continue
                        site_emails.append(e)
                        add(name="", title="Email found in a web search result", email=e, source_kind="web_search",
                            source_url=r["url"], confidence="medium" if HR_MAILBOX.match(e.split("@")[0]) else "low",
                            notes=(r.get("snippet") or "")[:200])
            except RuntimeError as e:
                log.append(str(e))
                break
        log.append(f"Web search ({prov}): {n_li} LinkedIn profile(s)")
    else:
        log.append("Web search is off (add TAVILY_API_KEY to .env to find recruiters on LinkedIn automatically)")

    # 4) Email format guesses for named people without an email
    for r in results:
        if r.get("name") and not r.get("email"):
            g = _guess_email(r["name"], site_emails, domain or "")
            if g:
                r["guessed_email"] = g

    # Optional: let the AI rank / clean up the list (drops obviously wrong people).
    if llm.available() and len(results) > 3:
        try:
            results = _ai_rank(job, results)
            log.append("Ranked by AI")
        except llm.LLMError as e:
            log.append(f"AI ranking skipped: {e}")

    # Save
    now = db.now_iso()
    saved = 0
    for r in results:
        dup = db.query_one("SELECT id FROM contacts WHERE job_id=? AND COALESCE(email,'')=? AND COALESCE(linkedin_url,'')=? "
                           "AND COALESCE(name,'')=?", (job["id"], r.get("email") or "", r.get("linkedin_url") or "",
                                                       r.get("name") or ""))
        if dup:
            continue
        notes = r.get("notes") or ""
        email = r.get("email") or ""
        kind = r.get("source_kind")
        if not email and r.get("guessed_email"):
            email = r["guessed_email"]
            notes = ("Email is a GUESS from the company's email format: verify before sending. " + notes).strip()
        db.execute("INSERT INTO contacts(job_id, company, name, title, email, linkedin_url, source_kind, source_url, "
                   "confidence, notes, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (job["id"], company, r.get("name"), r.get("title"), email, r.get("linkedin_url"),
                    kind if not r.get("guessed_email") or r.get("email") else "email_pattern_guess",
                    r.get("source_url"), r.get("confidence"), notes, now))
        saved += 1
    return {"found": len(results), "saved": saved, "log": log, "domain": domain,
            "search_links": manual_search_links(company, job["title"])}


def _ai_rank(job: dict, results: list[dict]) -> list[dict]:
    items = [{"i": i, "name": r.get("name"), "title": r.get("title"), "email": r.get("email"),
              "source": r.get("source_kind"), "notes": (r.get("notes") or "")[:160]} for i, r in enumerate(results)]
    schema = {"type": "object", "properties": {"keep": {"type": "array", "items": {
        "type": "object", "properties": {"i": {"type": "integer"}, "confidence": {"type": "string", "enum": ["high", "medium", "low"]}},
        "required": ["i", "confidence"], "additionalProperties": False}}}, "required": ["keep"], "additionalProperties": False}
    res = llm.complete(
        "You help a student find who to contact about an internship application. Keep only entries that are "
        "plausibly recruiters, HR, talent acquisition or hiring contacts for this company (Singapore preferred), "
        "or company careers/HR mailboxes. Drop people at other companies and unrelated mailboxes. Order best first.",
        f"Company: {job['company']}\nRole: {job['title']}\n\nCandidates:\n{items}", max_tokens=4000, effort="low",
        schema=schema)
    out = []
    for k in res.get("keep", []):
        i = k.get("i")
        if isinstance(i, int) and 0 <= i < len(results) and results[i] not in out:
            results[i]["confidence"] = k.get("confidence") or results[i].get("confidence")
            out.append(results[i])
    return out or results
