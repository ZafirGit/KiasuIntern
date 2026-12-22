"""Opt-in job boards (LinkedIn + Indeed via JobSpy, JobStreet). No network: the sites are faked.

Run:  python tests/test_boards.py
"""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["IHUB_DATA_DIR"] = tempfile.mkdtemp()  # never the real data folder

import json
import types
from datetime import date, datetime, timedelta, timezone

from app import db, scrapers
from app.scrapers import jobboards as JB
from app.scrapers import sources
from app.settings import get_settings, update_settings

db.init_db()
JB.pause = lambda: None   # no real waiting in tests
WAITS = []


def settings_with(**src):
    s = get_settings()
    s["sources"] = {k: False for k in s["sources"]}
    s["sources"].update(src)
    return update_settings({"sources": s["sources"]})


# ------------------------------------------------------------------ fake JobSpy
class FakeDF:
    def __init__(self, rows, errors=None):
        self.rows, self.attrs = rows, {"errors": errors or {}, "warnings": {}}

    def to_dict(self, orient):
        return self.rows


CALLS = []
BEHAVIOUR = {"linkedin": "ok", "indeed": "ok"}


def fake_scrape_jobs(site_name, search_term, **kw):
    site = site_name[0]
    CALLS.append((site, search_term, kw))
    assert "proxies" not in kw and "cookies" not in kw and "user_agent" not in kw  # logged-out, nothing hidden
    if BEHAVIOUR[site] == "blocked":
        return FakeDF([], {site: "response status code 429 (blocked: use a proxy)"})
    if BEHAVIOUR[site] == "crash":
        raise RuntimeError("site changed")
    sg = {"city": "Singapore", "state": None, "country": "singapore"}
    if site == "linkedin":
        rows = [
            {"job_url": "https://www.linkedin.com/jobs/view/4012345678", "title": "Software Engineer Intern",
             "company": "Kopi Systems", "location": sg, "date_posted": date(2026, 12, 20), "description": None},
            {"job_url": "https://www.linkedin.com/jobs/view/4099999999", "title": "Software Engineer Intern",
             "company": "Kopi Systems Pte Ltd", "location": sg, "date_posted": date(2026, 12, 19), "description": None},
            {"job_url": "https://www.linkedin.com/jobs/view/4011111111", "title": "Marketing Intern",
             "company": "Hawker Data", "location": {"city": "Kuala Lumpur", "country": "malaysia"},
             "date_posted": float("nan"), "description": None},
        ]
    else:
        rows = [{"job_url": "https://sg.indeed.com/viewjob?jk=0123456789abcdef", "title": "Data Analyst Intern",
                 "company": "Orchid Bank", "location": sg, "date_posted": date(2026, 12, 18),
                 "description": "## About\n" + "Work with **data** every day. " * 60}]
    return FakeDF(rows)


sys.modules["jobspy"] = types.SimpleNamespace(scrape_jobs=fake_scrape_jobs)
sys.modules["jobspy.linkedin"] = types.SimpleNamespace(LinkedIn=type("LinkedIn", (), {"delay": (3, 7)}))


def test_helpers():
    assert JB.snippet("a " * 600).endswith("…") and len(JB.snippet("a " * 600)) == JB.SNIPPET
    assert JB.job_key("https://www.linkedin.com/jobs/view/software-intern-at-x-4012345678?trk=1") == ("linkedin", "4012345678")
    assert JB.job_key("https://sg.indeed.com/viewjob?jk=0123456789abcdef&from=x") == ("indeed", "0123456789abcdef")
    assert JB.job_key("https://sg.jobstreet.com/job/81234567?type=standard") == ("jobstreet", "81234567")
    assert JB.job_key("https://example.com/job/1") is None
    p = JB.posting_from_jobspy({"job_url": "https://www.linkedin.com/jobs/view/4012345678", "title": " Intern ",
                                "company": "X", "location": {"city": "Singapore", "country": "singapore"},
                                "date_posted": date(2026, 12, 20)})
    assert (p.uid, p.source, p.location, p.posted_at, p.title) == \
        ("linkedin:4012345678", "linkedin_search", "Singapore", "2026-12-20", "Intern")
    c = JB.conf({"job_boards": {"max_pages": 50, "min_hours": 0.1, "searches": ["", "a"]}})
    assert c["max_pages"] == 5 and c["min_hours"] == 2 and c["searches"] == ["a"]  # caps can't be turned off


def test_jobspy_run():
    s = settings_with(indeed_search=True, linkedin_search=True)
    # The same LinkedIn job already came in through an alert email: it must merge, not duplicate.
    db.execute("INSERT INTO jobs(uid, source, company, title, url, location, first_seen, last_seen, source_active) "
               "VALUES('linkedin:4012345678','linkedin','Kopi Systems','Software Engineer Intern',"
               "'https://www.linkedin.com/jobs/view/4012345678/','Singapore',?,?,1)", (db.now_iso(), db.now_iso()))
    CALLS.clear()
    summary = scrapers.run_scrape("test", only=["indeed_search", "linkedin_search"])
    src = {k: sum((v[k] for v in summary["sources"].values()), type(v0[k])()) for v0 in [summary["sources"]["indeed_search"]] for k in ("errors", "new")}
    rows = db.query("SELECT uid, source, company, title, posted_at, description FROM jobs ORDER BY uid")
    uids = [r["uid"] for r in rows]
    assert uids == ["indeed:0123456789abcdef", "linkedin:4012345678"], uids  # KL dropped, company+title duplicate dropped
    assert rows[1]["source"] == "linkedin"                                  # the alert email's row, kept as it was
    ind = rows[0]
    assert ind["source"] == "indeed_search" and ind["posted_at"] == "2026-12-18"
    assert len(ind["description"]) <= JB.SNIPPET and "**" not in ind["description"] and "##" not in ind["description"]
    searches = get_settings()["job_boards"]["searches"]
    assert [c[1] for c in CALLS if c[0] == "linkedin"] == searches
    li = [c[2] for c in CALLS if c[0] == "linkedin"][0]
    assert li["location"] == "Singapore" and li["results_wanted"] == 20 and li["fetch_description"] is False
    st = {b["board"]: b for b in JB.overview(get_settings())}
    assert st["linkedin_search"]["status"] == "ok" and st["indeed_search"]["status"] == "ok"
    assert st["linkedin_search"]["counts"] == {t: 3 for t in searches}
    assert st["jobstreet_search"]["status"] == "never" and not st["jobstreet_search"]["enabled"]
    assert src["errors"] == [] and src["new"] == 1

    # A second run straight away is skipped: at most every few hours.
    CALLS.clear()
    scrapers.run_scrape("test", only=["indeed_search", "linkedin_search"])
    assert CALLS == [] and st["linkedin_search"]["next_allowed"]


def test_blocked_and_crash():
    settings_with(indeed_search=True, linkedin_search=True)
    db.execute("DELETE FROM source_status")
    BEHAVIOUR.update(linkedin="blocked", indeed="crash")
    CALLS.clear()
    summary = scrapers.run_scrape("test", only=["indeed_search", "linkedin_search"])  # must not raise
    st = {b["board"]: b for b in JB.overview(get_settings())}
    assert st["linkedin_search"]["status"] == "blocked" and "429" in st["linkedin_search"]["message"]
    assert len([c for c in CALLS if c[0] == "linkedin"]) == 1          # stopped at the first block
    assert st["indeed_search"]["status"] == "failed" and "site changed" in st["indeed_search"]["message"]
    assert summary["sources"]["linkedin_search"]["errors"][0].startswith("blocked") and len(summary["sources"]["indeed_search"]["errors"]) == 1
    # Blocked boards wait 24 hours, not the usual 4.
    nxt = datetime.fromisoformat(st["linkedin_search"]["next_allowed"])
    assert nxt - datetime.now(timezone.utc) > timedelta(hours=23)
    # Not installed: a clear status, no crash.
    saved = sys.modules.pop("jobspy")
    db.execute("DELETE FROM source_status")
    sys.modules["jobspy"] = None  # makes "from jobspy import ..." raise ImportError
    scrapers.run_scrape("test", only=["indeed_search", "linkedin_search"])
    assert JB.get_status("linkedin_search")["status"] == "not_installed"
    sys.modules["jobspy"] = saved
    BEHAVIOUR.update(linkedin="ok", indeed="ok")


def test_off_by_default():
    from app.settings import DEFAULTS
    for board in scrapers.BOARD_SOURCES:
        assert DEFAULTS["sources"][board] is False
        assert list(sources.SCRAPERS).index(board) < list(sources.SCRAPERS).index("email_alerts")


def test_separate_switches():
    """Indeed can run on its own, and the old shared switch is carried over once."""
    settings_with(indeed_search=True)
    db.execute("DELETE FROM source_status")
    CALLS.clear()
    scrapers.run_scrape("test")
    assert {c[0] for c in CALLS} == {"indeed"}

    from app.settings import upgrade
    def stored(**src):
        db.execute("DELETE FROM settings")
        db.execute("INSERT INTO settings(key, value) VALUES('settings', ?)", (json.dumps({"sources": src, "keywords": ["x intern"]}),))
        upgrade()
        return get_settings()
    s = stored(jobspy=True, jobstreet_web=True, greenhouse=False)
    assert s["sources"]["indeed_search"] and not s["sources"]["linkedin_search"] and not s["sources"]["jobstreet_web"]
    assert s["sources"]["greenhouse"] is False and s["keywords"] == ["x intern"]
    update_settings({"sources": {**s["sources"], "linkedin_search": True}})
    upgrade()  # only once: turning LinkedIn on again sticks
    assert get_settings()["sources"]["linkedin_search"] is True
    assert not stored(jobspy=False)["sources"]["indeed_search"]
    db.execute("DELETE FROM settings")


# ------------------------------------------------------------------ JobStreet (fake browser page)
from app.agent import browser as BR
from app.scrapers import jobstreet as JS


def apollo(jobs, total):
    """The shape of window.SEEK_APOLLO_DATA on a JobStreet search page (seen 21 Dec 2026), cut down."""
    data = {"ROOT_QUERY": {"__typename": "Query", 'featureFlags({"x":1})': [],
                           'jobSearchV7({"params":{}})': {
                               "__typename": "JobSearchV7SearchResponse",
                               "results": {"jobs": [], "pagination": {}},
                               "metadata": {"sol": {"pageSize": 30, "pageNumber": 1, "totalJobCount": total}}}}}
    res = data["ROOT_QUERY"]['jobSearchV7({"params":{}})']["results"]["jobs"]
    for i, (jid, title, org, place) in enumerate(jobs):
        data[f"JobSearchV7JobOrganisation:{i}"] = {"name": org}
        data[f"JobSearchV7JobLocation:{i}"] = {"displayName": {"text": place}}
        res.append({"id": jid, "title": title, "abstract": "Build things. " * 80,
                    "advertiser": {"name": org.upper() + " PTE. LTD."},
                    "organisation": {"__ref": f"JobSearchV7JobOrganisation:{i}"},
                    "location": {"__ref": f"JobSearchV7JobLocation:{i}"},
                    "listedAt": {"dateTimeUtc": "2026-12-20T06:47:54.000Z"}})
    return data


class FakePage:
    def __init__(self, pages, status=200, title="Jobs | Jobstreet"):
        self.pages, self.status, self._title, self.urls = pages, status, title, []

    def goto(self, url, **kw):
        self.urls.append(url)
        return types.SimpleNamespace(status=self.status)

    def wait_for_function(self, js, timeout=0):
        if self.status != 200 or not self.pages:
            raise TimeoutError("no data")

    def title(self):
        return self._title

    def locator(self, sel):
        return types.SimpleNamespace(count=lambda: 0)

    def evaluate(self, js):
        return self.pages[min(len(self.urls), len(self.pages)) - 1]


def use_page(page):
    from contextlib import contextmanager

    @contextmanager
    def fake():
        yield page
    BR.launch_headless = fake
    BR.in_own_thread = lambda fn: fn()


def test_jobstreet_parse():
    d = JS.parse_results(apollo([("96570639", "Software Engineer Intern", "ByteDance", "Singapore")], 1587))
    assert d["total"] == 1587 and d["page_size"] == 30
    j = d["jobs"][0]
    assert j == {"url": "https://sg.jobstreet.com/job/96570639", "title": "Software Engineer Intern", "company": "ByteDance",
                 "location": "Singapore", "posted_at": "2026-12-20T06:47:54+00:00", "text": j["text"]}
    try:
        JS.parse_results({"ROOT_QUERY": {}})
        raise AssertionError("should fail")
    except ValueError as e:
        assert "layout" in str(e)
    assert JS.search_url("Software Engineer Intern!", 1, 72) == "https://sg.jobstreet.com/software-engineer-intern-jobs?daterange=3"
    assert JS.search_url("data intern", 2, 24) == "https://sg.jobstreet.com/data-intern-jobs?daterange=1&page=2"


def test_jobstreet_run():
    settings_with(jobstreet_web=True)
    db.execute("DELETE FROM source_status")
    update_settings({"job_boards": {"searches": ["software engineer intern"], "max_pages": 2, "min_hours": 4, "hours_old": 72}})
    many = [(str(90000000 + i), f"Software Engineer Intern {i}", "Lion City Robotics", "Singapore") for i in range(30)]
    page = FakePage([apollo(many, 31), apollo([("91000000", "Data Science Intern", "Sentosa AI", "Central Region, Singapore")], 31)])
    use_page(page)
    summary = scrapers.run_scrape("test", only=["jobstreet_web"])
    assert len(page.urls) == 2 and page.urls[1].endswith("&page=2")               # page cap respected
    st = JB.get_status("jobstreet_search")
    assert st["status"] == "ok" and st["counts"] == {"software engineer intern": {"found": 31, "total": 31}}
    row = db.query_one("SELECT * FROM jobs WHERE uid='jobstreet:91000000'")
    assert row["source"] == "jobstreet_search" and row["company"] == "Sentosa AI"
    assert row["posted_at"] == "2026-12-20T06:47:54+00:00" and len(row["description"]) <= JB.SNIPPET
    assert summary["sources"]["jobstreet_web"]["errors"] == []

    # Blocked (403): logged, status shown, skipped for a day, the run still finishes.
    db.execute("DELETE FROM source_status")
    use_page(FakePage([], status=403))
    summary = scrapers.run_scrape("test", only=["jobstreet_web"])
    assert JB.get_status("jobstreet_search")["status"] == "blocked"
    assert summary["sources"]["jobstreet_web"]["errors"] == ["blocked: HTTP 403"]
    # A bot-check page that answers 200.
    db.execute("DELETE FROM source_status")
    use_page(FakePage([], status=200, title="Just a moment..."))
    scrapers.run_scrape("test", only=["jobstreet_web"])
    assert JB.get_status("jobstreet_search")["status"] == "blocked"
    # Layout changed: "failed", with a message saying where to look.
    db.execute("DELETE FROM source_status")
    use_page(FakePage([{"ROOT_QUERY": {}}]))
    scrapers.run_scrape("test", only=["jobstreet_web"])
    st = JB.get_status("jobstreet_search")
    assert st["status"] == "failed" and "layout" in st["message"]


def test_other_sources_unaffected():
    """A blocked board never stops the other sources in the same run."""
    s = settings_with(indeed_search=True, linkedin_search=True, jobstreet_web=True)
    db.execute("DELETE FROM source_status")
    use_page(FakePage([], status=403))
    BEHAVIOUR.update(linkedin="ok", indeed="ok")
    summary = scrapers.run_scrape("test")
    assert JB.get_status("jobstreet_search")["status"] == "blocked"
    assert JB.get_status("linkedin_search")["status"] == "ok" and JB.get_status("indeed_search")["status"] == "ok"
    assert "fatal" not in summary


if __name__ == "__main__":
    test_helpers(); test_jobspy_run(); test_blocked_and_crash(); test_off_by_default(); test_separate_switches()
    test_jobstreet_parse(); test_jobstreet_run(); test_other_sources_unaffected()
    print("all tests passed")
