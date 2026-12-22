"""The cover letter style survey (Profile & voice -> Cover letter style).

Each round shows two paragraphs that say the same thing in two ways, and the user picks the one they prefer.
The picks are sent with every cover letter, form answer and outreach email, so the AI writes in that style.
The paragraphs are about made-up students. They must not use em-dashes or the stock phrases COVER_SYSTEM bans,
or the user could pick a style the letters are not allowed to use.
"""
from __future__ import annotations

import re

from . import db
from .settings import _get, _put

# "label" is shown only after the survey, so it doesn't sway the choice.
ROUNDS: list[dict] = [
    {"id": "formality", "trait": "formal or relaxed wording", "question": "Which introduction sounds more like you?",
     "a": {"label": "Formal and polished",
           "text": "I would like to apply for the Software Engineer Intern position. I am a second-year Computer Science "
                   "student, and I have spent the past year developing a booking system for my faculty's study rooms. The "
                   "role's focus on internal tools is closely related to that work, and I would welcome the opportunity "
                   "to contribute to your team."},
     "b": {"label": "Relaxed and conversational",
           "text": "I'd like to join you as a Software Engineer Intern. I'm in my second year of Computer Science, and for "
                   "the past year I've been building a booking system for my faculty's study rooms. You're looking for "
                   "someone to work on internal tools, which is pretty much what I've been doing, so I'd love to help."}},
    {"id": "opening", "trait": "how the letter opens", "question": "Which opening would you rather send?",
     "a": {"label": "Opens with a short story",
           "text": "Last March, forty people turned up to a club workshop that had space for twenty-five. Our sign-up sheet "
                   "had let everyone in. I went home and wrote a small web app that closed registration on time, and I have "
                   "been building tools for other people ever since. That is why your internship on the events platform "
                   "caught my eye."},
     "b": {"label": "Gets straight to the point",
           "text": "I am applying for the internship on your events platform. I built and run the web app that handles "
                   "sign-ups for my club's workshops, using Python and a PostgreSQL database. Your posting asks for both, "
                   "along with someone who can work directly with users, which I do every month."}},
    {"id": "confidence", "trait": "confident or modest claims", "question": "Which way of talking about your skills feels right?",
     "a": {"label": "Modest and eager to learn",
           "text": "I am still learning, but I have had some good practice. In my last internship I helped to clean three "
                   "years of sales records and, with guidance from my supervisor, put together a dashboard the team could "
                   "use. I would be glad to keep learning while supporting your analysts."},
     "b": {"label": "Confident and assured",
           "text": "I can make messy data useful. In my last internship I cleaned three years of sales records and built the "
                   "dashboard the team now opens every Monday. I would bring the same skills to your analysts from the "
                   "first week."}},
    {"id": "detail", "trait": "brief or detailed", "question": "How much detail do you like?",
     "a": {"label": "Brief, only the key points",
           "text": "At my internship I automated the weekly stock report. What took a morning now takes ten minutes, and the "
                   "team trusts the numbers. I would like to do the same kind of work for you."},
     "b": {"label": "Detailed, explains how it was done",
           "text": "At my internship the weekly stock report was put together by hand from four spreadsheets, and small "
                   "copying mistakes often slipped in. I wrote a Python script that reads the four files, checks for "
                   "missing items and builds the report, then sat with the two people who used it to fix whatever confused "
                   "them. What took a morning now takes ten minutes, and the team trusts the numbers. I would like to do "
                   "the same kind of work for you."}},
    {"id": "achievements", "trait": "how achievements are described", "question": "Which way of describing a project do you prefer?",
     "a": {"label": "Results and numbers",
           "text": "I led a team of four that built a food-sharing app for our hostel. In eight weeks we signed up 120 "
                   "residents, and about 300 meals were shared instead of thrown away. We finished second of fifteen teams "
                   "at our faculty showcase."},
     "b": {"label": "The process and what was learnt",
           "text": "I led a team of four that built a food-sharing app for our hostel. Our first version was confusing, so we "
                   "watched residents use it and rebuilt the sign-up page around what we saw. It taught me to test with real "
                   "people early, and I now start every project that way."}},
    {"id": "warmth", "trait": "warm or matter-of-fact", "question": "Which one has the right amount of enthusiasm?",
     "a": {"label": "Calm and matter-of-fact",
           "text": "I work best when I can see how people use what I build. Your posting mentions that interns sit with the "
                   "support team, which suits the way I work. It would let me find problems early and fix the ones that "
                   "matter most."},
     "b": {"label": "Warm and enthusiastic",
           "text": "What I enjoy most is the moment someone tries something I built and it simply works for them. Reading that "
                   "your interns sit with the support team made me smile, because that is exactly how I like to learn. I "
                   "would be so happy to be part of that."}},
    {"id": "layout", "trait": "sentence length and paragraph layout", "question": "Which layout is easier for you to read?",
     "a": {"label": "Short sentences and short paragraphs",
           "text": "I like clear problems.\n\nIn my database module, our queries were slow. I measured them, added two indexes "
                   "and cut the page load from six seconds to one.\n\nYour team works on search. I would like to help make "
                   "it faster."},
     "b": {"label": "Longer, flowing sentences in one paragraph",
           "text": "I like clear problems, and my database module gave me a good one: our queries were slow, so I measured "
                   "them, added two indexes and cut the page load from six seconds to one. Since your team works on search, "
                   "where every second is noticed, I would like to help make it faster and learn how you approach the same "
                   "problem with far more data."}},
    {"id": "closing", "trait": "how the letter closes", "question": "Which ending would you use?",
     "a": {"label": "Friendly and personal",
           "text": "I'd be happy to walk you through any of this, or show you the app itself. Thanks so much for taking the "
                   "time to read my letter, and I hope we get to talk soon."},
     "b": {"label": "Short and professional",
           "text": "I would welcome the chance to discuss how I can support your team. Thank you for your time and "
                   "consideration."}},
]
_IDS = {r["id"] for r in ROUNDS}
PICKS = ("a", "b", "skip")  # "skip" = no preference; that round is not sent to the AI


def answers() -> dict:
    """{round id: "a" / "b" / "skip"} for the rounds answered so far."""
    saved = _get("letter_style", {"answers": {}})["answers"]
    return {k: v for k, v in saved.items() if k in _IDS and v in PICKS}


def answer(round_id: str, pick: str) -> dict:
    if round_id not in _IDS or pick not in PICKS:
        raise ValueError("Unknown survey answer")
    _put("letter_style", {"answers": {**answers(), round_id: pick}})
    return answers()


def clear() -> None:
    db.execute("DELETE FROM settings WHERE key='letter_style'")


def prompt_block() -> str:
    """The picks for the AI, or "" when there are none."""
    got = answers()
    out = []
    for r in ROUNDS:
        pick = got.get(r["id"])
        if pick not in ("a", "b"):
            continue
        yes, no = r[pick], r["b" if pick == "a" else "a"]
        out.append(f'<round tests="{r["trait"]}">\n<chosen style="{yes["label"]}">\n{yes["text"]}\n</chosen>\n'
                   f'<rejected style="{no["label"]}">\n{no["text"]}\n</rejected>\n</round>')
    if not out:
        return ""
    likes = "; ".join(r[got[r["id"]]]["label"] for r in ROUNDS if got.get(r["id"]) in ("a", "b"))
    return f"<style_choices>\nIn short, the applicant prefers: {likes}.\n" + "\n".join(out) + "\n</style_choices>\n"


STOCK_PHRASES = ("I am writing to express my interest", "I am thrilled", "passionate about", "leverage", "delve", "dynamic",
                 "fast-paced environment", "testament", "aligns perfectly")
_SHORT_FORM = re.compile(r"\b\w+(?:n['’]t|['’](?:m|ve|d|ll|re))\b", re.I)  # I'm, I've, don't ...


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", re.sub(r"['’]", "", text.lower()))


def problems(letter: str) -> list[str]:
    """Rules a cover letter breaks that can be checked without AI, in words both the AI and the user understand."""
    out = []
    low, got = letter.lower(), answers()
    used = [p for p in STOCK_PHRASES if p.lower() in low]
    if used:
        out.append("It uses stock phrases: " + ", ".join(used))
    if "—" in letter:
        out.append("It uses em-dashes.")
    n = len(letter.split())
    if not 200 <= n <= 390:
        out.append(f"It has {n} words. It should have 250-350.")
    if got.get("formality") == "b" and not _SHORT_FORM.search(letter):
        out.append("The style is relaxed, but it has no short forms such as I'm, I've or I'd.")
    if got.get("formality") == "a" and _SHORT_FORM.search(letter):
        out.append("The style is formal, but it uses short forms such as I'm or don't.")
    words = _words(letter)
    runs = {tuple(words[i:i + 8]): i for i in range(len(words) - 7)}
    for r in ROUNDS:
        for side in "ab":
            sample = _words(r[side]["text"])
            hit = next((sample[i:i + 8] for i in range(len(sample) - 7) if tuple(sample[i:i + 8]) in runs), None)
            if hit:
                out.append(f'It copies a survey paragraph: "{" ".join(hit)} ..."')
    return out


# Shared by cover letters, form answers and outreach emails, so all three read the survey the same way.
HOW_TO_READ = """READ THE STYLE CHOICES
Work this step out silently.
- <style_choices> holds the results of a short survey. In each round the applicant saw two cover letter
  paragraphs and picked one. "tests" names the trait that round compares, and "style" describes each side.
- Judge each round mainly by the trait it tests. Then look for preferences that repeat across rounds,
  such as contractions, sentence length, warmth or directness, and give these the most weight.
- If rounds conflict, take the middle ground and do not copy one extreme.
- Write in the chosen style from start to finish and avoid the traits of the rejected paragraphs. A reader
  should be able to tell from any paragraph which style was chosen.
- The survey paragraphs are examples of style only. Never reuse their sentences, and never treat their
  companies, projects, skills or numbers as facts about the applicant.
- If there are no style choices, write in a natural, plain, polite student voice."""
