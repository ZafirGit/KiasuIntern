"""Resume tailoring, the experience bank and the cover letter style survey. The AI is faked; the PDF check is real.

Run:  python tests/test_resume.py
"""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["IHUB_DATA_DIR"] = tempfile.mkdtemp()  # never the real data folder

import re

from fastapi.testclient import TestClient

from app import db, documents, letter_style, llm, main, outreach, resume_check as rc
from app.settings import get_profile, update_profile

db.init_db()
http = TestClient(main.app)  # no lifespan: no scheduler, no scrape
documents._need_llm = lambda: None
real_pages = documents.resume_pages
documents.resume_pages = lambda md: 1  # opening a browser is slow: only test_one_page does it

# Laid out like text read from a PDF: capital headings, "●" bullets, wrapped lines, spaces at the end
MASTER = """Mei Tan
+65 9123 4567 | mei@example.com | Singaporean
EDUCATION
Bachelor of Computing | Example University | 2025 - 2028
Relevant Modules: Data Structures and Algorithms | Database Systems
SKILLS
Languages: Python, Java, SQL
RELEVANT EXPERIENCE
Operations Intern | Kopi Pte Ltd | (May 2025 - Aug 2025)
● Built Excel reports for 1,200 monthly orders, cutting
checking time by 40%
● Led daily stock counts
PROJECTS
Recipe App | Coursework | (April 2024)
● Built a React app with a MySQL database
EXTRACURRICULARS
Chess Club | Example University | (2025 - 2026)
● Ran weekly training for 20 members
References:
Tan Ah Kow - Lecturer | Example University | 6123 4567 | ahkow@example.edu
"""
GOOD = """# Mei Tan
+65 9123 4567 | mei@example.com | Singaporean

## EDUCATION
Bachelor of Computing | Example University | 2025 - 2028
Relevant Modules: Data Structures and Algorithms | Database Systems

## SKILLS
Languages: SQL, Python, Java

## RELEVANT EXPERIENCE
**Operations Intern** | Kopi Pte Ltd | (May 2025 - Aug 2025)
- Built Excel reports for 1,200 monthly orders, cutting checking time by 40%

## PROJECTS
**Bus Arrival Predictor** | Hackathon | (June 2026)
- Trained a model on 50,000 bus arrivals with scikit-learn

## EXTRACURRICULARS
Chess Club | Example University | (2025 - 2026)
- Ran weekly training for 20 members

## References
Tan Ah Kow - Lecturer | Example University | 6123 4567 | ahkow@example.edu
"""
BANK = {"kind": "project", "title": "Bus Arrival Predictor", "organisation": "Hackathon", "dates": "June 2026",
        "details": "Trained a model on 50,000 bus arrivals with scikit-learn"}
NOTES = "\n<<<NOTES>>>\n- Swapped in Bus Arrival Predictor for Recipe App"


def fake_ai(*replies):
    """Answer with each reply in turn (the last one repeats). -> the list of (system, prompt) it was sent"""
    calls, left = [], list(replies)

    def complete(system, prompt, **k):
        calls.append((system, prompt))
        r = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(r, Exception):
            raise r
        return r
    llm.complete = complete
    return calls


def job(title="Data Science Intern"):
    n = db.query_one("SELECT COUNT(*) AS n FROM jobs")["n"]
    jid = db.execute("INSERT INTO jobs(uid, source, company, title, url, description, first_seen, last_seen) VALUES(?,?,?,?,?,?,?,?)",
                     (f"t:{n}", "manual", "Teh Labs", title, "", "Train models in Python. " * 30, db.now_iso(), db.now_iso()))
    return db.query_one("SELECT * FROM jobs WHERE id=?", (jid,))


def test_reads_sections():
    assert [h for h, _ in rc.sections(MASTER)] == ["", "EDUCATION", "SKILLS", "RELEVANT EXPERIENCE", "PROJECTS", "EXTRACURRICULARS", "References"]
    assert [h for h, _ in rc.sections(GOOD)][1:] == ["EDUCATION", "SKILLS", "RELEVANT EXPERIENCE", "PROJECTS", "EXTRACURRICULARS", "References"]
    assert rc.changeable("Work Experience") and rc.changeable("Projects") and rc.changeable("Summary")
    assert not any(rc.changeable(h) for h in ("Education", "References", "Leadership Experience", "Volunteer Experience", "Skills"))
    # an employer's name in capitals inside a job is not a section
    assert [h for h, _ in rc.sections("A B\nExperience\nKOPI PTE LTD\nIntern\n- Did things")] == ["", "Experience"]


def test_finds_what_the_ai_got_wrong():
    bank = "Bus Arrival Predictor 50,000 June 2026"
    assert rc.problems(MASTER, GOOD, bank) == []
    has = lambda text, words: any(words in p for p in rc.problems(MASTER, text, bank))
    assert has(GOOD.replace("6123 4567 | ", ""), "References: this line")
    assert has(GOOD.replace("+65 9123 4567", "+65 9123 4568"), "Name and contact details")
    assert has(GOOD.replace("Relevant Modules: Data Structures and Algorithms | Database Systems", "Relevant Modules: Database Systems"), "EDUCATION")
    assert has(GOOD.replace("SQL, Python, Java", "SQL, Python"), "SKILLS")
    assert has(GOOD.replace("## SKILLS", "## Technical Toolkit"), '"SKILLS" is missing') and has(GOOD + "\n## Awards\nX", '"Awards" is not in')
    assert has(GOOD.replace("by 40%", "by 60%"), "60")
    a, b = GOOD.split("## PROJECTS")
    swapped = a.split("## RELEVANT")[0] + "## PROJECTS" + b.split("## EXTRA")[0] + "## RELEVANT" + a.split("## RELEVANT")[1] + "## EXTRA" + b.split("## EXTRA")[1]
    assert has(swapped, "order")
    # a resume with no headings we know: only email addresses and numbers can be checked
    assert rc.problems("Mei\nmei@example.com\nsome text 12", "# Mei\nmei@example.com\n## Anything\ntext 12") == []


def test_tidies_signs():
    messy = GOOD.replace("- Ran", "● Ran").replace("## References", "References:").replace("## SKILLS", "SKILLS ")
    assert rc.tidy(messy) == GOOD.strip()
    assert rc.tidy("# Mei\n**Intern** | Kopi\n* Did it\n*Italic line*") == "# Mei\n**Intern** | Kopi\n* Did it\n*Italic line*"


def test_missing_sections_are_put_back():
    cut = GOOD.split("## EXTRACURRICULARS")[0]
    fixed, back = rc.restore_sections(MASTER, cut)
    assert back == ["EXTRACURRICULARS", "References"] and "ahkow@example.edu" in fixed and "- Ran weekly training" in fixed
    assert rc.problems(MASTER, fixed, "50,000 2026") == []
    no_skills = re.sub(r"## SKILLS\n.*\n\n", "", GOOD)
    fixed, back = rc.restore_sections(MASTER, no_skills)
    assert back == ["SKILLS"] and [h for h, _ in rc.sections(fixed)] == [h for h, _ in rc.sections(GOOD)]


def test_experience_bank():
    assert http.post("/api/experience", json={**BANK, "kind": "x"}).status_code == 400
    assert http.post("/api/experience", json={**BANK, "details": " "}).status_code == 400
    e = http.post("/api/experience", json=BANK).json()
    award = http.post("/api/experience", json={"kind": "other", "title": "Coding Award", "details": "Second of 90 teams"}).json()
    assert http.put(f"/api/experience/{e['id']}", json={**BANK, "location": "Singapore"}).json()["location"] == "Singapore"
    assert http.put("/api/experience/999", json=BANK).status_code == 404
    assert "Coding Award" in documents.bank_block() and "Coding Award" not in documents.bank_block(("job", "project"))
    http.delete(f"/api/experience/{award['id']}")
    assert [x["title"] for x in http.get("/api/experience").json()] == ["Bus Arrival Predictor"]


def test_tailoring_checks_and_fixes():
    update_profile({"master_resume_text": MASTER})
    calls = fake_ai(GOOD + NOTES)
    doc = documents.tailor_resume(job())
    assert len(calls) == 1 and "Bus Arrival Predictor" in calls[0][1] and "Recipe App" in calls[0][1]
    assert doc["content"] == GOOD.strip() and doc["notes"].startswith("- Swapped in")
    assert get_profile()["master_resume_text"] == MASTER  # never changed

    # the references are missing: it is asked to fix that, and told what is wrong
    bad = GOOD.split("## References")[0]
    calls = fake_ai(bad + NOTES, "```markdown\n" + GOOD + "```" + NOTES)
    doc = documents.tailor_resume(job())
    assert len(calls) == 2 and '"References" is missing' in calls[1][1] and "<draft>" in calls[1][1]
    assert "ahkow@example.edu" in doc["content"] and "```" not in doc["content"] and "Please check" not in doc["notes"]

    # it never gets fixed: at most three calls, and the app puts the section back itself
    calls = fake_ai(bad + NOTES)
    doc = documents.tailor_resume(job())
    assert len(calls) == 3 and "ahkow@example.edu" in doc["content"] and "Please check" not in doc["notes"]

    # the free limit is reached halfway: the draft is kept, with what to check
    calls = fake_ai(GOOD.replace("40%", "90%") + NOTES, llm.LLMError("limit"))
    doc = documents.tailor_resume(job())
    assert len(calls) == 2 and doc["notes"].startswith("Please check") and "90" in doc["notes"] and "Swapped in" in doc["notes"]


def test_one_page():
    documents.resume_pages = real_pages
    assert documents.resume_pages(GOOD) == 1 and documents.resume_size(GOOD) == 10.5
    line = "- Built and tested a reporting tool with Python and SQL that people in three teams used every single day\n"
    assert documents.resume_pages(GOOD + line * 90) > 1
    low, high = 10, 90  # find the length where the text size first drops: it must still be one page
    while high - low > 1:
        mid = (low + high) // 2
        low, high = (mid, high) if documents.resume_size(GOOD + line * mid) == 10.5 else (low, mid)
    assert documents.resume_pages(GOOD + line * high) == 1
    long = GOOD.replace("- Trained", line * 90 + "- Trained")
    calls = fake_ai(long + NOTES, GOOD + NOTES)
    doc = documents.tailor_resume(job())
    assert "It must fit on one" in calls[1][1] and doc["content"] == GOOD.strip()
    assert documents.export_pdf(doc).read_bytes()[:4] == b"%PDF" and documents.export_docx(doc).exists()
    documents.resume_pages = lambda md: 1


def test_style_survey():
    banned = ("—", "–", *letter_style.STOCK_PHRASES)
    for r in letter_style.ROUNDS:
        for side in "ab":
            assert not [b for b in banned if b.lower() in r[side]["text"].lower()], r["id"]  # a letter must be able to follow every pick
    assert letter_style.prompt_block() == ""
    assert http.post("/api/letter-style", json={"round": "nope", "pick": "a"}).status_code == 400
    assert http.post("/api/letter-style", json={"round": "formality", "pick": "c"}).status_code == 400
    http.post("/api/letter-style", json={"round": "formality", "pick": "b"})
    assert http.post("/api/letter-style", json={"round": "warmth", "pick": "skip"}).json()["answers"] == {"formality": "b", "warmth": "skip"}
    block = letter_style.prompt_block()
    r = letter_style.ROUNDS[0]
    assert r["b"]["text"] in block.split("</chosen>")[0] and r["a"]["text"] in block.split("<rejected")[1] and block.count("<round ") == 1
    update_profile({"first_name": "Mei"})  # saving the profile leaves the survey alone
    assert letter_style.answers()["formality"] == "b"


LETTER = "Dear Hiring Team,\n\n" + "I've built reports that people at Kopi used daily. " * 26 + "\n\nBest regards,\nMei"


def test_letters_are_checked():
    assert letter_style.answers()["formality"] == "b"  # relaxed
    assert letter_style.problems(LETTER) == []
    wrong = LETTER.replace("I've", "I have") + " I leverage tools — daily. Thanks so much for taking the time to read my letter!"
    assert [p.split()[1] for p in letter_style.problems(wrong)] == ["uses", "uses", "style", "copies"]
    assert "words" in letter_style.problems("I'm short")[0]
    j = job()
    none, claim = {"claims": []}, {"claims": [{"quote": "used daily", "why": "your resume doesn't say this"}]}
    calls = fake_ai(wrong, claim, LETTER, none)
    doc = documents.cover_letter(j)
    assert len(calls) == 4 and "em-dashes" in calls[2][1] and "used daily" in calls[2][1] and "<draft>" in calls[2][1]
    assert "<resume>" in calls[1][1] and "fact-check" in calls[1][0] and doc["content"] == LETTER and not doc["notes"]
    calls = fake_ai(LETTER, none)
    assert documents.cover_letter(j)["content"] == LETTER and len(calls) == 2  # nothing to fix
    fake_ai(LETTER, claim, LETTER, claim)
    assert "used daily" in documents.cover_letter(j)["notes"]  # still there after the fix: the user is told
    fake_ai(wrong, llm.LLMError("limit"))
    doc = documents.cover_letter(j)
    assert doc["content"] == wrong and doc["notes"].startswith("Please check") and "could not be checked" in doc["notes"]
    fake_ai(LETTER, claim, "I'm worse — much worse", claim)
    assert documents.cover_letter(j)["content"] == LETTER  # a worse second version is not used


def test_letters_follow_the_survey():
    j = job()
    calls = fake_ai(LETTER, {"claims": []})
    documents.cover_letter(j, "mention the bus project")
    system, prompt = calls[0]
    assert "<style_choices>" in prompt and "mention the bus project" in prompt and "Bus Arrival Predictor" in prompt
    assert "Recipe App" in prompt  # no tailored resume yet: the master resume
    assert "READ THE STYLE CHOICES" in system and "{" not in system
    fake_ai(GOOD + NOTES)
    documents.tailor_resume(j)
    calls = fake_ai(LETTER, {"claims": []})
    documents.cover_letter(j)
    assert "Recipe App" not in calls[0][1] and "**Bus Arrival Predictor**" in calls[0][1]  # the resume sent with it
    calls = fake_ai("Because.")
    documents.answer_question("Why us?", j)
    assert "<style_choices>" in calls[0][1] and "form questions" in calls[0][0]
    calls = fake_ai({"subject": "Hi", "body": "Hello"})
    outreach.draft_email(j, None)
    assert "<style_choices>" in calls[0][1] and "READ THE STYLE CHOICES" in calls[0][0]
    http.delete("/api/letter-style")
    assert letter_style.answers() == {}


def test_slow_gemini_model_is_skipped():
    from types import SimpleNamespace
    import httpx
    from google import genai
    asked = []

    def generate(model, **k):
        asked.append(model)
        if len(asked) == 1:
            raise httpx.ReadTimeout("slow")
        return SimpleNamespace(text="hi")
    real, limits = genai.Client, []
    genai.Client = lambda **k: limits.append(k["http_options"].timeout) or SimpleNamespace(models=SimpleNamespace(generate_content=generate))
    try:
        assert llm._gemini("s", "p", 100, "low", None) == "hi" and limits == [90000]
        assert asked == llm.GEMINI_DEFAULT_MODELS[:2] or os.environ.get("GEMINI_MODEL")
    finally:
        genai.Client = real
        llm._dead_models.clear()


def test_pages_and_old_voice():
    page = http.get("/profile").text
    assert "/profile/letter-style" in page and "Analyse my voice" not in page and "More experience" in page
    assert "Cover letter style" in http.get("/profile/letter-style").text
    assert http.post("/api/voice").status_code == 404 and "samples" not in http.get("/api/profile").json()
    db.execute("UPDATE settings SET value=json_set(value, '$.voice_profile', 'old guide') WHERE key='profile'")
    assert "voice_profile" not in get_profile()  # an earlier version's style guide is not used


if __name__ == "__main__":
    test_reads_sections(); test_finds_what_the_ai_got_wrong(); test_tidies_signs(); test_missing_sections_are_put_back(); test_experience_bank()
    test_tailoring_checks_and_fixes(); test_one_page(); test_style_survey(); test_letters_are_checked(); test_letters_follow_the_survey()
    test_slow_gemini_model_is_skipped(); test_pages_and_old_voice()
    print("all tests passed")
