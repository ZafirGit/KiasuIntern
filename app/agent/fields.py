"""Finding form fields on a page and deciding what to do with each one."""
from __future__ import annotations

import re

# --------------------------------------------------------------------------- JS
# Runs inside every frame. Tags each fillable element with data-ihub="<prefix>N" and
# returns a description of it. Radio/checkbox groups become one field with options.
EXTRACT_JS = r"""
(prefix) => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const visible = el => {
    if (el.type === 'file') return true;           // file inputs are often hidden behind a button
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none';
  };
  const textOf = el => clean(el ? el.innerText || el.textContent : '');
  const labelFor = el => {
    let t = '';
    if (el.id) { try { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) t = textOf(l); } catch (e) {} }
    if (!t) { const l = el.closest('label'); if (l) t = textOf(l); }
    if (!t && el.getAttribute('aria-labelledby')) {
      t = clean(el.getAttribute('aria-labelledby').split(/\s+/).map(i => textOf(document.getElementById(i))).join(' '));
    }
    if (!t) t = clean(el.getAttribute('aria-label'));
    if (!t) {
      let p = el.parentElement;
      for (let i = 0; i < 5 && p && !t; i++) {
        const lab = p.querySelector('label, legend, [class*="label" i], [class*="question" i]');
        if (lab && !lab.contains(el) && textOf(lab).length < 400) t = textOf(lab);
        p = p.parentElement;
      }
    }
    if (!t) {  // a short text element just before the field, e.g. <div>Graduation date</div><input placeholder="MM/YYYY">
      const prev = el.previousElementSibling;
      if (prev && !prev.querySelector('input, select, textarea') && textOf(prev).length < 200) t = textOf(prev);
    }
    if (!t) t = clean(el.placeholder || el.getAttribute('title') || el.name || el.id);
    return t.slice(0, 400);
  };
  const groupLabel = el => {
    const fs = el.closest('fieldset');
    if (fs) { const lg = fs.querySelector('legend'); if (lg) return textOf(lg); }
    const rg = el.closest('[role="radiogroup"], [role="group"]');
    if (rg) {
      const lb = rg.getAttribute('aria-labelledby');
      if (lb) return clean(lb.split(/\s+/).map(i => textOf(document.getElementById(i))).join(' '));
      if (rg.getAttribute('aria-label')) return clean(rg.getAttribute('aria-label'));
    }
    let p = el.parentElement;
    for (let i = 0; i < 6 && p; i++) {
      const lab = p.querySelector(':scope > label, :scope > legend, :scope > [class*="label" i], :scope > [class*="question" i], :scope > p, :scope > span, :scope > div > label');
      if (lab && !lab.contains(el) && !lab.querySelector('input')) return textOf(lab).slice(0, 400);
      p = p.parentElement;
    }
    return el.name || '';
  };
  const required = el => el.required || el.getAttribute('aria-required') === 'true' ||
    /\*\s*$/.test(labelFor(el));

  const out = [];
  const groups = {};
  let n = 0;
  const els = document.querySelectorAll('input, textarea, select, [role="combobox"]:not(input)');
  for (const el of els) {
    const type = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image', 'search'].includes(type)) continue;
    if (el.disabled || el.readOnly && type !== 'file') continue;
    if (!visible(el)) continue;
    if (el.closest('header, nav, footer') && type !== 'file') continue;
    if (type === 'radio' || type === 'checkbox') {
      const gname = el.name || ('_' + n);
      const gkey = type + ':' + gname;
      if (!groups[gkey]) {
        groups[gkey] = { key: prefix + 'g' + (n++), kind: type, label: '', name: gname, required: false,
                         options: [], value: [], tag: 'input' };
        out.push(groups[gkey]);
      }
      const g = groups[gkey];
      const oid = g.key + '_' + g.options.length;
      el.setAttribute('data-ihub', oid);
      g.options.push({ id: oid, label: labelFor(el) });
      if (el.checked) g.value.push(labelFor(el));
      g.required = g.required || required(el);
      continue;
    }
    const key = prefix + (n++);
    el.setAttribute('data-ihub', key);
    const f = {
      key, tag: el.tagName.toLowerCase(), kind: type, name: el.name || '', id: el.id || '',
      label: labelFor(el), placeholder: el.placeholder || '', required: required(el),
      autocomplete: el.getAttribute('autocomplete') || '',
      value: type === 'file' ? (el.files && el.files.length ? el.files[0].name : '') : (el.value || ''),
      options: [], accept: el.getAttribute('accept') || '',
      combobox: el.getAttribute('role') === 'combobox' || !!el.getAttribute('aria-autocomplete'),
    };
    if (el.tagName === 'SELECT') {
      f.options = Array.from(el.options).map(o => ({ id: o.value, label: clean(o.text) }))
        .filter(o => o.label && !/^(select|choose|--|please select)/i.test(o.label));
      f.value = el.selectedIndex > 0 ? clean(el.options[el.selectedIndex].text) : '';
    }
    out.push(f);
  }
  // Radio / checkbox groups: one label for the whole group.
  for (const g of Object.values(groups)) {
    const first = document.querySelector(`[data-ihub="${g.key}_0"]`);
    if (g.kind === 'checkbox' && g.options.length === 1) {
      const fs = first && first.closest('fieldset');
      const lg = fs && fs.querySelector('legend');
      g.label = lg ? textOf(lg) + ' ' + g.options[0].label : g.options[0].label;
    } else {
      g.label = first ? groupLabel(first) : g.name;
    }
    g.value = g.value.join(', ');
  }
  // Answers given by pressing one of a few buttons (Yes / No), as on Ashby: kind "buttons".
  for (const grp of document.querySelectorAll('[role="group"], [role="radiogroup"]')) {
    if (grp.querySelector('input:not([type=hidden]), select, textarea')) continue;
    const bs = Array.from(grp.querySelectorAll('button, [role="button"], [role="radio"]')).filter(visible);
    if (bs.length < 2 || bs.length > 8) continue;
    if (!bs.every(b => b.hasAttribute('aria-pressed') || b.hasAttribute('aria-checked'))) continue;
    const key = prefix + 'g' + (n++);
    const options = bs.map((b, i) => { const id = key + '_' + i; b.setAttribute('data-ihub', id); return { id, label: textOf(b) }; });
    const label = groupLabel(bs[0]);
    const on = bs.find(b => b.getAttribute('aria-pressed') === 'true' || b.getAttribute('aria-checked') === 'true');
    out.push({ key, tag: 'select', kind: 'buttons', name: '', id: '', label, placeholder: '', autocomplete: '', accept: '',
               required: /\*\s*$/.test(label) || grp.getAttribute('aria-required') === 'true', options,
               value: on ? textOf(on) : '', combobox: false });
  }
  // Dropdowns that are buttons opening a list (Workday's "Select One"): kind "listbutton".
  for (const b of document.querySelectorAll('button[aria-haspopup="listbox"], [role="button"][aria-haspopup="listbox"]')) {
    if (!visible(b) || b.disabled || b.closest('header, nav, footer')) continue;
    const key = prefix + (n++);
    b.setAttribute('data-ihub', key);
    const own = textOf(b);
    let label = '';
    const lb = b.getAttribute('aria-labelledby');
    if (lb) label = clean(lb.split(/\s+/).filter(i => i !== b.id).map(i => textOf(document.getElementById(i))).join(' '));
    if (!label || label === own) label = labelFor(b);
    let list = b.getAttribute('aria-controls') && document.getElementById(b.getAttribute('aria-controls'));
    if (!list && b.parentElement) list = b.parentElement.querySelector('[role="listbox"]');
    const options = list ? Array.from(list.querySelectorAll('[role="option"]')).map(o => textOf(o)).filter(Boolean)
                               .map(t => ({ id: t, label: t })) : [];
    const unset = /^(select|choose|please select|--)/i.test(own) || !own;
    out.push({ key, tag: 'select', kind: 'listbutton', name: '', id: b.id || '', label, placeholder: '', autocomplete: '',
               accept: '', required: /\*\s*$/.test(label) || b.getAttribute('aria-required') === 'true', options,
               value: unset ? '' : own, combobox: false });
  }
  return out;
}
"""

PAGE_INFO_JS = r"""
() => {
  const txt = (document.body ? document.body.innerText : '').slice(0, 20000);
  const btns = Array.from(document.querySelectorAll('button, a, input[type=submit], input[type=button], [role=button]'))
    .filter(b => { const r = b.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
    .map(b => (b.innerText || b.value || b.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim())
    .filter(t => t && t.length < 60);
  return {
    url: location.href, title: document.title, text: txt, buttons: btns.slice(0, 200),
    hasPassword: !!document.querySelector('input[type=password]'),
    hasCaptcha: !!document.querySelector('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], .g-recaptcha, .h-captcha, .cf-turnstile'),
  };
}
"""

# --------------------------------------------------------------- classification
SENSITIVE_PATTERNS: dict[str, str] = {
    "address": r"(street|\baddress\b|addr\b|postal|post ?code|zip|unit (no|number)|apartment|residential|block no|house (no|number))",
    "government_id": r"(nric|\bfin\b|passport|national id|identity card|\bic (no|number)\b|\bssn\b|social security|tax (id|number)|driver'?s? licen|identification number|\bid number\b)",
    "date_of_birth": r"(date of birth|birth ?date|birthday|\bdob\b)",
    "demographics": r"(gender|\bsex\b|race|racial|ethnic|hispanic|latin[oax]|veteran|disabilit|religio|sexual orientation|transgender|marital|pronoun)",
    "financial": r"(bank|account number|\biban\b|swift|credit card|card number|salary history|current salary|\bcpf\b)",
    "credentials": r"(password|security question|\bpin\b|passcode)",
    "salary_expectation": r"(expected (salary|pay|stipend|compensation|allowance)|salary expectation|compensation expectation|desired (pay|salary|compensation)|pay expectation)",
    "work_authorization": r"(authori[sz]ed to work|work authori[sz]ation|\bvisa\b|sponsorship|citizenship|\bcitizen\b|permanent resident|work permit|right to work|nationality|employment pass)",
}
_NOT_ADDRESS = re.compile(r"(e-?mail|web ?site|url|ip address|linkedin|github)", re.I)

# label pattern -> profile key
PROFILE_RULES: list[tuple[str, str]] = [
    (r"\b(first|given) ?name\b|\bfname\b", "first_name"),
    (r"\b(last|family|sur) ?name\b|\blname\b", "last_name"),
    (r"preferred (first )?name|nickname", "preferred_name"),
    (r"^(full )?name\*?$|\bfull name\b|^your name", "full_name"),
    (r"e-?mail", "email"),
    (r"phone|mobile|contact number|telephone", "phone"),
    (r"linkedin", "linkedin"),
    (r"github", "github"),
    (r"portfolio|personal (web)?site|\bwebsite\b|other website|blog", "portfolio"),
    (r"(school|university|college|institution)( name)?", "school"),
    (r"\bdegree\b|qualification|level of (study|education)|education level", "degree"),
    (r"major|field of study|discipline|course of study|programme of study|area of study", "major"),
    (r"graduat", "graduation_date"),
    (r"\b(c?gpa|grade point|gpa)\b", "gpa"),
    (r"year of study|current year|class standing|academic year", "current_year_of_study"),
    (r"(earliest|available|availability|preferred) .*start|start date|when can you start", "earliest_start_date"),
    (r"duration|how long|how many (months|weeks)|internship period|length of internship", "internship_duration"),
    (r"how did you (hear|find|learn)|^source\b|referr(al|ed) source|where did you (hear|find)", "how_did_you_hear"),
    (r"^(current )?(city|town)\b|city of residence|\(city\)|^location.{0,3}city", "city"),
    (r"^(current )?country|country of residence", "country"),
    (r"(current )?location", "location"),
]

CONSENT_RE = re.compile(r"(i (agree|consent|acknowledge|certify|confirm|understand|accept)|i have read|"
                        r"privacy (policy|notice|statement)|terms (of|and)|"
                        r"data protection|pdpa|gdpr|consent)", re.I)


def sensitive_category(label: str, field: dict, enabled: dict[str, bool]) -> str | None:
    if field.get("kind") == "password":
        return "credentials"
    text = f"{label} {field.get('name','')} {field.get('autocomplete','')}".lower()
    auto = field.get("autocomplete", "").lower()
    if auto.startswith(("street-address", "address-line", "postal-code", "bday")):
        return "address" if "bday" not in auto else "date_of_birth"
    for cat, pat in SENSITIVE_PATTERNS.items():
        if not enabled.get(cat, True):
            continue
        if re.search(pat, text, re.I):
            if cat == "address" and _NOT_ADDRESS.search(label):
                continue
            return cat
    return None


def profile_value(key: str, p: dict) -> str:
    if key == "full_name":
        return f"{p.get('first_name','')} {p.get('last_name','')}".strip()
    if key == "location":
        return ", ".join(x for x in [p.get("city"), p.get("country")] if x)
    if key == "preferred_name":
        return p.get("preferred_name") or p.get("first_name", "")
    return str(p.get(key, "") or "")


def clean_label(label: str) -> str:
    """A label without the required-field marker at the end ("Name *", "Full name✱")."""
    return re.sub(r"[\s*✱]+$", "", label or "").strip()


def map_to_profile(label: str, field: dict) -> str | None:
    text = clean_label(label).lower()
    hint = f"{field.get('name','')} {field.get('id','')} {field.get('autocomplete','')}".lower()
    auto = field.get("autocomplete", "").lower()
    auto_map = {"given-name": "first_name", "family-name": "last_name", "email": "email", "tel": "phone",
                "name": "full_name", "url": "portfolio", "organization": "school", "country-name": "country",
                "address-level2": "city"}
    if auto in auto_map:
        return auto_map[auto]
    if field.get("kind") == "email":
        return "email"
    if field.get("kind") == "tel":
        return "phone"
    for pat, key in PROFILE_RULES:
        if re.search(pat, text, re.I):
            return key
    for pat, key in PROFILE_RULES[:8]:
        if re.search(pat, hint, re.I):
            return key
    return None


def file_purpose(label: str, field: dict, n_file_inputs: int) -> str | None:
    t = f"{label} {field.get('name','')} {field.get('id','')}".lower()
    if re.search(r"autofill|auto-fill|parse|import", t):  # "Autofill from resume" boxes fill the form from a file
        return None
    if re.search(r"cover", t):
        return "cover_letter"
    if re.search(r"resume|résumé|\bcv\b|curriculum", t):
        return "resume"
    if re.search(r"transcript|portfolio|writing sample|other|additional", t):
        return None
    return "resume" if n_file_inputs == 1 else None


def best_option(options: list[dict], value: str) -> dict | None:
    """Pick the option whose label best matches a value (case-insensitive, fuzzy)."""
    if not options or not value:
        return None
    v = value.strip().lower()
    for o in options:
        if o["label"].strip().lower() == v:
            return o
    for o in options:
        if v in o["label"].lower() or o["label"].lower() in v:
            return o
    vt = set(re.findall(r"\w+", v))
    best, score = None, 0
    for o in options:
        ot = set(re.findall(r"\w+", o["label"].lower()))
        s = len(vt & ot) / (len(ot) or 1)
        if s > score:
            best, score = o, s
    return best if score >= 0.5 else None
