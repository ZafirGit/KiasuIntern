"""Job sources. Every source here is a public, documented or openly published feed:

* simplify        – community internship lists on GitHub (SimplifyJobs, MIT licence)
* greenhouse      – Greenhouse Job Board API (public, no auth)  developers.greenhouse.io/job-board.html
* lever           – Lever Postings API (public, no auth)        github.com/lever/postings-api
* ashby           – Ashby public Job Posting API                developers.ashbyhq.com/docs/public-job-posting-api
* smartrecruiters – SmartRecruiters Posting API (public)        developers.smartrecruiters.com
* mycareersfuture – Singapore government job portal search API (public, used by its own website)

We deliberately do NOT scrape LinkedIn, Indeed, Glassdoor or JobStreet: their terms
forbid automated collection. Requests are low-volume, once a day, with a delay.
Each `scrape_*` function yields Batch objects.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterator

import httpx

from .base import (Posting, canonical_uid, client, epoch_to_iso, html_to_text, iso_date,
                   polite_get, ats_from_url)


@dataclass
class Batch:
    source: str
    board: str | None              # e.g. "greenhouse:stripe"; None for aggregate feeds
    postings: list[Posting] = field(default_factory=list)
    error: str | None = None
    complete: bool = True          # True if this batch is the full board (lets us detect closures)


Log = Callable[[str], None]

SIMPLIFY_FEEDS = [
    "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json",
    "https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json",
]


# ------------------------------------------------------------------ Simplify
def scrape_simplify(ctx: dict, log: Log) -> Iterator[Batch]:
    seen: set[str] = set()
    with client() as c:
        for feed in SIMPLIFY_FEEDS:
            b = Batch(source="simplify", board=None, complete=False)
            try:
                r = polite_get(c, feed)
                r.raise_for_status()
                rows = r.json()
            except Exception as e:  # noqa: BLE001
                b.error = f"{feed}: {e}"
                yield b
                continue
            for x in rows:
                if not x.get("is_visible", True):
                    continue
                fid = str(x.get("id"))
                if fid in seen:
                    continue
                seen.add(fid)
                url = x.get("url") or ""
                b.postings.append(Posting(
                    uid=canonical_uid(url, f"simplify:{fid}"),
                    source="simplify",
                    external_id=fid,
                    company=x.get("company_name") or "",
                    title=x.get("title") or "",
                    url=url, apply_url=url,
                    location="; ".join(x.get("locations") or []),
                    category=x.get("category") or "",
                    terms=[t for t in (x.get("terms") or []) if t and t != "N/A"],
                    posted_at=epoch_to_iso(x.get("date_posted")),
                    active=bool(x.get("active", True)),
                ))
            log(f"simplify: {len(rows)} listings in feed")
            yield b


def discover_companies(ctx: dict) -> dict[str, list[str]]:
    """Find ATS board slugs that appear in the Simplify feed (most frequent first)."""
    from collections import Counter
    counts: dict[str, Counter] = {"greenhouse": Counter(), "lever": Counter(), "ashby": Counter(), "smartrecruiters": Counter()}
    for p in ctx.get("_simplify_postings", []):
        a = ats_from_url(p.url)
        if a and a[1] and a[0] in counts:
            counts[a[0]][a[1]] += 1
    cap = int(ctx["settings"].get("max_discovered_per_ats") or 150)
    return {k: [s for s, _ in v.most_common(cap)] for k, v in counts.items()}


# ---------------------------------------------------------------- Greenhouse
def scrape_greenhouse(ctx: dict, log: Log) -> Iterator[Batch]:
    with client() as c:
        for slug in ctx["boards"].get("greenhouse", []):
            b = Batch(source="greenhouse", board=f"greenhouse:{slug.lower()}")
            try:
                r = polite_get(c, f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
                if r.status_code == 404:
                    b.error = f"{slug}: board not found"
                    yield b
                    continue
                r.raise_for_status()
                data = r.json()
                company = data.get("meta", {}).get("company_name") if isinstance(data.get("meta"), dict) else None
                for j in data.get("jobs", []):
                    jid = str(j.get("id"))
                    b.postings.append(Posting(
                        uid=f"greenhouse:{jid}", source="greenhouse", board=b.board, external_id=jid,
                        company=j.get("company_name") or company or slug.title(),
                        title=j.get("title") or "",
                        url=j.get("absolute_url") or f"https://job-boards.greenhouse.io/{slug}/jobs/{jid}",
                        apply_url=j.get("absolute_url") or "",
                        location=(j.get("location") or {}).get("name", ""),
                        posted_at=iso_date(j.get("first_published") or j.get("updated_at")),
                    ))
            except Exception as e:  # noqa: BLE001
                b.error = f"{slug}: {e}"
            yield b


def greenhouse_description(slug: str, jid: str) -> str:
    with client() as c:
        if not slug:
            return ""
        r = c.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{jid}")
        if r.status_code != 200:
            return ""
        return html_to_text(r.json().get("content", ""))


# --------------------------------------------------------------------- Lever
def scrape_lever(ctx: dict, log: Log) -> Iterator[Batch]:
    with client() as c:
        for slug in ctx["boards"].get("lever", []):
            b = Batch(source="lever", board=f"lever:{slug.lower()}")
            try:
                r = polite_get(c, f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
                if r.status_code == 404:
                    b.error = f"{slug}: board not found"
                    yield b
                    continue
                r.raise_for_status()
                for j in r.json():
                    cats = j.get("categories") or {}
                    desc = j.get("descriptionPlain") or ""
                    for lst in j.get("lists") or []:
                        desc += f"\n\n{lst.get('text', '')}\n" + html_to_text(lst.get("content", ""))
                    if j.get("additionalPlain"):
                        desc += "\n\n" + j["additionalPlain"]
                    b.postings.append(Posting(
                        uid=f"lever:{j.get('id')}", source="lever", board=b.board, external_id=j.get("id"),
                        company=slug.replace("-", " ").title(),
                        title=j.get("text") or "",
                        url=j.get("hostedUrl") or "", apply_url=j.get("applyUrl") or j.get("hostedUrl") or "",
                        location=cats.get("location") or ", ".join(cats.get("allLocations") or []),
                        category=cats.get("team") or "",
                        description=desc.strip(),
                        posted_at=epoch_to_iso(j.get("createdAt")),
                    ))
            except Exception as e:  # noqa: BLE001
                b.error = f"{slug}: {e}"
            yield b


# --------------------------------------------------------------------- Ashby
def scrape_ashby(ctx: dict, log: Log) -> Iterator[Batch]:
    with client() as c:
        for slug in ctx["boards"].get("ashby", []):
            b = Batch(source="ashby", board=f"ashby:{slug.lower()}")
            try:
                r = polite_get(c, f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
                if r.status_code == 404:
                    b.error = f"{slug}: board not found"
                    yield b
                    continue
                r.raise_for_status()
                for j in r.json().get("jobs", []):
                    if j.get("isListed") is False:
                        continue
                    locs = [j.get("location") or ""] + [
                        (s.get("location") or "") for s in (j.get("secondaryLocations") or []) if isinstance(s, dict)]
                    b.postings.append(Posting(
                        uid=f"ashby:{str(j.get('id')).lower()}", source="ashby", board=b.board, external_id=j.get("id"),
                        company=slug.replace("-", " ").title(),
                        title=j.get("title") or "",
                        url=j.get("jobUrl") or "", apply_url=j.get("applyUrl") or j.get("jobUrl") or "",
                        location="; ".join(x for x in locs if x),
                        category=j.get("department") or j.get("team") or "",
                        description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml") or ""),
                        posted_at=iso_date(j.get("publishedAt")),
                    ))
            except Exception as e:  # noqa: BLE001
                b.error = f"{slug}: {e}"
            yield b


# ----------------------------------------------------------- SmartRecruiters
def scrape_smartrecruiters(ctx: dict, log: Log) -> Iterator[Batch]:
    with client() as c:
        for slug in ctx["boards"].get("smartrecruiters", []):
            # We query with q=intern, so this is not the full board: don't infer closures.
            b = Batch(source="smartrecruiters", board=f"smartrecruiters:{slug.lower()}", complete=False)
            try:
                offset = 0
                while offset < 500:
                    r = polite_get(c, f"https://api.smartrecruiters.com/v1/companies/{slug}/postings",
                                   params={"q": "intern", "limit": 100, "offset": offset})
                    if r.status_code == 404:
                        b.error = f"{slug}: company not found"
                        break
                    r.raise_for_status()
                    data = r.json()
                    content = data.get("content") or []
                    for j in content:
                        loc = j.get("location") or {}
                        loc_s = ", ".join(x for x in [loc.get("city"), loc.get("region"), loc.get("country")] if x)
                        if loc.get("remote"):
                            loc_s = (loc_s + " (Remote)").strip()
                        jid = str(j.get("id"))
                        b.postings.append(Posting(
                            uid=f"smartrecruiters:{jid}", source="smartrecruiters", board=b.board, external_id=jid,
                            company=(j.get("company") or {}).get("name") or slug,
                            title=j.get("name") or "",
                            url=f"https://jobs.smartrecruiters.com/{slug}/{jid}",
                            apply_url=f"https://jobs.smartrecruiters.com/{slug}/{jid}",
                            location=loc_s,
                            category=(j.get("function") or {}).get("label", "") if isinstance(j.get("function"), dict) else "",
                            posted_at=iso_date(j.get("releasedDate")),
                        ))
                    offset += len(content)
                    if not content or offset >= int(data.get("totalFound") or 0):
                        break
            except Exception as e:  # noqa: BLE001
                b.error = f"{slug}: {e}"
            yield b


# ------------------------------------------------------------ MyCareersFuture
MCF_SEARCH = "https://api.mycareersfuture.gov.sg/v2/search"


def _mcf_queries(settings: dict) -> list[str]:
    """Turn the keyword list into a handful of distinct searches."""
    qs = []
    for kw in settings.get("keywords", []):
        q = kw.lower().replace("internship", "intern").strip()
        if "intern" not in q:
            q += " intern"
        if q not in qs:
            qs.append(q)
    return qs[:30]


def _mcf_posted(meta: dict) -> str | None:
    """newPostingDate is date-only; createdAt has the exact time. Use createdAt when it is the same day."""
    new = iso_date(meta.get("newPostingDate") or meta.get("originalPostingDate"))
    created = iso_date(meta.get("createdAt"))
    if created and (not new or created[:10] == new[:10]):
        return created
    return new


def scrape_mycareersfuture(ctx: dict, log: Log) -> Iterator[Batch]:
    b = Batch(source="mycareersfuture", board=None, complete=False)
    errors = []
    seen = set()
    with client() as c:
        for q in _mcf_queries(ctx["settings"]):
            try:
                import time
                time.sleep(0.5)
                r = c.post(MCF_SEARCH, params={"limit": 100, "page": 0},
                           json={"sessionId": "", "search": q, "categories": [], "employmentTypes": [],
                                 "postingCompany": [], "sortBy": ["new_posting_date"]})
                if r.status_code != 200:  # older public endpoint
                    r = c.get("https://api.mycareersfuture.gov.sg/v2/jobs",
                              params={"search": q, "limit": 100, "page": 0, "sortBy": "new_posting_date"})
                if r.status_code != 200:
                    errors.append(f"'{q}': HTTP {r.status_code}")
                    continue
                for j in r.json().get("results", []):
                    uuid = j.get("uuid")
                    if not uuid or uuid in seen:
                        continue
                    seen.add(uuid)
                    meta = j.get("metadata") or {}
                    addr = j.get("address") or {}
                    loc = "Singapore"
                    if addr.get("isOverseas"):
                        loc = addr.get("overseasCountry") or "Overseas"
                    url = meta.get("jobDetailsUrl") or f"https://www.mycareersfuture.gov.sg/job/{uuid}"
                    b.postings.append(Posting(
                        uid=f"mcf:{uuid}", source="mycareersfuture", external_id=uuid,
                        company=((j.get("postedCompany") or {}).get("name") or
                                 (j.get("hiringCompany") or {}).get("name") or ""),
                        title=j.get("title") or "",
                        url=url, apply_url=url,
                        location=loc,
                        category=", ".join(x.get("category", "") for x in (j.get("categories") or []) if isinstance(x, dict)),
                        description=html_to_text(j.get("description") or ""),
                        posted_at=_mcf_posted(meta),
                        deadline=iso_date(meta.get("expiryDate")),
                    ))
            except httpx.HTTPError as e:
                errors.append(f"'{q}': {e}")
    if errors and not b.postings:
        b.error = "; ".join(errors[:3])
    elif errors:
        log(f"mycareersfuture: {len(errors)} searches failed, e.g. {errors[0]}")
    yield b


SCRAPERS = {
    "simplify": scrape_simplify,
    "greenhouse": scrape_greenhouse,
    "lever": scrape_lever,
    "ashby": scrape_ashby,
    "smartrecruiters": scrape_smartrecruiters,
    "mycareersfuture": scrape_mycareersfuture,
}
