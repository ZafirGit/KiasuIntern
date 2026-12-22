"""Company coverage, company suggestions and job-alert email counts. No network: every site is faked.

Run:  python tests/test_companies.py
"""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["IHUB_DATA_DIR"] = tempfile.mkdtemp()  # never the real data folder

import json

import httpx

from app import contacts, db, gmail, scrapers
from app.scrapers import career_sites as CS, coverage, discover as D, email_alerts, sources
from app.scrapers.base import Posting
from app.scrapers.common import Batch
from app.scrapers.companies import SEED_COMPANIES, SUGGESTED
from app.settings import get_companies, get_settings, set_companies, update_settings

db.init_db()
CS.time.sleep = lambda s: None
ONLY = {k: [] for k in SEED_COMPANIES}


def add_job(company, title="Software Engineer Intern", source="internsg", matched='["software engineer intern"]'):
    n = db.query_one("SELECT COUNT(*) AS n FROM jobs")["n"]
    db.execute("INSERT INTO jobs(uid, source, company, title, url, matched_keywords, first_seen, last_seen) VALUES(?,?,?,?,?,?,?,?)",
               (f"t:{n}", source, company, title, "https://x.sg", matched, db.now_iso(), db.now_iso()))


def row(board):
    return db.query_one("SELECT * FROM board_status WHERE board=?", (board,))


def posting(title, board, loc="Singapore"):
    return Posting(uid=f"{board}:{title}", source="greenhouse", company="Kopi", title=title, url="https://x", location=loc, board=board,
                   description="d")


def test_coverage():
    set_companies({**ONLY, "greenhouse": ["Kopi", "gone"], "workday": ["a.wd1/X", "b.wd1/Y"]})
    good = Batch("greenhouse", "greenhouse:kopi", [posting("Software Engineer Intern", "greenhouse:kopi"), posting("Chef", "greenhouse:kopi"),
                                                   posting("Data Analyst Intern", "greenhouse:kopi", "London")])
    real = dict(sources.SCRAPERS)
    try:
        sources.SCRAPERS["greenhouse"] = lambda ctx, log: iter([good, Batch("greenhouse", "greenhouse:gone", error="gone: board not found")])
        sources.SCRAPERS["workday"] = lambda ctx, log: iter([Batch("workday", "workday:a.wd1/x", error="slow down",
                                                                  waiting=["workday:a.wd1/x", "workday:b.wd1/y"])])
        scrapers.run_scrape("test", only=["greenhouse", "workday"])
        r = row("greenhouse:kopi")
        assert (r["status"], r["jobs"], r["singapore"], r["matched"]) == ("ok", 3, 2, 1)
        assert row("greenhouse:gone")["status"] == "failed" and "not found" in row("greenhouse:gone")["message"]
        assert row("workday:b.wd1/y")["status"] == "waiting" and row("workday:b.wd1/y")["last_ok"] is None
        # A later failure keeps the numbers and the day it last worked.
        sources.SCRAPERS["greenhouse"] = lambda ctx, log: iter([Batch("greenhouse", "greenhouse:kopi", error="timed out")])
        scrapers.run_scrape("test", only=["greenhouse"])
        assert row("greenhouse:kopi")["status"] == "failed" and row("greenhouse:kopi")["matched"] == 1 and row("greenhouse:kopi")["last_ok"]
    finally:
        sources.SCRAPERS.update(real)
    o = coverage.overview(get_companies(), {**get_settings()["sources"], "amazon": False})
    st = {c["entry"]: c["status"] for c in o}
    assert st == {"Kopi": "failed", "gone": "failed", "a.wd1/X": "waiting", "b.wd1/Y": "waiting", "sg": "off"}, st
    assert o[0]["status"] == "failed"  # problems first
    db.execute("DELETE FROM jobs")


def test_detect_and_names():
    assert D.detect("https://job-boards.greenhouse.io/temus/jobs/1") == [("greenhouse", "temus")]
    assert D.detect('<script src="https://boards.greenhouse.io/embed/job_board/js?for=kopi">') == [("greenhouse", "kopi")]
    assert D.detect("https://apply.workable.com/activate-interactive-pte-ltd/j/ABC/") == [("workable", "activate-interactive-pte-ltd")]
    assert D.detect("https://razer.wd3.myworkdayjobs.com/en-US/Careers/job/x") == [("workday", "razer.wd3/Careers")]
    assert D.detect("https://www.linkedin.com/jobs/view/1 https://apply.workable.com/api/v1/x") == []
    assert D.same_company("FOMO Pay Pte. Ltd.", "fomo-pay-2") and D.same_company("ACTIVATE INTERACTIVE PTE LTD", "activate-interactive-pte-ltd")
    assert not D.same_company("Sea", "seagate") and not D.same_company("Atlas", "atlassian-careers-sg")


def test_find_and_approve():
    set_companies({**ONLY, "greenhouse": ["stripe"]})
    db.execute("DELETE FROM company_suggestions")
    for c in ("Kopi Systems Pte Ltd", "KOPI SYSTEMS PTE. LTD.", "Teh Labs", "Own Site Co", "Nothing Inc", "Stripe", "Best Recruit Agency", "DBS"):
        add_job(c)
    add_job("Not My Roles", matched="[]")
    names = D.candidates()
    assert sorted(names) == ["KOPI SYSTEMS PTE. LTD.", "Nothing Inc", "Own Site Co", "Teh Labs"], names
    asked = []

    def search(q, n=10):
        asked.append(q)
        u = {"Kopi": ["https://www.linkedin.com/company/kopi", "https://jobs.lever.co/unrelated/1", "https://job-boards.greenhouse.io/kopisystems/jobs/5"],
             "Teh": ["https://www.tehlabs.com/careers"], "Own": ["https://ownsite.com/careers"]}.get(q.split()[0], [])
        return [{"title": "", "url": x, "snippet": ""} for x in u]
    pages = {"https://www.tehlabs.com/careers": '<a href="https://jobs.ashbyhq.com/teh">Jobs</a>'}
    saved = contacts.web_search, contacts.search_provider, D._own_page, D.check
    checked = []
    contacts.web_search, contacts.search_provider = search, lambda: "tavily"
    D._own_page = lambda url: pages.get(url, "<p>email us</p>")
    D.check = lambda ats, slug, s: checked.append((ats, slug)) or {"interns": 1, "roles": 3, "example": "Data Intern"}
    try:
        r = D.run(50)
        assert r["error"] == "" and r["done"] == 4 and r["found"] == 2, r
        assert len(asked) == 4 and sorted(checked) == [("ashby", "teh"), ("greenhouse", "kopisystems")]
        got = {x["core"]: x["status"] for x in db.query("SELECT * FROM company_suggestions")}
        assert got["kopi systems"] == "suggested" and got["nothing"] == "none" and list(got.values()).count("manual") == 1, got
        assert D.candidates() == []                                      # nobody is looked up twice
        assert get_companies()["ashby"] == [], "nothing is added before you approve it"
        # The search service refusing stops the run and says why.
        add_job("Another One")
        contacts.web_search = lambda q, n=10: (_ for _ in ()).throw(RuntimeError("limit reached"))
        assert "limit reached" in D.run(50)["error"] and D.candidates() == ["Another One"]
        # "Slow down" isn't "nothing found": the company is looked up again another day.
        contacts.web_search = lambda q, n=10: [{"title": "", "url": "https://apply.workable.com/another-one", "snippet": ""}]
        D.check = lambda *a: (_ for _ in ()).throw(D.SlowDown("slow"))
        D.run(50)
        assert D.candidates() == ["Another One"]
    finally:
        contacts.web_search, contacts.search_provider, D._own_page, D.check = saved
    ids = {x["core"]: x["id"] for x in db.query("SELECT * FROM company_suggestions")}
    assert D.decide([ids["kopi systems"]], True) == 1 and D.decide([ids["teh labs"]], False) == 1
    assert get_companies()["greenhouse"] == ["kopisystems", "stripe"] and get_companies()["ashby"] == []
    assert D.suggestions()["suggested"] == []
    db.execute("DELETE FROM jobs")


def test_check_counts():
    p = [posting("Software Engineer Intern", "b"), posting("Data Analyst", "b"), posting("Senior Data Analyst", "b"),
         posting("Chef Intern", "b"), posting("Software Engineer Intern", "b", "Tokyo")]
    real = sources.SCRAPERS["greenhouse"]
    sources.SCRAPERS["greenhouse"] = lambda ctx, log: iter([Batch("greenhouse", "greenhouse:x", p)])
    try:
        assert D.check("greenhouse", "x", get_settings()) == {"interns": 1, "roles": 2, "example": "Software Engineer Intern"}
    finally:
        sources.SCRAPERS["greenhouse"] = real


def test_seed_list():
    assert len(SUGGESTED) == 50 and len({s[:2] for s in SUGGESTED}) == 50
    for ats, slug, name, interns, roles, example in SUGGESTED:
        assert slug.lower() not in [x.lower() for x in SEED_COMPANIES[ats]] and roles >= max(1, interns) and example and name
    set_companies({k: list(v) for k, v in SEED_COMPANIES.items()})
    db.execute("DELETE FROM company_suggestions")
    D.seed()
    s = D.suggestions()["suggested"]
    assert len(s) == 50 and s[0]["interns"] >= s[-1]["interns"]
    D.decide([s[0]["id"]], False)
    D.decide([x["id"] for x in s[1:]], True)
    D.seed()  # the next start must not bring back what you hid or added
    assert D.suggestions()["suggested"] == [] and sum(map(len, get_companies().values())) == sum(map(len, SEED_COMPANIES.values())) + 49


def test_career_site_fixes():
    p = CS._sf_posting("careers.nets.com.sg", "/job/x/1/", "Intern", "Braddell, SG")
    assert p.location == "Braddell, Singapore"
    assert CS._sf_posting("h", "/job/x/1/", "I", "Singapore, SG").location == "Singapore" and CS._sf_posting("h", "/j/1/", "I", "Hamburg, DE").location == "Hamburg, DE"

    def page(start):  # a site that shows 10 jobs per page
        rows = "".join(f'<tr class="data-row"><td><a class="jobTitle-link" href="/job/a/{i}/">Intern {i}</a></td><td class="jobLocation">Singapore, SG</td></tr>'
                       for i in range(start, min(start + 10, 23)))
        return httpx.Response(200, text=f"<table>{rows}</table>", request=httpx.Request("GET", "https://h"))
    real = CS.polite_get
    CS.polite_get = lambda c, url, **kw: page(kw["params"]["startrow"])
    try:
        b = Batch("successfactors", "successfactors:h")
        assert CS._sf_search(None, "h", b) and len(b.postings) == 23 and b.complete
    finally:
        CS.polite_get = real


def test_workable_slows_down():
    calls = []

    class C:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def get(self, url, **kw):
            calls.append(url.rsplit("/", 1)[-1])
            return httpx.Response(429 if calls[-1] == limited else 200, json={"name": "N", "jobs": []}, request=httpx.Request("GET", url))
    real, limited = CS.client, "b"
    CS.client = C
    ctx = {"settings": get_settings(), "boards": {"workable": ["a", "b", "c"]}}
    try:
        out = list(CS.scrape_workable(ctx, lambda m: None))
        assert calls == ["a", "b"] and out[-1].waiting == ["workable:b", "workable:c"] and "slow down" in out[-1].error
        limited = ""
        calls.clear()
        assert not any(b.error for b in CS.scrape_workable(ctx, lambda m: None)) and calls == ["b", "c", "a"]  # those go first
    finally:
        CS.client = real


def test_alert_counts():
    li = '<table><tr><td><a href="https://www.linkedin.com/comm/jobs/view/4012345678">Data Analyst Intern</a><p>Kopi · Singapore</p></td></tr></table>'
    msgs = {"1": {"from_email": "jobalerts-noreply@linkedin.com", "html": li, "text": ""},
            "2": {"from_email": "news@linkedin.com", "html": "<p>hello</p>", "text": "hello"},
            "3": {"from_email": "noreply@e.jobstreet.com", "html": '<a href="https://click.example/xyz">Job</a>', "text": "Job"}}
    saved = gmail.search_ids, gmail.read_message
    gmail.search_ids, gmail.read_message = (lambda q, limit=0: list(msgs)), (lambda i: msgs[i])
    try:
        out = email_alerts.scrape({"settings": get_settings()}, lambda m: None)
    finally:
        gmail.search_ids, gmail.read_message = saved
    assert [p.uid for p in out] == ["linkedin:4012345678"]
    c = json.loads(db.query_one("SELECT counts FROM source_status WHERE source='email_alerts'")["counts"])
    assert c["linkedin"] == {"emails": 2, "with_jobs": 1, "jobs": 1} and c["jobstreet"] == {"emails": 1, "with_jobs": 0, "jobs": 0}


def test_routes():
    from fastapi.testclient import TestClient
    from app import main
    c = TestClient(main.app)  # no lifespan: no scheduler, no scrape
    r = c.get("/api/coverage").json()
    assert r["companies"] and "connected" in r["gmail"] and r["searches"]
    assert c.post("/api/companies/suggestions", json={"ids": [1], "action": "x"}).status_code == 400
    assert c.get("/settings").status_code == 200 and "Company coverage" in c.get("/settings").text
    if not gmail.connected():
        assert c.post("/api/job_boards/run", json={"source": "email_alerts"}).status_code == 400


if __name__ == "__main__":
    test_coverage(); test_detect_and_names(); test_find_and_approve(); test_check_counts(); test_seed_list()
    test_career_site_fixes(); test_workable_slows_down(); test_alert_counts(); test_routes()
    print("all tests passed")
