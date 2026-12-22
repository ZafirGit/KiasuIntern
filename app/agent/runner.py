"""Application agents.

Each agent opens the posting in a visible browser, follows the Apply button through to the
company's own application site (Greenhouse, Lever, Ashby, Workday, SmartRecruiters, …),
fills what it can from your profile, and stops to ask you in the web UI for anything
sensitive or unknown. Sensitive answers are kept in memory only and typed straight into the
page; they are never written to disk or sent to the AI.

By default the agent stops before the final Submit so you can review the form.
"""
from __future__ import annotations

import json
import queue
import re
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

from playwright.sync_api import Error as PWError
from playwright.sync_api import sync_playwright

from .. import applications, db, documents, llm
from ..config import BROWSER_PROFILE_DIR, SCREENSHOT_DIR, UPLOAD_DIR
from ..settings import get_profile, get_settings
from . import fields as F
from .browser import launch_agent_context, win_event_loop_fix

MAX_WORKERS = 3

FIND_BUTTONS_JS = r"""
(prefix) => {
  const out = [];
  let n = 0;
  for (const b of document.querySelectorAll('button, a, input[type=submit], input[type=button], [role=button]')) {
    const r = b.getBoundingClientRect();
    if (r.width === 0 || r.height === 0 || b.disabled) continue;
    const t = (b.innerText || b.value || b.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
    if (!t || t.length > 60) continue;
    const id = prefix + 'b' + (n++);
    b.setAttribute('data-ihub-btn', id);
    // In an open pop-up? Covered by something else (e.g. a pop-up on top of it)?
    const modal = !!b.closest('dialog[open], [role="dialog"], [aria-modal="true"]');
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    let top = true;
    if (cx >= 0 && cy >= 0 && cx < innerWidth && cy < innerHeight) {
      const e = document.elementFromPoint(cx, cy);
      top = !!e && (e === b || b.contains(e) || e.contains(b));
    }
    // The text around the button, e.g. "Education Add"
    let ctx = '', p = b.parentElement;
    for (let i = 0; i < 3 && p && !ctx; i++) {
      const pt = (p.innerText || '').replace(/\s+/g, ' ').trim();
      if (pt.length > t.length + 2) ctx = pt.slice(0, 160);
      p = p.parentElement;
    }
    out.push({ id, text: t, tag: b.tagName.toLowerCase(), type: b.getAttribute('type') || '', modal, top, ctx });
  }
  return out;
}
"""

APPLY_RE = re.compile(r"^((easy |quick )?apply( now| here| online| manually| for (this|the) (job|position|role))?|"
                      r"start (your |my )?application|"
                      r"i'?m interested|apply manually|apply on (the )?company (site|website)|begin application)\W*$", re.I)
APPLY_SKIP_RE = re.compile(r"(linkedin|indeed|seek|glassdoor|google|facebook|resume parser|autofill with)", re.I)
NEXT_RE = re.compile(r"^(next( step| page)?|continue|save (and|&) continue|save (and|&) next|proceed|review( application)?|"
                     r"next: .*)\W*$", re.I)
SUBMIT_RE = re.compile(r"^(submit( application| my application| your application)?|send application|"
                       r"apply|finish|complete( application)?|submit & finish)\W*$", re.I)
CONFIRM_RE = re.compile(r"(thank(s| you) for (applying|your (application|interest))|application (has been |was )?(received|submitted|sent)|"
                        r"we('ve| have) received your application|successfully (submitted|applied))", re.I)
ADD_RE = re.compile(r"^(\+\s*)?add( another| more| education| website| link)?s?$", re.I)
ADD_FOR = {"school": re.compile(r"education|school|universit", re.I),
           "portfolio": re.compile(r"website|links?\b|portfolio|social", re.I)}
LOGIN_RE = re.compile(r"(sign in|log in|login|create (an )?account|sign up|register|singpass|forgot (your )?password)", re.I)


@dataclass
class Control:
    event: threading.Event = field(default_factory=threading.Event)
    answers: dict = field(default_factory=dict)      # in-memory only
    command: str | None = None
    cancel: bool = False


_controls: dict[int, Control] = {}
_queue: "queue.Queue[int]" = queue.Queue()
_workers: list[threading.Thread] = []
_workers_lock = threading.Lock()


# ------------------------------------------------------------------ public API
def enqueue(job_id: int | None, url: str | None = None) -> int:
    job = db.query_one("SELECT * FROM jobs WHERE id=?", (job_id,)) if job_id else None
    start = url or (job and (job.get("apply_url") or job.get("url")))
    if not start:
        raise ValueError("No URL to apply to")
    if documents.no_automation(start):
        raise ValueError("LinkedIn, Indeed and similar job boards don't allow automated visitors. Add the job to your Job Tracker and "
                         "apply yourself, or follow Apply to the company's own site and paste that address on Agent Applications.")
    now = db.now_iso()
    run_id = db.execute(
        "INSERT INTO agent_runs(job_id, start_url, status, message, created_at, updated_at) VALUES(?,?,?,?,?,?)",
        (job_id, start, "queued", "Waiting for a free agent", now, now))
    _controls[run_id] = Control()
    if job_id:
        if job["app_status"] in ("new", "saved", "ignored"):
            applications.set_job_status(job_id, "applying", "Agent started")
    _ensure_workers()
    _queue.put(run_id)
    return run_id


def submit_answers(run_id: int, answers: dict[str, str], skipped: list[str]) -> None:
    c = _controls.get(run_id)
    if not c:
        raise ValueError("This agent is no longer running")
    c.answers.update({k: v for k, v in answers.items() if v not in (None, "")})
    for k in answers:
        db.execute("UPDATE input_requests SET status='answered' WHERE run_id=? AND field_key=?", (run_id, k))
    for k in skipped:
        c.answers[k] = None
        db.execute("UPDATE input_requests SET status='skipped' WHERE run_id=? AND field_key=?", (run_id, k))
    c.command = "answers"
    c.event.set()


def send_command(run_id: int, cmd: str) -> None:
    c = _controls.get(run_id)
    if not c:
        if cmd == "cancel":
            db.execute("UPDATE agent_runs SET status='cancelled', updated_at=? WHERE id=? AND status NOT IN "
                       "('submitted','done','failed')", (db.now_iso(), run_id))
            return
        raise ValueError("This agent is no longer running")
    if cmd == "cancel":
        c.cancel = True
    c.command = cmd
    c.event.set()


def recover_stale_runs() -> None:
    """On startup, any run that was mid-flight when the app stopped is marked as interrupted."""
    live = "status IN ('queued','running','waiting_input','waiting_user','ready_to_submit')"
    jobs = db.query(f"SELECT DISTINCT job_id FROM agent_runs WHERE job_id IS NOT NULL AND {live}")
    db.execute(f"UPDATE agent_runs SET status='failed', message='Interrupted: the app was restarted' WHERE {live}")
    for j in jobs:
        applications.agent_stopped(j["job_id"], "The agent was interrupted")
    db.execute("UPDATE input_requests SET status='skipped' WHERE status='pending'")


def _ensure_workers() -> None:
    with _workers_lock:
        alive = [w for w in _workers if w.is_alive()]
        _workers[:] = alive
        while len(_workers) < MAX_WORKERS:
            idx = len(_workers)
            t = threading.Thread(target=_worker, args=(idx,), daemon=True, name=f"agent-{idx}")
            t.start()
            _workers.append(t)


def _worker(idx: int) -> None:
    pw = None
    ctx = None
    while True:
        run_id = _queue.get()
        ctrl = _controls.get(run_id)
        if not ctrl or ctrl.cancel:
            if ctrl:  # cancelled while it waited for a free agent
                _set(run_id, "cancelled", "Cancelled")
                _controls.pop(run_id, None)
            continue
        try:
            if pw is None:
                win_event_loop_fix()
                pw = sync_playwright().start()
            if ctx is None or not _context_alive(ctx):
                ctx = _launch(pw, idx)
            ApplyAgent(run_id, ctx, ctrl).run()
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            _set(run_id, "failed", f"Agent crashed: {e}")
            ctx = None
        finally:
            ctrl.answers.clear()
            _controls.pop(run_id, None)


def _context_alive(ctx) -> bool:
    try:
        _ = ctx.pages
        p = ctx.new_page()
        p.close()
        return True
    except Exception:  # noqa: BLE001
        return False


def _launch(pw, idx: int):
    # Each parallel agent gets its own browser profile so logins persist between runs.
    profile = BROWSER_PROFILE_DIR / f"w{idx}"
    profile.mkdir(parents=True, exist_ok=True)
    return launch_agent_context(pw, profile)


def _set(run_id: int, status: str, message: str = "", **extra) -> None:
    sets = ["status=?", "message=?", "updated_at=?"]
    vals = [status, message, db.now_iso()]
    for k, v in extra.items():
        sets.append(f"{k}=?")
        vals.append(v)
    db.execute(f"UPDATE agent_runs SET {', '.join(sets)} WHERE id=?", (*vals, run_id))
    if status in ("failed", "cancelled"):
        run = db.query_one("SELECT job_id FROM agent_runs WHERE id=?", (run_id,))
        if run and run["job_id"]:
            applications.agent_stopped(run["job_id"], "Agent cancelled" if status == "cancelled" else "The agent stopped before finishing")


class Cancelled(Exception):
    pass


class UserSubmitted(Exception):
    """You pressed 'I submitted it', at whatever point the agent was waiting."""


# ----------------------------------------------------------------- the agent
class ApplyAgent:
    def __init__(self, run_id: int, ctx, ctrl: Control):
        self.run_id = run_id
        self.ctx = ctx
        self.ctrl = ctrl
        self.run = self._run  # keep the public name short
        r = db.query_one("SELECT * FROM agent_runs WHERE id=?", (run_id,))
        self.start_url = r["start_url"]
        self.job = db.query_one("SELECT * FROM jobs WHERE id=?", (r["job_id"],)) if r["job_id"] else None
        self.settings = get_settings()
        self.profile = get_profile()
        self.page = None
        self.frame_of: dict[str, object] = {}
        self.done_labels: set[str] = set()
        self.left_for_user: list[str] = []
        self.shots = 0
        # Set as soon as anything sensitive is (or may be) in the form, and never cleared in this run: the form can
        # stay on the same page with errors, or show your answers again on a review page.
        self.no_shots = False
        self.files = self._prepare_files()
        self.clicked: dict[tuple, int] = {}        # (page, button text) -> times pressed, so the agent never loops
        self.captcha_seen: set[str] = set()       # pages where you were already asked about a CAPTCHA
        self.added: set[str] = set()              # "Add" sections already opened

    # ---------------------------------------------------------------- helpers
    def log(self, msg: str, level: str = "info", shot: bool = False) -> None:
        path = None
        if shot and self.page and not self.no_shots:
            try:
                self.shots += 1
                p = SCREENSHOT_DIR / f"run{self.run_id}_{self.shots:02d}.png"
                self.page.screenshot(path=str(p), full_page=False)
                path = p.name
            except Exception:  # noqa: BLE001
                path = None
        db.execute("INSERT INTO agent_events(run_id, ts, level, message, screenshot) VALUES(?,?,?,?,?)",
                   (self.run_id, db.now_iso(), level, msg, path))
        print(f"[agent {self.run_id}] {msg}", flush=True)

    def status(self, status: str, message: str = "") -> None:
        url = None
        try:
            url = self.page.url.split("?")[0].split("#")[0] if self.page else None  # query strings can hold form data
        except Exception:  # noqa: BLE001
            pass
        _set(self.run_id, status, message, current_url=url)

    def wait(self, status: str, message: str) -> str:
        """Block until the user answers in the web UI. Returns the command."""
        self.ctrl.event.clear()
        self.ctrl.command = None
        self.status(status, message)
        self.log(message, "wait")
        while not self.ctrl.event.wait(1.0):
            pass
        if self.ctrl.cancel:
            raise Cancelled()
        cmd = self.ctrl.command or "continue"
        self.ctrl.event.clear()
        if cmd == "i_submitted":
            raise UserSubmitted()
        self.status("running", "Working…")
        return cmd

    def check_cancel(self) -> None:
        if self.ctrl.cancel:
            raise Cancelled()

    def _prepare_files(self) -> dict[str, str | None]:
        """Resume / cover letter files to upload: the tailored version for this job if one exists."""
        out: dict[str, str | None] = {"resume": None, "cover_letter": None, "cover_letter_text": None}
        if self.job:
            for kind in ("resume", "cover_letter"):
                d = documents.latest_doc(self.job["id"], kind)
                if d:
                    try:
                        out[kind] = str(documents.export_pdf(d))
                    except Exception as e:  # noqa: BLE001
                        self.log(f"Could not turn your tailored {kind.replace('_', ' ')} into a PDF "
                                 f"({str(e).splitlines()[0][:150] if str(e) else 'unknown error'})."
                                 + (" Using your master resume instead." if kind == "resume" else ""), "warn")
                    if kind == "cover_letter":
                        out["cover_letter_text"] = d["content"]
        if not out["resume"]:
            mf = self.profile.get("master_resume_file")
            if mf and (UPLOAD_DIR / mf).exists():
                out["resume"] = str(UPLOAD_DIR / mf)
        return out

    def settle(self, ms: int = 1500) -> None:
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=20000)
        except PWError:
            pass
        try:
            self.page.wait_for_load_state("networkidle", timeout=6000)
        except PWError:
            pass
        self.page.wait_for_timeout(ms)

    def frames(self):
        out = []
        for f in self.page.frames:
            try:
                if f.is_detached():
                    continue
                out.append(f)
            except Exception:  # noqa: BLE001
                continue
        return out

    def extract_fields(self) -> list[dict]:
        allf = []
        self.frame_of = {}
        for i, fr in enumerate(self.frames()):
            try:
                got = fr.evaluate(F.EXTRACT_JS, f"f{i}_")
            except Exception:  # noqa: BLE001
                continue
            for f in got:
                self.frame_of[f["key"]] = fr
                for o in f.get("options") or []:
                    if isinstance(o, dict) and "id" in o:
                        self.frame_of.setdefault(o["id"], fr)
            allf.extend(got)
        return allf

    def buttons(self) -> list[dict]:
        out = []
        for i, fr in enumerate(self.frames()):
            try:
                got = fr.evaluate(FIND_BUTTONS_JS, f"f{i}_")
            except Exception:  # noqa: BLE001
                continue
            for b in got:
                b["frame"] = fr
            out.extend(got)
        return out

    @staticmethod
    def prefer(btns: list[dict], form_frames=()) -> list[dict]:
        """Buttons in an open pop-up first, then ones in the frame that holds the form, then ones not hidden
        behind something; among equals the last one on the page (the form's own button usually comes last)."""
        n = len(btns)

        def rank(ib):
            i, b = ib
            outside = bool(form_frames) and b.get("frame") not in form_frames
            return (not b.get("modal"), outside, not b.get("top", True), n - i)

        return [b for _, b in sorted(enumerate(btns), key=rank)]

    def form_frames(self) -> set:
        return set(self.frame_of.values()) if getattr(self, "frame_of", None) else set()

    def page_key(self) -> str:
        return self.page.url.split("?")[0].split("#")[0]

    def confirmed(self) -> bool:
        """A 'thank you for applying' message on the page or in any frame on it (forms are often in a frame)."""
        for fr in self.frames():
            try:
                text = fr.evaluate("() => document.body ? document.body.innerText.slice(0, 20000) : ''")
            except Exception:  # noqa: BLE001
                continue
            if CONFIRM_RE.search(text or ""):
                return True
        return False

    def open_add_sections(self, btns: list[dict]) -> bool:
        """Press 'Add' for education and website sections when your profile has something to put there."""
        for b in btns:
            if not ADD_RE.match(b["text"]):
                continue
            for key, pat in ADD_FOR.items():
                sig = f"{self.page_key()}|{key}|{b.get('ctx', '')[:60]}"
                if pat.search(b.get("ctx", "")) and F.profile_value(key, self.profile) and sig not in self.added:
                    self.added.add(sig)
                    self.log(f"Opening “{b.get('ctx', '')[:50]}” (pressed {b['text']})")
                    try:
                        self.click_button(b)
                    except PWError:
                        continue
                    return True
        return False

    def click_button(self, b: dict) -> None:
        loc = b["frame"].locator(f'[data-ihub-btn="{b["id"]}"]').first
        before = len(self.ctx.pages)
        try:
            loc.scroll_into_view_if_needed(timeout=5000)
            loc.click(timeout=10000)
        except PWError:
            loc.click(timeout=10000, force=True)
        self.page.wait_for_timeout(2500)
        if len(self.ctx.pages) > before:  # opened in a new tab
            self.page = self.ctx.pages[-1]
            self.log("Application opened in a new tab; following it.")
        self.settle()

    def page_info(self) -> dict:
        try:
            return self.page.evaluate(F.PAGE_INFO_JS)
        except Exception:  # noqa: BLE001
            return {"text": "", "buttons": [], "hasPassword": False, "hasCaptcha": False, "url": self.page.url}

    # ------------------------------------------------------------------ fill
    def loc(self, key: str):
        fr = self.frame_of.get(key) or self.page.main_frame
        return fr.locator(f'[data-ihub="{key}"]').first

    def fill_field(self, f: dict, value) -> bool:
        if value is None or value == "":
            return False
        kind, key = f.get("kind"), f["key"]
        try:
            if kind == "file":
                self.loc(key).set_input_files(value, timeout=10000)
            elif kind == "radio":
                o = F.best_option(f["options"], str(value))
                if not o:
                    return False
                self.loc(o["id"]).check(force=True, timeout=8000)
            elif kind == "checkbox":
                wanted = [v.strip() for v in str(value).split("|")] if "|" in str(value) else [str(value)]
                ok = False
                for w in wanted:
                    if len(f["options"]) == 1 and w.lower() in ("yes", "true", "1", "checked"):
                        o = f["options"][0]
                    else:
                        o = F.best_option(f["options"], w)
                    if o:
                        self.loc(o["id"]).check(force=True, timeout=8000)
                        ok = True
                return ok
            elif kind == "buttons":  # Yes / No buttons
                o = F.best_option(f["options"], str(value))
                if not o:
                    return False
                self.loc(o["id"]).click(timeout=8000)
            elif kind == "listbutton":  # a button that opens a list of options
                el = self.loc(key)
                el.click(timeout=8000)
                self.page.wait_for_timeout(600)
                fr = self.frame_of.get(key) or self.page.main_frame
                opts = fr.locator('[role="option"]:visible')
                texts = [t.strip() for t in opts.all_inner_texts()]
                o = F.best_option([{"id": str(i), "label": t} for i, t in enumerate(texts)], str(value))
                if not o:
                    el.press("Escape")
                    return False
                opts.nth(int(o["id"])).click(timeout=5000)
            elif f.get("tag") == "select":
                o = F.best_option(f["options"], str(value))
                if not o:
                    return False
                self.loc(key).select_option(value=o["id"], timeout=8000)
            elif f.get("combobox"):
                el = self.loc(key)
                el.click(timeout=8000)
                el.fill("", timeout=8000)
                el.type(str(value)[:60], delay=30)
                self.page.wait_for_timeout(900)
                fr = self.frame_of.get(key) or self.page.main_frame
                opt = fr.locator('[role="option"]').filter(has_text=re.compile(re.escape(str(value)[:30]), re.I)).first
                if opt.count():
                    opt.click(timeout=5000)
                else:
                    # Nothing matches the whole answer: search for its first word and take the closest option.
                    el.fill("", timeout=8000)
                    el.type(str(value).split()[0][:30], delay=30)
                    self.page.wait_for_timeout(900)
                    vis = fr.locator('[role="option"]:visible')
                    texts = [t.strip() for t in vis.all_inner_texts()]
                    o = F.best_option([{"id": str(i), "label": t} for i, t in enumerate(texts)], str(value))
                    if o:
                        vis.nth(int(o["id"])).click(timeout=5000)
                    else:
                        el.fill(str(value), timeout=8000)
                        el.press("Enter")
            elif kind == "date":
                self.loc(key).fill(str(value)[:10], timeout=8000)
            else:
                self.loc(key).fill(str(value), timeout=8000)
            return True
        except PWError as e:
            self.log(f"Could not fill “{f['label'][:60]}”: {str(e).splitlines()[0][:150]}", "warn")
            return False

    # ------------------------------------------------------------------ plan
    def plan(self, flds: list[dict]) -> tuple[list, list, list]:
        """Split fields into (auto_fill[(field, value, why)], ask_user[(field, reason, sensitive)], leave[field])."""
        enabled = self.settings.get("sensitive_categories", {})
        auto, ask, leave, unknown = [], [], [], []
        n_files = sum(1 for f in flds if f.get("kind") == "file")
        for f in flds:
            label = f.get("label") or f.get("placeholder") or f.get("name") or ""
            f["label"] = label
            sig = f"{label}|{f.get('kind')}"
            has_value = bool(f.get("value"))
            if F.sensitive_category(label, f, {}):  # all categories, whatever your settings say
                f["sensitive"] = True
                if has_value:  # e.g. an address remembered by your Workday account
                    self.no_shots = True
            if has_value and f.get("kind") != "file":
                continue
            if sig in self.done_labels:
                continue
            if f.get("kind") == "file":
                if has_value:
                    continue
                purpose = F.file_purpose(label, f, n_files)
                path = self.files.get(purpose) if purpose else None
                if path:
                    auto.append((f, path, f"upload {purpose.replace('_', ' ')}"))
                elif f.get("required"):
                    leave.append(f)
                continue
            cat = F.sensitive_category(label, f, enabled)
            if cat == "credentials":
                leave.append(f)
                continue
            # Consent boxes are yours to tick, even when the company's name sounds sensitive ("… Orchid Bank privacy policy").
            if f.get("kind") == "checkbox" and F.CONSENT_RE.search(label + " " + " ".join(o["label"] for o in f["options"])):
                leave.append(f)
                continue
            if cat:
                ask.append((f, cat, True))
                continue
            if f.get("tag") == "textarea" and re.search(r"cover letter", label, re.I) and self.files.get("cover_letter_text"):
                auto.append((f, self.files["cover_letter_text"], "cover letter"))
                continue
            key = F.map_to_profile(label, f)
            if key:
                val = F.profile_value(key, self.profile)
                # A list of choices that has nothing like your answer (e.g. "Phone Device Type": Mobile / Home)
                # is a different question: ask instead.
                opts = f.get("options") or []
                fits = not opts or f.get("kind") == "checkbox" or F.best_option(opts, str(val))
                if val and fits:
                    auto.append((f, val, f"profile: {key}"))
                    continue
            unknown.append(f)

        if unknown:
            auto2, ask2 = self._resolve_unknown(unknown)
            auto += auto2
            ask += ask2
        return auto, ask, leave

    def _resolve_unknown(self, unknown: list[dict]) -> tuple[list, list]:
        auto, ask = [], []
        if not (self.settings.get("use_ai_for_unknown_fields") and llm.available()):
            for f in unknown:
                if f.get("required"):
                    ask.append((f, "unknown", False))
            return auto, ask
        prof = {k: v for k, v in self.profile.items()
                if k not in ("master_resume_text", "master_resume_file", "voice_profile") and v}
        items = []
        for f in unknown:
            items.append({"key": f["key"], "label": f["label"][:300], "type": f.get("kind"),
                          "required": bool(f.get("required")),
                          "options": [o["label"] for o in (f.get("options") or [])][:40]})
        job = self.job or {}
        prompt = (
            f"Role: {job.get('title','')} at {job.get('company','')}\n\n"
            f"Applicant profile (non-sensitive):\n{json.dumps(prof, indent=1)}\n\n"
            f"Resume summary:\n{(self.profile.get('master_resume_text') or '')[:4000]}\n\n"
            f"Form fields:\n{json.dumps(items, indent=1)}")
        system = (
            "You help fill an internship application form for the applicant. For each field decide:\n"
            "- action 'fill' with the exact value (for options, copy one option label exactly) when the profile "
            "or resume clearly answers it, or it is a harmless yes/no that the profile supports;\n"
            "- action 'write' for open questions that need a written answer of a few sentences "
            "(e.g. 'Why do you want to work here?'); leave value empty;\n"
            "- action 'ask_user' when you are not sure, or the answer is personal, legal, sensitive "
            "(address, ID numbers, date of birth, gender, race, disability, veteran status, salary, criminal record, "
            "visa or citizenship), or would be a guess;\n"
            "- action 'skip' for optional fields with no clear answer.\n"
            "Never invent facts. Set sensitive=true for anything personal or sensitive.")
        schema = {
            "type": "object",
            "properties": {"fields": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "action": {"type": "string", "enum": ["fill", "write", "ask_user", "skip"]},
                    "value": {"type": "string"},
                    "sensitive": {"type": "boolean"},
                },
                "required": ["key", "action", "value", "sensitive"],
                "additionalProperties": False}}},
            "required": ["fields"], "additionalProperties": False}
        try:
            res = llm.complete(system, prompt, max_tokens=8000, effort="low", schema=schema)
        except llm.LLMError as e:
            self.log(f"AI unavailable for unknown fields ({e}); asking you instead.", "warn")
            return [], [(f, "unknown", False) for f in unknown if f.get("required")]
        by_key = {f["key"]: f for f in unknown}
        decided = set()
        for d in res.get("fields", []):
            f = by_key.get(d.get("key"))
            if not f:
                continue
            decided.add(f["key"])
            act = d.get("action")
            if d.get("sensitive") and act != "skip":
                ask.append((f, "sensitive", True))
            elif act == "fill" and d.get("value"):
                auto.append((f, d["value"], "AI from profile"))
            elif act == "write":
                try:
                    ans = documents.answer_question(f["label"], self.job)
                    auto.append((f, ans, "AI-written answer (review it)"))
                except llm.LLMError:
                    ask.append((f, "unknown", False))
            elif act == "ask_user" or (f.get("required") and act != "fill"):
                ask.append((f, "unknown", False))
        for f in unknown:
            if f["key"] not in decided and f.get("required"):
                ask.append((f, "unknown", False))
        return auto, ask

    def ask_user(self, asks: list) -> None:
        now = db.now_iso()
        for f, reason, sensitive in asks:
            db.execute(
                "INSERT INTO input_requests(run_id, field_key, label, field_type, options, reason, sensitive, created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (self.run_id, f["key"], f["label"][:400], f.get("tag") if f.get("tag") in ("select", "textarea") else f.get("kind"),
                 json.dumps([o["label"] for o in (f.get("options") or [])]), reason, int(sensitive), now))
        n_s = sum(1 for a in asks if a[2])
        if n_s or any(a[0].get("sensitive") for a in asks):
            self.no_shots = True  # from here on the answers may be on the page, typed by the agent or by you
        msg = f"Needs your input on {len(asks)} field(s)" + (f", {n_s} sensitive" if n_s else "") + "."
        self.wait("waiting_input", msg)
        for f, reason, sensitive in asks:
            val = self.ctrl.answers.pop(f["key"], None)
            if val is None:
                self.left_for_user.append(f["label"][:80])
                continue
            if self.fill_field(f, val):
                self.log(f"Filled “{f['label'][:60]}” with your answer" + (" (sensitive, not stored)" if sensitive else ""))
            self.done_labels.add(f"{f['label']}|{f.get('kind')}")
            val = None  # drop the reference

    # ------------------------------------------------------------------- run
    def _run(self) -> None:
        try:
            self.status("running", "Opening the posting")
            self.page = self.ctx.new_page()
            self.log(f"Opening {self.start_url}")
            self.page.goto(self.start_url, wait_until="domcontentloaded", timeout=60000)
            self.settle()
            submitted = False
            empty_pages = 0
            for step in range(25):
                self.check_cancel()
                info = self.page_info()
                if step > 0 and self.confirmed():
                    submitted = True
                    break
                captcha = bool(info.get("hasCaptcha"))
                flds = self.extract_fields()
                real = [f for f in flds if f.get("kind") not in ("checkbox",)]
                login_like = info.get("hasPassword") and len(real) <= 5 and LOGIN_RE.search(" ".join(info.get("buttons", [])) + info.get("title", ""))
                if login_like:
                    self.log("This site needs an account.", shot=True)
                    self.wait("waiting_user", "This site wants you to sign in or create an account. Do it in the agent's "
                              "browser window (the agent never types passwords), then press Continue.")
                    self.settle()
                    continue
                # One field can still be a form page, e.g. a step that only asks for your resume, inside a pop-up
                # or next to a Next / Submit button.
                one_step = len(real) == 1 and any(
                    (b.get("modal") or b.get("frame") is self.frame_of.get(real[0]["key"]))
                    and (NEXT_RE.match(b["text"]) or SUBMIT_RE.match(b["text"])) for b in self.buttons())
                if len(real) < 2 and not one_step:
                    if captcha and self.page_key() not in self.captcha_seen:
                        self.captcha_seen.add(self.page_key())
                        self.wait("waiting_user", "There is a CAPTCHA. Solve it in the agent's browser window, then press Continue.")
                        self.settle()
                        continue
                    btns = self.buttons()
                    # A review page at the end of a form you've been filling: nothing to fill, just Submit.
                    review_sub = [b for b in self.prefer(btns) if SUBMIT_RE.match(b["text"])
                                  and (b.get("modal") or not APPLY_RE.match(b["text"]))]
                    if self.done_labels and review_sub:
                        self.log("This is the review page.")
                        if self.submit_phase(review_sub[0]):
                            submitted = True
                            break
                        continue
                    apply = [b for b in self.prefer(btns) if APPLY_RE.match(b["text"]) and not APPLY_SKIP_RE.search(b["text"])
                             and self.clicked.get((self.page_key(), b["text"]), 0) < 2]
                    if apply:
                        self.clicked[(self.page_key(), apply[0]["text"])] = self.clicked.get((self.page_key(), apply[0]["text"]), 0) + 1
                        self.log(f"Clicking “{apply[0]['text']}”")
                        self.click_button(apply[0])
                        self.status("running", f"Following the application link ({self.page.url[:80]})")
                        continue
                    empty_pages += 1
                    self.log("Couldn't find an application form on this page.", "warn", shot=True)
                    self.wait("waiting_user", "I can't find the application form here. Open it in the agent's browser "
                              "window (click Apply, choose 'apply manually', etc.), then press Continue.")
                    self.settle()
                    if empty_pages > 4:
                        raise RuntimeError("Gave up: no application form found")
                    continue

                ats = _detect_ats(self.page.url)
                self.status("running", f"Filling the form on {ats or 'the company site'}")
                if ats:
                    _set(self.run_id, "running", f"Filling the form on {ats}", ats=ats, current_url=self.page.url)
                auto, ask, leave = self.plan(flds)
                filled = 0
                for f, value, why in auto:
                    self.check_cancel()
                    if self.fill_field(f, value):
                        filled += 1
                        shown = "file" if f.get("kind") == "file" else (str(value)[:40] + ("…" if len(str(value)) > 40 else ""))
                        self.log(f"Filled “{f['label'][:60]}” ← {shown} ({why})")
                    self.done_labels.add(f"{f['label']}|{f.get('kind')}")
                self.log(f"Filled {filled} field(s) on this page.", shot=True)
                if ask:
                    self.ask_user(ask)
                for f in leave:
                    lbl = f["label"][:80]
                    if lbl not in self.left_for_user:
                        self.left_for_user.append(lbl)
                    self.done_labels.add(f"{f['label']}|{f.get('kind')}")

                btns = self.buttons()
                if self.open_add_sections(btns):
                    continue  # read the page again: new fields appeared
                if captcha and "the CAPTCHA" not in self.left_for_user:
                    self.left_for_user.append("the CAPTCHA")
                btns = self.prefer(btns, self.form_frames())
                nxt = [b for b in btns if NEXT_RE.match(b["text"])]
                sub = [b for b in btns if SUBMIT_RE.match(b["text"])]
                # Required boxes that are yours to tick (consent, password) on a page you leave with Next:
                # ask once before pressing it, so the form doesn't just bounce back with an error.
                mine = [f["label"][:80] for f in leave if f.get("required") and not f.get("value")]
                if mine and nxt and not sub and f"{self.page_key()}|mine" not in self.captcha_seen:
                    self.captcha_seen.add(f"{self.page_key()}|mine")
                    self.wait("waiting_user", "On this page, please do these yourself in the agent's browser window: "
                              + "; ".join(mine[:5]) + ". Then press Continue.")
                    continue
                if captcha and nxt and not sub and self.page_key() not in self.captcha_seen:
                    self.captcha_seen.add(self.page_key())
                    self.wait("waiting_user", "There is a CAPTCHA. Solve it in the agent's browser window, then press Continue.")
                    continue
                if sub and not nxt:
                    submitted = self.submit_phase(sub[0])
                    if submitted:
                        break
                    continue
                if nxt:
                    self.log(f"Going to the next page (“{nxt[0]['text']}”)")
                    url_before = self.page.url
                    self.click_button(nxt[0])
                    if _has_errors(self.page):
                        self.log("The form reports errors on this page.", "warn", shot=True)
                        self.wait("waiting_user", "The form shows errors. Fix them in the agent's browser window, "
                                  "move to the next page if needed, then press Continue.")
                    continue
                self.wait("waiting_user", "I don't see a Next or Submit button. Check the agent's browser window, "
                          "move the form forward yourself, then press Continue.")
                self.settle()
            if submitted:
                self.log("Application submitted.", "success", shot=True)
                self.status("submitted", "Application submitted")
                self._mark_applied()
            else:
                self.status("failed", "Stopped after too many steps")
        except UserSubmitted:
            self.log("You submitted the application.", "success")
            self.status("submitted", "Application submitted by you")
            self._mark_applied()
        except Cancelled:
            self.log("Cancelled by you.", "warn")
            self.status("cancelled", "Cancelled")
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self.log(f"Error: {e}", "error", shot=True)
            self.status("failed", f"Error: {str(e)[:200]}")
        finally:
            self.ctrl.answers.clear()

    def _mark_applied(self) -> None:
        if self.job:
            applications.set_job_status(self.job["id"], "applied", "Submitted through an agent", via_agent=True)
        else:
            applications.create_from_url(self.start_url, "Submitted through an agent")

    def submit_phase(self, submit_btn: dict) -> bool:
        items = ""
        if self.left_for_user:
            items = " Still for you to do: " + "; ".join(self.left_for_user[:8]) + "."
        if self.settings.get("auto_submit") and not self.left_for_user:
            self.log("Auto-submit is on: submitting.", shot=True)
            cmd = "submit"
        else:
            self.log("Form filled. Waiting for your review before submitting.", shot=True)
            cmd = self.wait("ready_to_submit",
                            "Ready for your review. Check every answer in the agent's browser window." + items +
                            " Then press 'Submit for me', or submit it yourself and press 'I submitted it'.")
        if cmd != "submit":
            return False  # user navigated; re-scan the page
        btns = [b for b in self.prefer(self.buttons(), self.form_frames()) if SUBMIT_RE.match(b["text"])]
        if not btns:
            self.wait("waiting_user", "I can't find the Submit button any more. Submit in the browser, then press "
                      "'I submitted it' (or Continue to let me re-check the page).")
            return False
        self.click_button(btns[0])
        self.page.wait_for_timeout(3000)
        if self.confirmed():
            return True
        if _has_errors(self.page):
            self.log("Submitting showed errors.", "warn", shot=True)
            self.wait("waiting_user", "Submitting showed errors. Fix them in the browser and submit, then press "
                      "'I submitted it' (or Continue to let me re-check the page).")
            return False
        self.log("Clicked Submit. I couldn't see a confirmation message, so please check the browser.", "warn", shot=True)
        self.wait("waiting_user", "I clicked Submit but didn't see a confirmation. Check the browser, then press "
                  "'I submitted it' if it went through, or Continue to re-check.")
        return False


def _detect_ats(url: str) -> str | None:
    u = url.lower()
    for key, name in [("greenhouse", "Greenhouse"), ("lever.co", "Lever"), ("ashbyhq", "Ashby"),
                      ("myworkdayjobs", "Workday"), ("smartrecruiters", "SmartRecruiters"), ("workable", "Workable"),
                      ("icims", "iCIMS"), ("taleo", "Taleo"), ("successfactors", "SuccessFactors"),
                      ("oraclecloud", "Oracle"), ("mycareersfuture", "MyCareersFuture"), ("jobvite", "Jobvite"),
                      ("bamboohr", "BambooHR"), ("recruitee", "Recruitee"), ("teamtailor", "Teamtailor")]:
        if key in u:
            return name
    return None


def _has_errors(page) -> bool:
    try:
        return bool(page.evaluate(
            "() => !!document.querySelector('[aria-invalid=\"true\"], .error:not(:empty), .field-error:not(:empty), "
            "[class*=\"error-message\" i]:not(:empty), form :invalid')"))
    except Exception:  # noqa: BLE001
        return False
