"""Checks a tailored resume against the master resume. The AI is told what it must not touch; this makes sure of it.

Only jobs, projects and a summary may change. Every other section, and the name and contact details at the top, is locked.
"""
from __future__ import annotations

import re

_HEADING = re.compile(
    r"\b(education|qualifications?|academics?|skills?|experiences?|employment|work history|internships?|projects?|references?|referees|"
    r"certifications?|certificates|licen[cs]es|awards?|honou?rs|achievements|scholarships|languages|leadership|activities|"
    r"extra-?curriculars?|co-?curriculars?|cca|volunteer(ing)?|community|national service|availability|summary|profile|"
    r"objective|about me|interests|hobbies|publications|courses|coursework|training|hackathons|competitions|"
    r"additional information|contact|personal (particulars|details))\b", re.I)
_CHANGEABLE = re.compile(r"\b(experiences?|employment|work history|internships?|projects?|summary|profile|objective|about me)\b", re.I)
_LOCKED = re.compile(r"\b(leadership|volunteer(ing)?|community|extra-?curriculars?|co-?curriculars?|cca|national service)\b", re.I)
_BULLET = re.compile(r"^\s*(?:[-*•●▪◦‣·○■–]|o(?=\s))\s*")


def _heading(line: str) -> str | None:
    """The heading's text if the line is one. An all-caps line that isn't a usual resume heading is left alone:
    it may be an employer's name inside a job."""
    if line.startswith("## "):
        return line[3:].strip(" *:")
    s = line.strip(" #*:\t")
    if not s or _BULLET.match(line) or len(s.split()) > 5 or re.search(r"[\d|@,;.]", s) or ":" in s:
        return None
    capital = s.isupper() or all(w[0].isupper() or w.lower() in ("and", "of", "in", "&") for w in s.split() if w[0].isalpha())
    return s if capital and _HEADING.search(s) else None


def sections(text: str) -> list[tuple[str, list[str]]]:
    """[(heading, lines), ...]. The first one has no heading: the name and contact details."""
    out: list[tuple[str, list[str]]] = [("", [])]
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        first = len(out) == 1 and not out[0][1]
        h = None if first else _heading(line.strip())
        if h:
            out.append((h, []))
        else:
            out[-1][1].append(line.strip())
    return out


def tidy(resume: str) -> str:
    """Use '## ' for every heading and '- ' for every bullet; the AI sometimes keeps the master resume's own signs."""
    out: list[str] = []
    for line in resume.splitlines():
        line = line.strip()
        if any(out) and not line.startswith("#") and (h := _heading(line)):
            line = f"## {h}"
        elif not line.startswith(("**", "*")) and _BULLET.match(line):
            line = "- " + _BULLET.sub("", line)
        out.append(line)
    return "\n".join(out).strip()


def _key(heading: str) -> str:
    return re.sub(r"[^a-z]", "", heading.lower().replace("&", "and"))


def changeable(heading: str) -> bool:
    return bool(_CHANGEABLE.search(heading)) and not _LOCKED.search(heading)


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9+#]", "", text.lower())


def _line_kept(line: str, squashed: str) -> bool:
    words = [w for w in re.findall(r"[a-z0-9+#]+", line.lower()) if len(w) > 1]
    lost = [w for w in words if w not in squashed]
    return not any(re.search(r"\d", w) for w in lost) and len(lost) <= 0.12 * len(words)


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def problems(master: str, resume: str, bank: str = "") -> list[str]:
    """What the tailored resume got wrong, in words that make sense to both the AI and the user."""
    want, got = sections(master), sections(resume)
    if not any(changeable(h) for h, _ in want[1:]):  # the master's layout isn't clear enough to know what is locked
        want = []
    have = {_key(h): "\n".join(lines) for h, lines in got}
    out = []
    for heading, lines in want:
        if _key(heading) not in have:
            out.append(f'The section "{heading}" is missing or was renamed.')
        elif not changeable(heading):
            squashed = _squash(have[_key(heading)])
            out += [f'{heading or "Name and contact details"}: this line is missing or was changed: "{_BULLET.sub("", ln)}"'
                    for ln in lines if not _line_kept(ln, squashed)]
    if want:
        names = {_key(h) for h, _ in want}
        out += [f'The section "{h}" is not in the master resume.' for h, _ in got if _key(h) not in names]
        order = [_key(h) for h, _ in want if _key(h) in have]
        if order != [_key(h) for h, _ in got if _key(h) in names]:
            out.append("The sections are not in the master resume's order.")
    for mail in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", master):
        if _squash(mail) not in _squash(resume) and not any(mail in p for p in out):
            out.append(f"This email address is missing: {mail}")
    known = _numbers(master) | _numbers(bank)
    known |= {n[2:] for n in known if re.fullmatch(r"20\d\d", n)}  # 2025 may be written '25
    digits = re.sub(r"\D", "", master + bank)  # a phone number may be spaced differently
    new = [n for n in sorted(_numbers(resume) - known) if len(n) < 5 or n.replace(".", "") not in digits]
    if new:
        out.append("These numbers are not in the master resume or the experience bank: " + ", ".join(new[:8]))
    return out


def restore_sections(master: str, resume: str) -> tuple[str, list[str]]:
    """Put back locked sections the AI left out completely, in the master resume's order. -> (resume, headings put back)"""
    want = sections(master)
    if not any(changeable(h) for h, _ in want[1:]):
        return resume, []
    back = []
    for i, (heading, lines) in enumerate(want):
        have = [_key(h) for h, _ in sections(resume)]
        if not heading or changeable(heading) or _key(heading) in have:
            continue
        block = [f"## {heading}"] + ["- " + _BULLET.sub("", ln) if _BULLET.match(ln) else ln for ln in lines]
        later = {_key(h) for h, _ in want[i + 1:]}
        rows = resume.rstrip().splitlines()
        at = next((n for n, r in enumerate(rows) if r.startswith("## ") and _key(r[3:]) in later), len(rows))
        resume = "\n".join(rows[:at] + ([""] if at == len(rows) else []) + block + [""] + rows[at:]).rstrip()
        back.append(heading)
    return resume, back
