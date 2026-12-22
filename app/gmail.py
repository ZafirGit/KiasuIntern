"""Gmail (read-only): watches for replies to your applications and reads job-alert emails.

Setup is a one-time Google sign-in on the Job Tracker page. GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET come
from .env, and the sign-in token is written back to .env (never to the database, never returned by the API).
The only permission requested is gmail.readonly, so this app cannot send, delete or change anything.

Only emails that mention a company you applied to, or that say "thank you for applying", are opened. Everything
is sorted by plain rules on this laptop: email text is never sent to the AI, and only the sender, subject and
Gmail's short preview are stored.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from urllib.parse import urlencode

import httpx

from . import applications, db, notify
from .config import ENV_FILE, PORT
from .scrapers.base import html_to_text
from .settings import get_settings

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN_KEY = "GMAIL_REFRESH_TOKEN"
LOOKBACK_DAYS = 30


class GmailError(RuntimeError):
    pass


_access: dict = {"token": None, "expires": 0.0}
_pending: dict[str, tuple[str, float]] = {}  # OAuth state -> (PKCE verifier, time)
_seen_ids: set[str] = set()                   # looked at since the app started and found irrelevant
_lock = threading.Lock()


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def configured() -> bool:
    return bool(_env("GOOGLE_CLIENT_ID") and _env("GOOGLE_CLIENT_SECRET"))


def connected() -> bool:
    return configured() and bool(_env(TOKEN_KEY))


def _state() -> dict:
    row = db.query_one("SELECT value FROM settings WHERE key='gmail_state'")
    return db.jloads(row["value"], {}) if row else {}


def _save_state(**changes) -> None:
    from .settings import _put
    _put("gmail_state", {**_state(), **changes})


def status() -> dict:
    s = _state() if connected() else {}
    return {"configured": configured(), "connected": connected(), "email": s.get("email"),
            "last_check": s.get("last_check"), "error": s.get("error"),
            "every_minutes": get_settings().get("gmail_check_minutes")}


# ------------------------------------------------------------------- sign-in
def _redirect_uri() -> str:
    return f"http://127.0.0.1:{PORT}/gmail/callback"


def auth_url() -> str:
    if not configured():
        raise GmailError("Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to the .env file first, then restart the app.")
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    for k in [k for k, (_, t) in _pending.items() if time.time() - t > 900]:
        _pending.pop(k, None)
    _pending[state] = (verifier, time.time())
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return AUTH_URL + "?" + urlencode({
        "client_id": _env("GOOGLE_CLIENT_ID"), "redirect_uri": _redirect_uri(), "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})


def finish_sign_in(code: str, state: str) -> None:
    verifier, started = _pending.pop(state, (None, 0.0))
    if not verifier or time.time() - started > 900:
        raise GmailError("This sign-in link has expired. Press Connect Gmail again.")
    d = _token_request({"code": code, "code_verifier": verifier, "grant_type": "authorization_code",
                        "redirect_uri": _redirect_uri()})
    if SCOPE not in (d.get("scope") or "").split():
        raise GmailError("Gmail access wasn't ticked on Google's page. Connect again and allow the app to read your email.")
    if not d.get("refresh_token"):
        raise GmailError("Google didn't return a long-term sign-in. Connect again.")
    _store_token(d["refresh_token"])
    _access.update(token=d["access_token"], expires=time.time() + int(d.get("expires_in", 3600)) - 60)
    _seen_ids.clear()
    _save_state(email=_get("/profile").get("emailAddress"), last_check=None, error=None, baseline=False)


def disconnect() -> None:
    tok = _env(TOKEN_KEY)
    if tok:
        try:
            httpx.post(REVOKE_URL, data={"token": tok}, timeout=15)
        except httpx.HTTPError:
            pass  # offline: the local copy is removed anyway
    _store_token("")
    _access.update(token=None, expires=0.0)
    _save_state(email=None, last_check=None, error=None, baseline=False)


def _store_token(value: str) -> None:
    from dotenv import set_key
    set_key(str(ENV_FILE), TOKEN_KEY, value, quote_mode="never", encoding="utf-8")
    os.environ[TOKEN_KEY] = value


def _token_request(data: dict) -> dict:
    try:
        r = httpx.post(TOKEN_URL, timeout=30, data={
            "client_id": _env("GOOGLE_CLIENT_ID"), "client_secret": _env("GOOGLE_CLIENT_SECRET"), **data})
    except httpx.HTTPError as e:
        raise GmailError("Could not reach Google. Check your internet connection.") from e
    if r.status_code == 200:
        return r.json()
    try:
        err = r.json().get("error", "")
    except ValueError:
        err = ""
    if err == "invalid_grant":
        raise GmailError("Your Gmail sign-in has expired. Press Connect Gmail to sign in again.")
    if err in ("invalid_client", "unauthorized_client"):
        raise GmailError("Google rejected GOOGLE_CLIENT_ID or GOOGLE_CLIENT_SECRET. Check them in the .env file.")
    raise GmailError(f"Google sign-in failed ({err or r.status_code}).")


def _get(path: str, params: dict | None = None) -> dict:
    if not _access["token"] or time.time() > _access["expires"]:
        d = _token_request({"refresh_token": _env(TOKEN_KEY), "grant_type": "refresh_token"})
        _access.update(token=d["access_token"], expires=time.time() + int(d.get("expires_in", 3600)) - 60)
    for attempt in range(3):
        try:
            r = httpx.get(API + path, params=params, timeout=30, headers={"Authorization": f"Bearer {_access['token']}"})
        except httpx.HTTPError as e:
            raise GmailError("Could not reach Gmail. Check your internet connection.") from e
        if r.status_code == 200:
            return r.json()
        if r.status_code in (429, 500, 502, 503) and attempt < 2:
            time.sleep(2 * (attempt + 1))
            continue
        break
    if r.status_code == 403 and "has not been used" in r.text:
        raise GmailError("The Gmail API is not turned on in your Google Cloud project. Enable it there, wait a minute and try again.")
    if r.status_code == 401:
        _access.update(token=None)
        raise GmailError("Gmail sign-in was rejected. Press Connect Gmail to sign in again.")
    raise GmailError(f"Gmail returned an error ({r.status_code}).")


# ------------------------------------------------------------------- reading
def search_ids(query: str, limit: int = 200) -> list[str]:
    ids, page = [], None
    while len(ids) < limit:
        d = _get("/messages", {"q": query, "maxResults": 100, **({"pageToken": page} if page else {})})
        ids += [m["id"] for m in d.get("messages", [])]
        page = d.get("nextPageToken")
        if not page:
            break
    return ids[:limit]


def read_message(mid: str) -> dict:
    return parse_message(_get(f"/messages/{mid}", {"format": "full"}))


def parse_message(m: dict) -> dict:
    """Gmail API message -> the fields this app uses. `html` and `text` are only held in memory."""
    import html as _html
    payload = m.get("payload") or {}
    head = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    parts: dict[str, str] = {"text/plain": "", "text/html": ""}

    def walk(p: dict) -> None:
        data = (p.get("body") or {}).get("data")
        if p.get("mimeType") in parts and data and not p.get("filename"):
            parts[p["mimeType"]] += base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
        for q in p.get("parts") or []:
            walk(q)

    walk(payload)
    name, addr = parseaddr(head.get("from", ""))
    ts = datetime.fromtimestamp(int(m.get("internalDate") or 0) / 1000, tz=timezone.utc).replace(microsecond=0)
    return {"id": m["id"], "thread_id": m.get("threadId"), "from_name": name, "from_email": addr.lower(),
            "subject": head.get("subject", ""), "snippet": _html.unescape(m.get("snippet") or ""),
            "received_at": ts.isoformat(), "html": parts["text/html"],
            "text": parts["text/plain"].strip() or html_to_text(parts["text/html"])}


# ------------------------------------------------------- which application is it?
_SUFFIX = re.compile(r"\b(pte|ltd|limited|inc|llc|llp|corp|corporation|co|plc|gmbh|private|singapore|sg|asia|apac|"
                     r"group|holdings|international|technologies|technology)\b\.?", re.I)
ATS_SENDERS = ("greenhouse", "lever.co", "ashbyhq", "myworkday", "workday", "smartrecruiters", "successfactors", "icims",
               "workable", "taleo", "oraclecloud", "jobvite", "teamtailor", "bamboohr", "recruitee", "avature", "eightfold",
               "hackerrank", "codility", "codesignal", "hirevue", "testgorilla", "careers.gov.sg", "hiredly", "mokahr")
JOB_BOARD_SENDERS = ("linkedin.com", "indeed.com", "jobstreet", "glints.com", "nodeflair.com", "glassdoor", "jobsdb",
                     "internsg.com", "mycareersfuture.gov.sg")
_STRONG = re.compile(r"\b(interview\w*|recruit\w*|candida\w+|internships?|interns?|talent acquisition|hiring|"
                     r"online assessment|coding (?:test|challenge)|job application)\b", re.I)
_WEAK = re.compile(r"\b(application|applying|applied|position|role|assessment|offer|shortlist\w*|resume|cv|career\w*)\b", re.I)


def company_core(name: str) -> str:
    """'Shopee Singapore Pte. Ltd.' -> 'shopee'. Falls back to the full name if nothing would be left."""
    low = re.sub(r"\(.*?\)", " ", (name or "").lower())
    core = re.sub(r"[^a-z0-9&+ ]+", " ", _SUFFIX.sub(" ", low))
    return re.sub(r"\s+", " ", core).strip() or re.sub(r"\s+", " ", low).strip()


def _mentions(text: str, core: str) -> bool:
    words = r"[\W_]+".join(re.escape(w) for w in core.split())
    return bool(words) and bool(re.search(rf"(?<![a-z0-9]){words}(?![a-z0-9])", text.lower()))


def looks_like_application_mail(subject: str, body: str) -> bool:
    """Grab receipts, DBS card offers and newsletters also come from companies you apply to: leave those out."""
    text = f"{subject}\n{body[:2500]}"
    return bool(_STRONG.search(text)) or len({w.lower() for w in _WEAK.findall(text)}) >= 2


def match_application(msg: dict, apps: list[dict]) -> dict | None:
    """The application this email is about, or None."""
    domain = msg["from_email"].rpartition("@")[2]
    if any(b in domain for b in JOB_BOARD_SENDERS) and "your application" not in msg["subject"].lower():
        return None  # adverts and alerts from job boards that happen to name the company
    if not looks_like_application_mail(msg["subject"], msg["text"] or msg["snippet"]):
        return None
    labels = re.split(r"[.-]", domain)
    from_system = any(a in domain for a in (*ATS_SENDERS, *JOB_BOARD_SENDERS))
    head = f"{msg['from_name']} {msg['subject']}"
    hits = []
    for a in apps:
        core = company_core(a["company"])
        joined = core.replace(" ", "")
        if (len(joined) >= 2 and joined in labels) or _mentions(head, core) or \
                (from_system and _mentions(f"{msg['snippet']} {msg['text'][:6000]}", core)):
            hits.append(a)
    if not hits:
        return None
    words = set(re.findall(r"[a-z]{3,}", f"{msg['subject']} {msg['text'][:4000]}".lower()))

    def score(a: dict) -> tuple:
        role = set(re.findall(r"[a-z]{3,}", (a.get("role") or "").lower())) - {"intern", "internship"}
        return (len(role & words) / (len(role) or 1), a.get("applied_at") or "", a["id"])

    return max(hits, key=score)


# --------------------------------------------------------------- what does it say?
_RULES = [
    ("rejected", r"(regret to inform|unfortunately|not (?:be )?(?:moving|proceeding|progressing|going) (?:forward|ahead|further)|"
                 r"(?:will not|won't|unable to|decided not to|not be able to) (?:be )?(?:proceed\w*|mov\w+ (?:forward|ahead)|progress\w*|offer\w*|"
                 r"tak\w+ your application)|other candidates|not (?:been )?(?:selected|shortlisted|successful)|unsuccessful|"
                 r"position has been filled)"),
    ("offer", r"(pleased to (?:offer|extend)|delighted to (?:offer|extend)|offer letter|letter of offer|offer of (?:internship|employment)|"
              r"(?:internship|job|employment) offer\b|we(?:'d| would) like to offer you)"),
    ("assessment", r"(online assessment|coding (?:test|challenge|assessment)|technical (?:test|assessment)|take[- ]home|"
                   r"complete (?:the|an|this|your) (?:\w+ ){0,3}(?:assessment|test|challenge)|hackerrank|codility|codesignal|testgorilla|"
                   r"assessment (?:link|invitation))"),
    ("interview", r"(invit\w+ (?:you )?(?:to|for) (?:[\w-]+ ){0,4}(?:interview|chat|call)|schedule (?:an?|your|the) (?:[\w-]+ ){0,3}(?:interview|call|chat)|"
                  r"interview (?:invitation|invite|schedule|confirmation|slot|details)|your (?:\w+ )?interview\b|"
                  r"(?:available|availability) for (?:an? )?(?:[\w-]+ ){0,3}(?:interview|call|chat)|book (?:a|your) (?:slot|time)|hirevue)"),
    ("received", r"(thank(?:s| you) for (?:applying|your application|your interest|submitting)|(?:have |'ve )?received your (?:job )?application|"
                 r"application (?:has been |was |is )?(?:received|submitted|sent)|application confirmation)"),
]
_RULES = [(k, re.compile(p, re.I)) for k, p in _RULES]
# "If you are shortlisted, we will invite you for an interview" is not an invitation.
_MAYBE = re.compile(r"\b(if|should|only|once|may|might)\b[^.!?\n]{0,160}", re.I)


def classify(subject: str, body: str) -> str:
    """received / assessment / interview / offer / rejected, or 'reply' when the rules can't tell."""
    text = f"{subject}.\n{body[:5000]}".replace("\u2019", "'")
    text = re.sub(r"[ \t\r\n]+", " ", text)
    firm = _MAYBE.sub(" ", text)
    for cat, pat in _RULES:
        if pat.search(text if cat in ("rejected", "received") else firm):
            return cat
    return "reply"


LABEL = {"received": "Application received", "assessment": "Assessment", "interview": "Interview",
         "offer": "Offer", "rejected": "Not selected", "reply": "New reply"}


# ------------------------------------------------------------------- checking
def check_mail(full: bool = False) -> dict:
    """Look for new replies. `full` re-reads the last 30 days (first run and the Check now button)."""
    if not connected():
        return {"new": 0}
    if not _lock.acquire(blocking=False):
        return {"new": 0, "busy": True}
    started = datetime.now(timezone.utc).replace(microsecond=0)
    if full:
        _seen_ids.clear()  # you may have added applications since these were skipped
    try:
        new = _check(full)
        _save_state(last_check=started.isoformat(), error=None, baseline=True)
        return {"new": new}
    except GmailError as e:
        was = _state().get("error")
        _save_state(error=str(e))
        if was != str(e) and "sign" in str(e):
            notify.toast("Gmail needs attention", str(e))
        return {"new": 0, "error": str(e)}
    finally:
        _lock.release()


def _check(full: bool) -> int:
    st = _state()
    since = datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    if st.get("last_check") and not full:
        since = max(since, datetime.fromisoformat(st["last_check"]) - timedelta(hours=6))  # overlap: mail can arrive late
    base = f"after:{int(since.timestamp())} -from:me -in:chats"
    apps = applications.all_applications()
    # A withdrawn or rejected application stays in the list: companies do come back.
    names = sorted({company_core(a["company"]).replace('"', "") for a in apps} - {""})
    queries = [base + " {" + " ".join(f'"{n}"' for n in names[i:i + 15]) + "}" for i in range(0, len(names), 15)]
    queries.append(base + ' {"thank you for applying" "thanks for applying" "received your application" "thank you for your application"}')
    ids: list[str] = []
    for q in queries:
        ids += [i for i in search_ids(q) if i not in ids]
    known = {r["gmail_id"] for r in db.query("SELECT gmail_id FROM mail_messages")}
    found = []
    for mid in ids:
        if mid in known or mid in _seen_ids:
            continue
        msg = read_message(mid)
        app = match_application(msg, apps)
        cat = classify(msg["subject"], msg["text"] or msg["snippet"])
        if not app and not (cat == "received" and looks_like_application_mail(msg["subject"], msg["text"])
                            and _STRONG.search(f"{msg['subject']} {msg['text'][:2500]}")):
            _seen_ids.add(mid)
            continue
        db.execute("INSERT OR IGNORE INTO mail_messages(gmail_id, thread_id, application_id, from_name, from_email, subject, snippet, "
                   "category, received_at, seen, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (msg["id"], msg["thread_id"], app["id"] if app else None, msg["from_name"], msg["from_email"],
                    msg["subject"][:300], msg["snippet"][:300], cat, msg["received_at"],
                    # an automatic "we received it" isn't news, unless the job is still marked "to apply"
                    int(cat == "received" and app is not None and app["status"] not in applications.TO_APPLY), db.now_iso()))
        found.append((msg, app, cat))
    if get_settings().get("notify_desktop", True):
        _announce([f for f in found if f[2] != "received"], first=not st.get("baseline"))
    return len(found)


def _announce(found: list[tuple], first: bool) -> None:
    if not found:
        return
    if first or len(found) > 3:
        notify.toast(f"{len(found)} replies to your applications", "Open Job Tracker to read them.")
        return
    for msg, app, cat in found:
        if app:
            notify.toast(f"{app['company']}: {LABEL[cat]}", msg["subject"], f"/tracker/{app['id']}")


def link_unmatched(app_id: int) -> None:
    """After you add an application: attach emails that were waiting for it."""
    a = applications.get(app_id)
    core = company_core(a["company"]) if a else ""
    for m in db.query("SELECT id, from_name, from_email, subject, snippet FROM mail_messages WHERE application_id IS NULL AND seen=0"):
        if core and (_mentions(f"{m['from_name']} {m['subject']} {m['snippet']}", core)
                     or core.replace(" ", "") in re.split(r"[.-]", m["from_email"].rpartition("@")[2])):
            db.execute("UPDATE mail_messages SET application_id=?, seen=1 WHERE id=?", (app_id, m["id"]))


def gmail_link(gmail_id: str) -> str:
    from urllib.parse import quote
    email = _state().get("email") or ""
    return f"https://mail.google.com/mail/?authuser={quote(email)}#all/{quote(gmail_id)}"
