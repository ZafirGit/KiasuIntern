"""Tracker, Gmail replies, Singapore sources. No network: Gmail and web pages are faked.

Run:  python tests/test_tracker.py
"""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["IHUB_DATA_DIR"] = tempfile.mkdtemp()  # never the real data folder

import base64
import json
from datetime import date, datetime, timedelta, timezone

from app import applications, db, documents, gmail, notify, scrapers
from app.scrapers import career_sites, common, email_alerts, portals
from app.scrapers.base import Posting
from app.settings import DEFAULTS as D, get_companies, get_settings
from app.matching import match_keywords

db.init_db()
toasts = []
notify.toast = lambda title, body, path="/applications": toasts.append((title, body, path)) or True


def _job(uid="t:1", company="Shopee Singapore Pte. Ltd.", title="Software Engineer Intern", **kw):
    scrapers._upsert(Posting(uid=uid, source="greenhouse", company=company, title=title, url="https://example.com/" + uid, **kw), ["x"])
    return db.query_one("SELECT * FROM jobs WHERE uid=?", (uid,))


def _reset():
    for t in ("mail_messages", "application_events", "applications", "jobs"):
        db.execute(f"DELETE FROM {t}")
    db.execute("DELETE FROM settings WHERE key='gmail_state'")
    gmail._seen_ids.clear()
    toasts.clear()


# ------------------------------------------------------------- bug fixes
def test_hand_set_dates_survive_a_scrape():
    _reset()
    j = _job(description="Internship period: 12 May 2027 to 15 August 2027.")
    db.execute("UPDATE jobs SET period_start='2027-06-01', period_end='2027-07-31', period_basis='set by you' WHERE id=?", (j["id"],))
    _job(description="Internship period: 1 Jan 2027 to 30 April 2027.")
    scrapers.refresh_period("t:1")
    j = db.query_one("SELECT * FROM jobs WHERE uid='t:1'")
    assert (j["period_start"], j["period_end"]) == ("2027-06-01", "2027-07-31")


def test_exact_time_kept_unless_reposted():
    _reset()
    _job(posted_at="2026-12-10T03:00:00+00:00")
    assert _job(posted_at="2026-12-10")["posted_at"] == "2026-12-10T03:00:00+00:00"
    assert _job(posted_at="2026-12-18")["posted_at"] == "2026-12-18"


def test_mcf_exact_time():
    f = portals.mcf_posted
    assert f({"newPostingDate": "2026-12-16", "createdAt": "2026-12-16T06:12:30.000Z"}).startswith("2026-12-16T06:12:30")
    assert f({"newPostingDate": "2026-12-16", "createdAt": "2026-12-15T17:30:00.000Z"}).startswith("2026-12-15T17:30")  # 1:30 am SGT on the 16th
    assert f({"newPostingDate": "2026-12-16", "createdAt": "2026-11-01T06:00:00.000Z"}) == "2026-12-16"  # re-posted


def test_pdf_export_inside_an_agent_thread():
    """Agents run inside Playwright, and exporting a tailored resume starts a second browser."""
    from app.agent.browser import in_own_thread
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)

        def nested():
            with sync_playwright() as q:
                c = q.chromium.launch(headless=True)
                page = c.new_page()
                page.set_content("<p>hi</p>")
                out = page.pdf()
                c.close()
                return out
        assert in_own_thread(nested)[:4] == b"%PDF"
        b.close()
    try:
        in_own_thread(lambda: 1 / 0)
    except ZeroDivisionError:
        pass
    else:
        raise AssertionError("errors must come back to the caller")


def test_sites_that_forbid_automation_are_never_opened():
    for u in ("https://www.linkedin.com/jobs/view/1", "https://sg.indeed.com/viewjob?jk=1", "https://sg.jobstreet.com/job/1"):
        assert documents.no_automation(u), u
    assert not documents.no_automation("https://boards.greenhouse.io/stripe/jobs/1")
    from app.agent import runner
    try:
        runner.enqueue(None, "https://www.linkedin.com/jobs/view/1")
    except ValueError:
        pass
    else:
        raise AssertionError("agents must refuse LinkedIn")


# --------------------------------------------------------------- tracker
def test_tracker_follows_postings():
    _reset()
    j = _job()
    applications.set_job_status(j["id"], "saved")
    assert applications.all_applications() == []
    applications.set_job_status(j["id"], "applied")
    applications.set_job_status(j["id"], "applied")  # twice: still one application
    a, = applications.all_applications()
    assert (a["status"], a["applied_at"], a["company"]) == ("applied", applications.today(), j["company"])
    applications.update(a["id"], {"status": "interview", "next_step": "Call", "next_step_date": "2027-01-05"})
    assert db.query_one("SELECT app_status FROM jobs WHERE id=?", (j["id"],))["app_status"] == "interview"
    assert [e["message"] for e in applications.get(a["id"])["events"]] == ["Status: applied", "Status: interview"]
    applications.delete(a["id"])
    assert applications.all_applications() == []
    assert db.query_one("SELECT app_status FROM jobs WHERE id=?", (j["id"],))["app_status"] == "saved"


def test_manual_applications():
    _reset()
    i = applications.create({"company": "Wise", "role": "SWE Intern", "applied_at": "2026-12-01", "status": "assessment"})
    assert applications.get(i)["status"] == "assessment"
    for bad in ({"company": " "}, {"company": "X", "url": "javascript:alert(1)"}, {"company": "X", "status": "new"}):
        try:
            applications.create(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_old_applied_postings_are_added():
    _reset()
    j = _job()
    db.execute("UPDATE jobs SET app_status='applied' WHERE id=?", (j["id"],))
    applications.backfill()
    applications.backfill()
    a, = applications.all_applications()
    assert a["applied_at"] is None


# ----------------------------------------------------------------- Gmail
def test_classify():
    for subject, body, want in [
        ("Your application to Shopee", "Thank you for applying. If you are shortlisted, we will invite you for an interview.", "received"),
        ("Update on your application", "Thank you for your interest. Unfortunately, we will not be moving forward with your application.", "rejected"),
        ("Application outcome", "We regret to inform you that the position has been filled.", "rejected"),
        ("Interview invitation: Software Engineer Intern", "We would like to schedule a call with you next week.", "interview"),
        ("Next steps", "Hi, we'd like to invite you to a 30-minute interview. Please share your availability.", "interview"),
        ("Grab: complete your online assessment", "Please complete the HackerRank test within 5 days.", "assessment"),
        ("Internship offer", "We are pleased to offer you the position of Data Intern.", "offer"),
        ("Re: your question", "Hi, the team is in One-North. See you.", "reply"),
    ]:
        got = gmail.classify(subject, body)
        assert got == want, (subject, got, want)


def _msg(**kw):
    return {"from_name": "", "from_email": "x@y.com", "subject": "", "snippet": "", "text": "", **kw}


def test_match_application():
    apps = [{"id": 1, "company": "Shopee Singapore Pte. Ltd.", "role": "Data Engineer Intern", "applied_at": "2026-12-01"},
            {"id": 2, "company": "Shopee", "role": "Backend Engineer Intern", "applied_at": "2026-12-02"},
            {"id": 3, "company": "Grab", "role": "Software Engineer Intern", "applied_at": "2026-12-03"},
            {"id": 4, "company": "DBS Bank Ltd", "role": "Tech Intern", "applied_at": "2026-12-03"}]
    hit = lambda **k: (gmail.match_application(_msg(**k), apps) or {}).get("id")
    assert hit(from_email="hr@shopee.com", subject="Your application", text="Data Engineer Intern role: thank you, the recruitment team") == 1
    assert hit(from_email="no-reply@us.greenhouse-mail.io", subject="Thank you for applying", text="Thanks for applying to the Software Engineer Intern position at Grab") == 3
    # Ordinary mail from the same companies
    assert hit(from_email="no-reply@grab.com", from_name="Grab", subject="Your Grab E-Receipt", text="Total SGD 12.40. Thank you for riding.") is None
    assert hit(from_email="alerts@dbs.com", from_name="DBS", subject="Card transaction", text="You spent SGD 5 on your card.") is None
    assert hit(from_email="jobalerts-noreply@linkedin.com", from_name="LinkedIn", subject="Shopee is hiring interns", text="New internship at Shopee") is None
    assert hit(from_email="a@random.com", subject="Interview tips for interns", text="Grab a seat and prepare") is None


def _raw(mid, sender, subject, body, when):
    b64 = base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")
    return {"id": mid, "threadId": mid, "snippet": body[:80], "internalDate": str(int(when.timestamp() * 1000)),
            "payload": {"mimeType": "multipart/alternative", "headers": [{"name": "From", "value": sender}, {"name": "Subject", "value": subject}],
                        "parts": [{"mimeType": "text/plain", "body": {"data": b64}}]}}


def test_check_mail_end_to_end():
    _reset()
    now = datetime.now(timezone.utc)
    box = {"m1": _raw("m1", "Grab Careers <careers@grab.com>", "Thank you for applying", "We have received your application for Software Engineer Intern. Our recruitment team will be in touch.", now),
           "m2": _raw("m2", "Canva <no-reply@canva.com>", "Thanks for applying to Canva", "Thank you for applying to our internship. The recruiting team", now)}
    applications.create({"company": "Grab", "role": "Software Engineer Intern"})
    real = gmail.connected, gmail._get
    gmail.connected = lambda: True
    gmail._get = lambda path, params=None: {"messages": [{"id": i} for i in box]} if path == "/messages" else box[path.rsplit("/", 1)[-1]]
    try:
        assert gmail.check_mail() == {"new": 2}
        assert toasts == []  # automatic acknowledgements are recorded quietly
        rows = {m["gmail_id"]: m for m in db.query("SELECT * FROM mail_messages")}
        assert rows["m1"]["application_id"] and rows["m1"]["seen"] == 1
        assert rows["m2"]["application_id"] is None and rows["m2"]["seen"] == 0  # offered as "add to my applications"
        box["m3"] = _raw("m3", "Amy Tan <amy.tan@grab.com>", "Interview invitation", "We would like to invite you to an interview for the intern role.", now)
        assert gmail.check_mail() == {"new": 1} and gmail.check_mail() == {"new": 0}
        assert len(toasts) == 1 and toasts[0][0] == "Grab: Interview"
        a = applications.all_applications()[0]
        assert a["status"] == "applied" and a["unseen"] == 1  # only a suggestion: you decide the status
        # Only sender, subject and preview are stored, never the body
        assert "text" not in rows["m1"] and "html" not in rows["m1"]
        cid = applications.create({"company": "Canva"})
        gmail.link_unmatched(cid)
        assert db.query_one("SELECT application_id FROM mail_messages WHERE gmail_id='m2'")["application_id"] == cid
        applications.delete(a["id"])
        assert gmail.check_mail(full=True) == {"new": 0}  # removed ones don't come back
    finally:
        gmail.connected, gmail._get = real


def test_sign_in_is_checked():
    os.environ.update(GOOGLE_CLIENT_ID="id", GOOGLE_CLIENT_SECRET="secret")
    try:
        url = gmail.auth_url()
        assert "gmail.readonly" in url and "secret" not in url and "code_challenge=" in url
        try:
            gmail.finish_sign_in("code", "a-state-we-never-issued")
        except gmail.GmailError:
            pass
        else:
            raise AssertionError("unknown sign-ins must be refused")
        assert "secret" not in json.dumps(gmail.status())
    finally:
        os.environ.pop("GOOGLE_CLIENT_ID"), os.environ.pop("GOOGLE_CLIENT_SECRET")


# --------------------------------------------------------------- sources
def test_source_settings():
    assert "simplify" not in get_settings()["sources"] and get_settings()["sources"]["internsg"]
    db.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('companies', ?)", (json.dumps({"lever": ["mine"], "greenhouse": []}),))
    c = get_companies()
    db.execute("DELETE FROM settings WHERE key='companies'")
    assert c["lever"] == ["mine"] and c["greenhouse"] == [] and c["workday"]  # your lists kept, new kinds added


def test_intern_label_from_the_source():
    a = (D["keywords"], D["intern_terms"], D["exclude_keywords"])
    assert not match_keywords("Software Engineer", *a)
    assert match_keywords("Software Engineer", *a, True)
    assert not match_keywords("Marketing Assistant", *a, True)


def test_mcf_internship_tag():
    def f(title, types, level="Fresh/entry level"):
        return portals._mcf_posting({"uuid": "a", "title": title, "employmentTypes": [{"employmentType": t} for t in types],
                                     "positionLevels": [{"position": level}]}).is_intern
    assert f("Software Developer", ["Internship/Attachment"])
    assert not f("Software Developer", ["Internship/Attachment", "Full Time"])
    assert not f("Product Manager", ["Internship/Attachment"])
    assert not f("Software Developer", ["Internship/Attachment"], "Manager")


def test_small_parsers():
    assert portals.day_month("19 Dec", date(2026, 12, 20)) == "2026-12-19"
    assert portals.day_month("28 Dec", date(2026, 12, 20)) == "2025-12-28"
    assert career_sites.days_ago("Posted 30+ Days Ago") is None
    assert career_sites.days_ago("Posted 3 Days Ago")
    again = [Posting(uid=u, source="internsg", company="Aid", title="BD Intern", url="", posted_at=d) for u, d in (("a", "2026-12-01"), ("b", "2026-12-08"), ("c", None))]
    assert [p.uid for p in portals.newest_only(again)] == ["b"]
    assert common.real_time("2026-12-15T16:00:00+00:00") == "2026-12-16" and "T" in common.real_time("2026-12-15T07:47:54+00:00")
    facets = [{"facetParameter": "locationMainGroup", "values": [{"facetParameter": "locationCountry", "values": [
        {"descriptor": "Singapore", "id": "c1"}, {"descriptor": "India", "id": "c2"}]}]}]
    assert career_sites.workday_places(facets) == [("locationCountry", "c1", "Singapore")]
    inner = json.dumps('x{"id":"9","name":"Intern, Cyber","agency":"HTX","jobSource":"hrp","employmentType":"Internship",'
                       '"closingTimestamp":1798732799000,"activityTimestamp":1797580800000}')
    p, = portals.parse_careersgov(f"<script>self.__next_f.push([1,{inner}])</script>")
    assert (p.company, p.is_intern, p.deadline) == ("HTX", True, "2026-12-31")


def test_job_alert_email():
    def card(i, title, company):
        return (f'<tr><td><a href="https://www.linkedin.com/comm/jobs/view/{i}/?trk=x"><img src="l.png"></a></td><td>'
                f'<a href="https://www.linkedin.com/comm/jobs/view/{i}/?trk=y">{title}</a><p>{company} · Singapore (Hybrid)</p></td></tr>')
    html = "<html><body><h1>Your job alert</h1><table>" + card(4111111111, "Software Engineer Intern", "Shopee") + \
        card(4222222222, "Data Intern", "Grab") + '</table><a href="https://www.linkedin.com/comm/jobs/alerts">Manage</a></body></html>'
    a, b = email_alerts.parse_alert(html)
    assert (a.uid, a.title, a.company) == ("linkedin:4111111111", "Software Engineer Intern", "Shopee")
    assert b.company == "Grab" and "Singapore" in b.location and a.url == "https://www.linkedin.com/jobs/view/4111111111/"
    text = "Your job alert\n----------\nSoftware Engineer Intern\nShopee\nSingapore\nView job: https://www.linkedin.com/comm/jobs/view/4111111111/?x\n"
    c, = email_alerts.parse_alert("", text)
    assert (c.title, c.company, c.location) == ("Software Engineer Intern", "Shopee", "Singapore")
    _reset()
    _job(company="Shopee Pte Ltd")
    assert scrapers._duplicate(a) and not scrapers._duplicate(b)


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as e:  # noqa: BLE001
                import traceback
                failed += 1
                print("FAIL", name, repr(e))
                traceback.print_exc()
    print("all tests passed" if not failed else f"{failed} failed")
    sys.exit(bool(failed))
