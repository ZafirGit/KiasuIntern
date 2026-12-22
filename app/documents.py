"""Resume tailoring, cover letters in your own voice, and DOCX / PDF export."""
from __future__ import annotations

import re
from pathlib import Path

from . import db, llm
from .config import OUTPUT_DIR
from .settings import get_profile, update_profile


# ------------------------------------------------------------------ reading files
def extract_text(path: Path) -> str:
    suf = path.suffix.lower()
    if suf == ".pdf":
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages).strip()
    if suf == ".docx":
        import docx
        d = docx.Document(str(path))
        return "\n".join(p.text for p in d.paragraphs).strip()
    return path.read_text(encoding="utf-8", errors="ignore").strip()


# ------------------------------------------------------------- job descriptions
# These sites forbid automated access. Postings from them arrive through your job-alert emails or
# are added by hand, and the app never opens their pages itself.
NO_AUTOMATION = ("linkedin.com", "indeed.com", "glassdoor.", "jobstreet.", "jobsdb.", "glints.com", "nodeflair.com")


def no_automation(url: str) -> bool:
    from urllib.parse import urlparse
    host = (urlparse(url or "").hostname or "").lower()
    return any(host == d or host.endswith("." + d) or (d.endswith(".") and (host.startswith(d) or "." + d in host))
               for d in NO_AUTOMATION)


def description_from_api(url: str) -> str:
    """Fetch a posting's description from the ATS's public API, if it is a known ATS."""
    from .scrapers.base import ats_from_url, client, html_to_text
    from .scrapers.portals import internsg_description, mcf_detail
    from .scrapers.sources import greenhouse_description
    a = ats_from_url(url or "")
    text = ""
    try:
        if a and a[0] == "greenhouse" and a[1]:
            text = greenhouse_description(a[1], a[2])
        elif a and a[0] == "lever":
            with client() as c:
                r = c.get(f"https://api.lever.co/v0/postings/{a[1]}/{a[2]}")
                if r.status_code == 200:
                    j = r.json()
                    text = (j.get("descriptionPlain") or "") + "\n\n" + "\n\n".join(
                        f"{l.get('text','')}\n{html_to_text(l.get('content',''))}" for l in j.get("lists") or [])
        elif a and a[0] == "smartrecruiters":
            with client() as c:
                r = c.get(f"https://api.smartrecruiters.com/v1/companies/{a[1]}/postings/{a[2]}")
                if r.status_code == 200:
                    secs = (r.json().get("jobAd") or {}).get("sections") or {}
                    text = "\n\n".join(f"{v.get('title','')}\n{html_to_text(v.get('text',''))}"
                                       for v in secs.values() if isinstance(v, dict))
        elif "mycareersfuture.gov.sg" in (url or ""):
            m = re.search(r"([0-9a-f]{32})", url)
            if m:
                text = (mcf_detail(m.group(1)) or {}).get("description", "")
        elif "internsg.com/job/" in (url or ""):
            text = internsg_description(url)
    except Exception:  # noqa: BLE001
        text = ""
    return (text or "").strip()


def ensure_description(job: dict) -> str:
    """Fetch a posting's description if we don't have it yet (API first, then a headless browser)."""
    if job.get("description") and (len(job["description"]) > 200 or job.get("description_by_you")):
        return job["description"]
    url = job.get("url") or job.get("apply_url") or ""
    text = description_from_api(url)
    if not text and url and not no_automation(url):
        text = _page_text(url)
    text = (text or "").strip()
    if text:
        db.execute("UPDATE jobs SET description=?, description_by_you=0 WHERE id=?", (text[:30000], job["id"]))
        from .scrapers import refresh_period
        refresh_period(job["uid"])
    return text or job.get("description") or ""


def _page_text(url: str) -> str:
    """Render the page in a headless browser and read its text (handles JS-only job pages)."""
    from .agent.browser import in_own_thread, launch_headless

    def read() -> str:
        with launch_headless() as page:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)
            return re.sub(r"\n\s*\n+", "\n\n", page.inner_text("body"))[:30000]

    try:
        return in_own_thread(read)
    except Exception:  # noqa: BLE001
        return ""


# --------------------------------------------------------------------- voice
VOICE_SYSTEM = """You analyse a person's writing so that later drafts can sound like them.
Describe their voice concretely: sentence length and rhythm, vocabulary level, favourite words
and phrases, how they open and close, use of humour, formality, contractions, British vs
American spelling, punctuation habits, how they talk about themselves and their achievements,
and anything they never do. Quote short phrases from the samples as examples.
Write it as a style guide of 200-400 words addressed to a ghostwriter."""


def build_voice_profile() -> str:
    samples = db.query("SELECT title, content FROM writing_samples ORDER BY id")
    if not samples:
        raise llm.LLMError("Add at least one writing sample first (Profile page).")
    joined = "\n\n".join(f"### Sample: {s['title'] or 'untitled'}\n{s['content'][:8000]}" for s in samples)
    guide = llm.complete(VOICE_SYSTEM, f"Here are writing samples by the same person:\n\n{joined}",
                         max_tokens=8000, effort="medium")
    update_profile({"voice_profile": guide})
    return guide


def _voice_block() -> str:
    p = get_profile()
    guide = p.get("voice_profile") or ""
    samples = db.query("SELECT content FROM writing_samples ORDER BY id DESC LIMIT 3")
    excerpt = "\n\n---\n\n".join(s["content"][:2500] for s in samples)
    out = ""
    if guide:
        out += f"<voice_guide>\n{guide}\n</voice_guide>\n"
    if excerpt:
        out += f"<writing_samples>\n{excerpt}\n</writing_samples>\n"
    return out


# --------------------------------------------------------------------- resume
RESUME_SYSTEM = """You are an experienced tech recruiter helping a university student tailor their
resume to one internship posting.

Rules:
- Never invent experience, employers, dates, numbers, grades, skills or tools. Only use what is
  in the master resume. You may reorder, regroup, cut, and reword bullets so the most relevant
  work comes first and uses the posting's vocabulary where it is truthful.
- Keep it to one page worth of content for an intern (roughly 450-650 words).
- Strong action verbs, quantified impact only where the master resume has the numbers.
- Output Markdown only: '# Name' line, a contact line, then '## Section' headings with
  '- ' bullets. For each role use a line like '**Title**, Company — Location | Dates'.
- After the resume, output a line '<<<NOTES>>>' followed by 3-6 short bullets explaining what you
  changed and any gaps the student could address honestly."""


def _need_llm() -> None:
    if not llm.available():
        raise llm.LLMError("AI is not set up yet. Put your GEMINI_API_KEY in the .env file in the app folder, then restart the app.")


def tailor_resume(job: dict) -> dict:
    _need_llm()
    p = get_profile()
    master = p.get("master_resume_text") or ""
    if len(master) < 100:
        raise llm.LLMError("Add your master resume on the Profile page first.")
    desc = ensure_description(job)
    prompt = (f"<posting>\nCompany: {job['company']}\nRole: {job['title']}\nLocation: {job.get('location','')}\n\n"
              f"{desc[:15000] or '(description unavailable; tailor to the role title)'}\n</posting>\n\n"
              f"<master_resume>\n{master}\n</master_resume>")
    out = llm.complete(RESUME_SYSTEM, prompt, max_tokens=12000, effort="high")
    content, _, notes = out.partition("<<<NOTES>>>")
    return _save_doc(job, "resume", f"Resume – {job['company']} – {job['title']}", content.strip(), notes.strip())


# --------------------------------------------------------------- cover letter
COVER_SYSTEM = """You ghostwrite internship cover letters that sound exactly like the applicant.

Match the applicant's voice from their style guide and samples: their sentence rhythm, word
choice, level of formality and spelling. It must read as written by a real student, not by AI:
- no stock phrases such as "I am writing to express my interest", "I am thrilled", "delve",
  "passionate about leveraging", "dynamic", "fast-paced environment", "testament";
- concrete specifics from the resume and from the posting instead of adjectives;
- vary sentence length; contractions if the applicant uses them; no em-dashes unless they do.
Never invent facts that are not in the resume or profile. 250-350 words, 3-4 paragraphs.
Output only the letter in plain Markdown, starting with the greeting and ending with the
sign-off and the applicant's name."""


def cover_letter(job: dict, extra: str = "") -> dict:
    _need_llm()
    p = get_profile()
    master = p.get("master_resume_text") or ""
    if len(master) < 100:
        raise llm.LLMError("Add your master resume on the Profile page first.")
    desc = ensure_description(job)
    name = f"{p.get('first_name','')} {p.get('last_name','')}".strip()
    prompt = (f"{_voice_block()}\n<posting>\nCompany: {job['company']}\nRole: {job['title']}\n\n"
              f"{desc[:15000] or '(description unavailable)'}\n</posting>\n\n"
              f"<resume>\n{master}\n</resume>\n\n<applicant>\nName: {name}\nSchool: {p.get('school','')}\n"
              f"Degree: {p.get('degree','')} {p.get('major','')}\nExtra notes: {p.get('extra_answers','')}\n</applicant>\n"
              + (f"\n<applicant_instructions>\n{extra}\n</applicant_instructions>\n" if extra else ""))
    if not _voice_block():
        prompt += "\n(No writing samples were provided: write in a natural, plain, slightly informal student voice.)"
    text = llm.complete(COVER_SYSTEM, prompt, max_tokens=8000, effort="high")
    return _save_doc(job, "cover_letter", f"Cover letter – {job['company']} – {job['title']}", text, "")


def answer_question(question: str, job: dict | None, max_words: int = 150) -> str:
    """Short free-text answer for an application form question, in the user's voice."""
    p = get_profile()
    ctx = ""
    if job:
        ctx = f"<posting>\nCompany: {job['company']}\nRole: {job['title']}\n{(job.get('description') or '')[:6000]}\n</posting>\n"
    prompt = (f"{_voice_block()}{ctx}<resume>\n{p.get('master_resume_text','')[:8000]}\n</resume>\n"
              f"<extra_notes>{p.get('extra_answers','')}</extra_notes>\n\n"
              f"Application form question: {question}\n\nAnswer in at most {max_words} words, in the applicant's "
              "voice, using only true facts from the resume and notes. Output only the answer.")
    return llm.complete(COVER_SYSTEM.split("\n")[0] + " Answer application questions the same way.",
                        prompt, max_tokens=4000, effort="medium")


def _save_doc(job: dict, kind: str, title: str, content: str, notes: str) -> dict:
    now = db.now_iso()
    did = db.execute(
        "INSERT INTO documents(job_id, kind, title, content, notes, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
        (job["id"], kind, title, content, notes, now, now))
    return db.query_one("SELECT * FROM documents WHERE id=?", (did,))


def latest_doc(job_id: int, kind: str) -> dict | None:
    return db.query_one("SELECT * FROM documents WHERE job_id=? AND kind=? ORDER BY id DESC LIMIT 1", (job_id, kind))


# --------------------------------------------------------------------- export
def _safe(name: str) -> str:
    return re.sub(r"[^\w\-. ]+", "", name).strip().replace(" ", "_")[:90] or "document"


_INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*|\[[^\]]+\]\([^)]+\))")


def _md_runs(par, text: str):
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            par.add_run(part[2:-2]).bold = True
        elif part.startswith("*") and part.endswith("*"):
            par.add_run(part[1:-1]).italic = True
        elif part.startswith("["):
            m = re.match(r"\[([^\]]+)\]\(([^)]+)\)", part)
            par.add_run(m.group(1) if m else part)
        else:
            par.add_run(part)


def export_docx(doc: dict) -> Path:
    import docx
    from docx.shared import Pt, Inches
    d = docx.Document()
    for s in d.sections:
        s.top_margin = s.bottom_margin = Inches(0.6)
        s.left_margin = s.right_margin = Inches(0.7)
    style = d.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)
    for line in doc["content"].splitlines():
        st = line.strip()
        if not st:
            if doc["kind"] == "cover_letter":
                d.add_paragraph("")
            continue
        if st.startswith("# "):
            h = d.add_heading(st[2:], level=0)
        elif st.startswith("## "):
            h = d.add_heading(st[3:], level=2)
        elif st.startswith("### "):
            h = d.add_heading(st[4:], level=3)
        elif st.startswith(("- ", "* ", "• ")):
            _md_runs(d.add_paragraph(style="List Bullet"), st[2:])
        else:
            _md_runs(d.add_paragraph(), st)
    path = OUTPUT_DIR / f"{_safe(doc['title'] or doc['kind'])}_{doc['id']}.docx"
    d.save(str(path))
    return path


def markdown_to_html(md: str, kind: str) -> str:
    import html
    out = []
    in_list = False
    for line in md.splitlines():
        st = line.strip()
        esc = html.escape(st)
        esc = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", esc)
        esc = re.sub(r"\*([^*]+)\*", r"<i>\1</i>", esc)
        esc = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1", esc)
        is_li = st.startswith(("- ", "* ", "• "))
        if in_list and not is_li:
            out.append("</ul>")
            in_list = False
        if not st:
            continue
        if st.startswith("# "):
            out.append(f"<h1>{esc[2:]}</h1>")
        elif st.startswith("## "):
            out.append(f"<h2>{esc[3:]}</h2>")
        elif st.startswith("### "):
            out.append(f"<h3>{esc[4:]}</h3>")
        elif is_li:
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{esc[2:]}</li>")
        else:
            out.append(f"<p>{esc}</p>")
    if in_list:
        out.append("</ul>")
    css = """body{font-family:Calibri,Arial,sans-serif;font-size:10.5pt;line-height:1.35;color:#111;margin:0}
h1{font-size:20pt;margin:0 0 2px}h2{font-size:11.5pt;text-transform:uppercase;letter-spacing:.04em;
border-bottom:1px solid #444;margin:12px 0 4px;padding-bottom:2px}h3{font-size:10.5pt;margin:6px 0 2px}
p{margin:3px 0}ul{margin:2px 0 4px 18px;padding:0}li{margin:1px 0}"""
    if kind == "cover_letter":
        css += "p{margin:0 0 10px}body{font-size:11pt;line-height:1.5}"
    return f"<!doctype html><html><head><meta charset='utf-8'><style>{css}</style></head><body>{''.join(out)}</body></html>"


def export_pdf(doc: dict) -> Path:
    from .agent.browser import in_own_thread, launch_headless
    path = OUTPUT_DIR / f"{_safe(doc['title'] or doc['kind'])}_{doc['id']}.pdf"
    html_doc = markdown_to_html(doc["content"], doc["kind"])

    def render() -> None:
        with launch_headless() as page:
            page.set_content(html_doc, wait_until="load")
            page.pdf(path=str(path), format="A4",
                     margin={"top": "14mm", "bottom": "14mm", "left": "16mm", "right": "16mm"}, print_background=True)

    in_own_thread(render)
    return path
