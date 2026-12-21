"""JobStreet search results (opt-in, CLAUDE.md rule 6).

How the site works (checked 21 Dec 2026): search pages such as https://sg.jobstreet.com/software-engineer-intern-jobs
are rendered on the server, with the results of a GraphQL query (`jobSearchV7`) embedded in the page as
`window.SEEK_APOLLO_DATA`. Plain HTTP requests, to the page or to the old /api/jobsearch/v5 JSON API, get 403 from
the site's bot protection, so a headless browser opens the logged-out search page and we read that embedded JSON.
We never sign in, accept cookies, solve CAPTCHAs or change how the browser identifies itself.

When the site changes, fix `parse_results()`: all knowledge of the page's data shape is in that one function.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Iterator
from urllib.parse import quote

from .common import Batch, Log
from .jobboards import Blocked, conf, make_posting, pause, run_board

BASE = "https://sg.jobstreet.com"
BLOCK_TITLE = re.compile(r"just a moment|attention required|access denied|captcha|are you a robot|blocked", re.I)


def search_url(term: str, page: int, hours_old: int) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", term.lower()).strip("-")
    days = next((d for d in (1, 3, 7, 14, 31) if d * 24 >= hours_old), 31)
    return f"{BASE}/{quote(slug)}-jobs?daterange={days}" + (f"&page={page}" if page > 1 else "")


def parse_results(apollo: dict) -> dict:
    """The page's embedded Apollo cache -> {"jobs": [dict(url, title, company, location, posted_at, text)],
    "total": int | None, "page_size": int}. Raises ValueError if the data isn't where we expect it."""
    root = (apollo or {}).get("ROOT_QUERY") or {}
    key = next((k for k in root if k.startswith("jobSearch")), None)
    if not key or not isinstance(root.get(key), dict):
        raise ValueError("no jobSearch results in the page data (the site's layout may have changed)")
    res = root[key]

    def deref(v):
        return apollo.get(v["__ref"], {}) if isinstance(v, dict) and "__ref" in v else (v or {})

    def text(v):
        v = deref(v)
        return (v.get("text") if isinstance(v, dict) else v) or ""

    jobs = []
    for j in (res.get("results") or {}).get("jobs") or []:
        j = deref(j)
        jid = str(j.get("id") or "").strip()
        if not jid:
            continue
        org, adv = deref(j.get("organisation")), deref(j.get("advertiser"))
        loc = deref(j.get("location"))
        posted = (deref(j.get("listedAt")) or {}).get("dateTimeUtc")
        try:
            posted = datetime.fromisoformat(posted.replace("Z", "+00:00")).astimezone(timezone.utc).replace(microsecond=0).isoformat()
        except Exception:  # noqa: BLE001
            posted = None
        jobs.append({"url": f"{BASE}/job/{jid}", "title": j.get("title") or "",
                     "company": org.get("name") or adv.get("name") or "",
                     "location": text(loc.get("displayName")) or "Singapore",
                     "posted_at": posted, "text": j.get("abstract") or ""})
    sol = ((res.get("metadata") or {}).get("sol") or {})
    total = sol.get("totalJobCount")
    return {"jobs": jobs, "total": int(total) if isinstance(total, (int, float)) else None,
            "page_size": int(sol.get("pageSize") or 30)}


def _read_page(page, url: str) -> dict:
    resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
    status = resp.status if resp else 0
    if status in (403, 429, 999):
        raise Blocked(f"HTTP {status}")
    try:
        page.wait_for_function("() => !!window.SEEK_APOLLO_DATA", timeout=15000)
    except Exception:  # noqa: BLE001
        title = page.title() or ""
        if BLOCK_TITLE.search(title) or page.locator("iframe[src*='captcha'], iframe[src*='challenge']").count():
            raise Blocked(f"bot check page ({title[:60]})")
        raise ValueError(f"no search data on the page (HTTP {status}, title {title[:60]!r})")
    return page.evaluate("() => window.SEEK_APOLLO_DATA")


def jobstreet_work(settings: dict, log: Log):
    def work(postings: list, counts: dict) -> None:
        from ..agent.browser import in_own_thread, launch_headless
        c = conf(settings)

        def crawl() -> None:
            seen = set()
            with launch_headless() as page:
                n = 0
                for term in c["searches"]:
                    counts[term] = {"found": 0, "total": None}
                    for pg in range(1, c["max_pages"] + 1):
                        if n:
                            pause()
                        n += 1
                        data = parse_results(_read_page(page, search_url(term, pg, c["hours_old"])))
                        if counts[term]["total"] is None:
                            counts[term]["total"] = data["total"]
                        counts[term]["found"] += len(data["jobs"])
                        for j in data["jobs"]:
                            p = make_posting(j["url"], j["title"], j["company"], j["location"], j["posted_at"], j["text"])
                            if p and p.uid not in seen:
                                seen.add(p.uid)
                                postings.append(p)
                        if len(data["jobs"]) < data["page_size"] or (data["total"] or 0) <= pg * data["page_size"]:
                            break

        in_own_thread(crawl)
    return work


def scrape_jobstreet(ctx: dict, log: Log, force: bool = False) -> Iterator[Batch]:
    yield from run_board("jobstreet_search", ctx["settings"], log, jobstreet_work(ctx["settings"], log), force)
