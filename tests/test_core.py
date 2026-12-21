"""Quick checks:  python -m pytest tests  (or: python tests/test_core.py)"""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("IHUB_DATA_DIR", tempfile.mkdtemp())

from datetime import date
from app.settings import DEFAULTS as D
from app.matching import match_keywords, posting_status, detect_terms, internship_period, location_allowed
from app.agent.fields import sensitive_category, map_to_profile, best_option


def m(t):
    return match_keywords(t, D["keywords"], D["intern_terms"], D["exclude_keywords"])


def test_matching():
    assert m("Data Engineer Intern")
    assert not m("Master Data Intern - Service")
    assert m("SWE Intern")
    assert m("Product Management Intern (Summer 2027)")
    assert not m("Senior Software Engineer")
    assert not m("Software Engineer")  # not an internship
    assert m("Industrial Attachment - Software Developer")


def test_status():
    s = {"posted_within_days": 30, "start_window_from": "2027-05-01", "start_window_to": "2027-08-31"}
    today = date(2026, 12, 16)
    assert posting_status({"source_active": 0}, s, today)[0] == "expired"
    assert posting_status({"source_active": 1, "deadline": "2026-12-01"}, s, today)[0] == "expired"
    assert posting_status({"source_active": 1, "posted_at": "2026-10-01"}, s, today)[0] == "out_of_timeframe"
    assert posting_status({"source_active": 1, "period_start": "2027-01-05"}, s, today)[0] == "out_of_timeframe"
    assert posting_status({"source_active": 1, "period_start": "2027-05-12", "posted_at": "2026-12-10T03:00:00+00:00"}, s, today)[0] == "active"
    assert detect_terms("Software Intern - Summer 2027") == ["Summer 2027"]


def test_periods_and_location():
    p = internship_period("Data Intern", "Internship period: 12 May 2027 to 15 August 2027.")
    assert (p["start"], p["end"], p["estimated"]) == ("2027-05-12", "2027-08-15", False)
    p = internship_period("SWE Intern - Summer 2027")
    assert (p["start"], p["end"], p["estimated"]) == ("2027-05-01", "2027-08-31", True)
    p = internship_period("Intern", "from 05/01/2027 - 30/06/2027")  # Singapore day/month order
    assert p["start"] == "2027-01-05"
    assert internship_period("Intern", "Duration: 6 months, starting January 2027")["end"] == "2027-06-30"
    assert location_allowed("London, UK; Singapore", ["Singapore"])
    assert not location_allowed("San Francisco, CA", ["Singapore"])


def test_fields():
    en = D["sensitive_categories"]
    assert sensitive_category("Home Address", {}, en) == "address"
    assert sensitive_category("Email address", {}, en) is None
    assert sensitive_category("NRIC / FIN", {}, en) == "government_id"
    assert sensitive_category("Date of Birth", {}, en) == "date_of_birth"
    assert sensitive_category("Gender", {}, en) == "demographics"
    assert sensitive_category("Expected salary", {}, en) == "salary_expectation"
    assert sensitive_category("Anything", {"kind": "password"}, en) == "credentials"
    assert map_to_profile("First Name *", {}) == "first_name"
    assert map_to_profile("LinkedIn Profile", {}) == "linkedin"
    assert best_option([{"id": "1", "label": "National University of Singapore"}], "national university of singapore")["id"] == "1"
    # labels with a spaced required marker, and questions the profile answers
    assert map_to_profile("Name *", {}) == "full_name"
    assert map_to_profile("How many months can you intern? *", {}) == "internship_duration"
    assert map_to_profile("Highest Education Level", {}) == "degree"
    assert map_to_profile("Location (City)", {}) == "city"
    from app.agent.fields import CONSENT_RE, file_purpose
    assert CONSENT_RE.search("I have read and agree to the Data Privacy Statement")
    assert file_purpose("Autofill from resume", {}, 2) is None
    from app.agent.runner import APPLY_RE, CONFIRM_RE, ADD_RE, ApplyAgent
    assert APPLY_RE.match("Apply Manually") and APPLY_RE.match("Easy Apply")
    assert CONFIRM_RE.search("Your application was sent to Bukit Fintech")
    assert ADD_RE.match("Add") and ADD_RE.match("+ Add another") and not ADD_RE.match("Address")
    order = ApplyAgent.prefer([{"text": "Apply"}, {"text": "Apply Manually", "modal": True}, {"text": "Next", "top": False}])
    assert order[0]["text"] == "Apply Manually" and order[-1]["text"] == "Next"


if __name__ == "__main__":
    test_matching(); test_status(); test_periods_and_location(); test_fields(); print("all tests passed")
