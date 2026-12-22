"""Company job boards with public APIs, and the list of every source.

* greenhouse      – Greenhouse Job Board API (public, no auth)  developers.greenhouse.io/job-board.html
* lever           – Lever Postings API (public, no auth)        github.com/lever/postings-api
* ashby           – Ashby public Job Posting API                developers.ashbyhq.com/docs/public-job-posting-api
* smartrecruiters – SmartRecruiters Posting API (public)        developers.smartrecruiters.com

Singapore job portals are in portals.py; other company career sites (Workday, SuccessFactors, Workable,
Amazon) are in career_sites.py. Which companies are checked: companies.py and the Settings page.
Each `scrape_*` function yields Batch objects.
"""
from __future__ import annotations

from typing import Iterator

from .base import Posting, client, epoch_to_iso, html_to_text, iso_date, polite_get
from .career_sites import scrape_amazon, scrape_successfactors, scrape_workable, scrape_workday
from .common import Batch, Log, display_name, singapore_only
from .jobboards import scrape_indeed, scrape_linkedin
from .jobstreet import scrape_jobstreet
from .portals import (scrape_careersgov, scrape_email_alerts, scrape_gradsingapore, scrape_internsg,
                      scrape_mycareersfuture)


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
                        company=j.get("company_name") or company or display_name(slug),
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
                        company=display_name(slug),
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
                        company=display_name(slug),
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
            # With Singapore as the only location we read the company's whole Singapore list, so a posting that
            # is missing from it has closed. Otherwise we search for "intern" and can't tell.
            sg = singapore_only(ctx)
            query = {"country": "sg"} if sg else {"q": "intern"}
            b = Batch(source="smartrecruiters", board=f"smartrecruiters:{slug.lower()}", complete=sg)
            try:
                offset = 0
                while offset < 500:
                    r = polite_get(c, f"https://api.smartrecruiters.com/v1/companies/{slug}/postings",
                                   params={**query, "limit": 100, "offset": offset})
                    if r.status_code == 404:
                        b.error = f"{slug}: company not found"
                        break
                    r.raise_for_status()
                    data = r.json()
                    content = data.get("content") or []
                    for j in content:
                        loc = j.get("location") or {}
                        country = "Singapore" if loc.get("country") == "sg" else loc.get("country")
                        loc_s = ", ".join(dict.fromkeys(x for x in [loc.get("city"), loc.get("region"), country] if x))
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
                else:
                    b.complete = False  # more openings than we read
            except Exception as e:  # noqa: BLE001
                b.error = f"{slug}: {e}"
            yield b


SCRAPERS = {
    "mycareersfuture": scrape_mycareersfuture,
    "internsg": scrape_internsg,
    "careersgov": scrape_careersgov,
    "gradsingapore": scrape_gradsingapore,
    "greenhouse": scrape_greenhouse,
    "lever": scrape_lever,
    "ashby": scrape_ashby,
    "smartrecruiters": scrape_smartrecruiters,
    "workable": scrape_workable,
    "successfactors": scrape_successfactors,
    "amazon": scrape_amazon,
    "indeed_search": scrape_indeed,       # opt-in job boards (off by default)
    "linkedin_search": scrape_linkedin,
    "jobstreet_web": scrape_jobstreet,
    "email_alerts": scrape_email_alerts,  # after the others, so duplicates of their postings are left out
    "workday": scrape_workday,            # last: it is the slowest
}
