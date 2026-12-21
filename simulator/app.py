"""KiasuIntern simulator: practice application sites for testing the agents.

A separate app (default http://127.0.0.1:8770) with made-up companies whose application forms are built like
Workday, Greenhouse, Lever, Ashby, SmartRecruiters, SuccessFactors and LinkedIn Easy Apply. Send an agent to one,
then open Admin to see exactly what the form received and how it compares with your KiasuIntern profile.

Sensitive answers (address, NRIC, date of birth, race, salary…) are kept in memory only while the form is open
and are never written to disk: the admin page shows only whether they were filled and how long they were.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile

from .flows import FLOWS, all_fields, blocks, page_fields, pages

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = Path(os.environ.get("SIM_DATA_DIR", HERE / "data"))
UPLOADS = DATA / "uploads"
HOST = os.environ.get("SIM_HOST", "127.0.0.1")
PORT = int(os.environ.get("SIM_PORT", "8770"))
KIASU = f"http://127.0.0.1:{os.environ.get('IHUB_PORT', '8765')}"
SGT = timezone(timedelta(hours=8))

app = FastAPI(title="KiasuIntern simulator")
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
app.mount("/kiasu-static", StaticFiles(directory=str(ROOT / "static")), name="kiasu-static")  # same look as the main app
templates = Jinja2Templates(directory=str(HERE / "templates"))
templates.env.globals["kiasu"] = KIASU

# Sensitive answers while a form is open: {attempt id: {field name: value}}. Memory only, dropped on submit.
_sensitive: dict[int, dict[str, str]] = {}


# ------------------------------------------------------------------- storage
def _db() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DATA / "sim.db")
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS attempts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, flow TEXT NOT NULL, options TEXT DEFAULT '{}',
        status TEXT DEFAULT 'opened', page INTEGER DEFAULT 0, signed_in INTEGER DEFAULT 0,
        answers TEXT DEFAULT '{}', files TEXT DEFAULT '{}', events TEXT DEFAULT '[]',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, submitted_at TEXT)""")
    return c


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_attempt(aid: int, slug: str | None = None) -> dict:
    with _db() as c:
        r = c.execute("SELECT * FROM attempts WHERE id=?", (aid,)).fetchone()
    if not r or (slug and r["flow"] != slug):
        raise HTTPException(404, "No such application")
    a = dict(r)
    for k in ("options", "answers", "files"):
        a[k] = json.loads(a[k] or "{}")
    a["events"] = json.loads(a["events"] or "[]")
    return a


def save_attempt(a: dict, event: str | None = None, **changes) -> None:
    a.update(changes)
    if event:
        a["events"].append({"ts": _now(), "text": event})
    with _db() as c:
        c.execute("UPDATE attempts SET status=?, page=?, signed_in=?, answers=?, files=?, events=?, updated_at=?, "
                  "submitted_at=? WHERE id=?",
                  (a["status"], a["page"], int(a["signed_in"]), json.dumps(a["answers"]), json.dumps(a["files"]),
                   json.dumps(a["events"]), _now(), a.get("submitted_at"), a["id"]))


def new_attempt(slug: str, options: dict) -> int:
    with _db() as c:
        cur = c.execute("INSERT INTO attempts(flow, options, events, created_at, updated_at) VALUES(?,?,?,?,?)",
                        (slug, json.dumps(options), json.dumps([{"ts": _now(), "text": "Opened the application"}]),
                         _now(), _now()))
        return cur.lastrowid


# -------------------------------------------------------------- form values
def _flow(slug: str) -> dict:
    fl = FLOWS.get(slug)
    if not fl:
        raise HTTPException(404, "No such flow")
    return fl


def _empty(v) -> bool:
    return v in (None, "", []) or (isinstance(v, dict) and "filled" in v and not v["filled"])


async def read_page(a: dict, fl: dict, n: int, form) -> tuple[dict, list[str]]:
    """Take one page's answers from a posted form. Returns (values to show again, names of changed files)."""
    shown: dict = {}
    files: list[str] = []
    mem = _sensitive.setdefault(a["id"], {})
    for x in page_fields(fl, n):
        name, t = x["name"], x["type"]
        if t == "file":
            up = form.get(name)
            if isinstance(up, UploadFile) and up.filename:
                data = await up.read()
                folder = UPLOADS / str(a["id"])
                folder.mkdir(parents=True, exist_ok=True)
                safe = re.sub(r"[^\w.\- ]", "_", Path(up.filename).name)[:120] or "file"
                path = folder / f"{name}__{uuid.uuid4().hex[:8]}__{safe}"
                path.write_bytes(data)
                old = a["files"].get(name)
                if old:
                    Path(old["path"]).unlink(missing_ok=True)
                a["files"][name] = {"filename": up.filename, "size": len(data), "path": str(path)}
                files.append(name)
            continue
        if t == "checkboxes":
            v = [str(o) for o in form.getlist(name)]
        elif t == "consent":
            v = "checked" if form.get(name) else ""
        elif t == "password":
            continue
        else:
            v = str(form.get(name) or "").strip()
        if x.get("sensitive"):
            if isinstance(v, list):
                v = ", ".join(v)
            if v:
                mem[name] = v
            else:
                mem.pop(name, None)
            shown[name] = v
            a["answers"][name] = {"filled": bool(v), "length": len(v)}
        else:
            shown[name] = v
            a["answers"][name] = v
    return shown, files


def check_page(a: dict, fl: dict, n: int, shown: dict) -> dict[str, str]:
    errors = {}
    for x in page_fields(fl, n):
        if x.get("hidden"):
            continue
        name = x["name"]
        v = a["files"].get(name) if x["type"] == "file" else shown.get(name)
        if x.get("required") and _empty(v):
            errors[name] = "This field is required."
        elif x.get("strict") and v and v not in x["options"]:
            errors[name] = "Select a valid option from the list."
    if fl["slug"] == "smartrecruiters" and n == 0 and shown.get("email2") and shown.get("email2") != shown.get("email"):
        errors["email2"] = "The email addresses don't match."
    if a["options"].get("captcha") and n == len(pages(fl)) - 1 and not shown.get("_captcha"):
        errors["_captcha"] = "Please confirm you are human."
    return errors


def values_for(a: dict, fl: dict) -> dict:
    """Values to put back into the form: stored answers plus sensitive ones still in memory."""
    vals = {k: v for k, v in a["answers"].items() if not isinstance(v, dict)}
    vals.update(_sensitive.get(a["id"], {}))
    return vals


# ------------------------------------------------------------------- pages
def _render(request: Request, name: str, **ctx) -> HTMLResponse:
    return templates.TemplateResponse(request, name, ctx)


def _base(fl: dict, a: dict) -> str:
    return f"/apply/{fl['slug']}/{a['id']}"


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    with _db() as c:
        last = {r["flow"]: dict(r) for r in c.execute(
            "SELECT flow, status, MAX(id) id FROM attempts WHERE status<>'opened' GROUP BY flow")}
    return _render(request, "index.html", flows=FLOWS, last=last, active="flows", kiasu=KIASU, port=PORT)


@app.get("/p/{slug}", response_class=HTMLResponse)
def posting(request: Request, slug: str, captcha: int = 0, nologin: int = 0):
    fl = _flow(slug)
    q = "&".join(x for x in ("captcha=1" if captcha else "", "nologin=1" if nologin else "") if x)
    ctx = {"fl": fl, "start": f"/apply/{slug}/start" + (f"?{q}" if q else "")}
    if fl["entry"] == "embed":  # the form lives in a frame on the careers page
        ctx["frame"] = f"/apply/{slug}/start?embed=1" + (f"&{q}" if q else "")
    return _render(request, "posting.html", **ctx)


@app.get("/apply/{slug}/start")
def start(slug: str, captcha: int = 0, embed: int = 0, nologin: int = 0):
    fl = _flow(slug)
    aid = new_attempt(slug, {"captcha": bool(captcha and fl.get("captcha_option")), "embed": bool(embed),
                             "skip_login": bool(nologin and fl["login"])})
    login_first = fl["login"] and not nologin
    return RedirectResponse(f"/apply/{slug}/{aid}/" + ("login" if login_first else "page/0"), status_code=303)


@app.get("/apply/{slug}/{aid}/login", response_class=HTMLResponse)
def login(request: Request, slug: str, aid: int, mode: str = "signin", error: str = ""):
    fl, a = _flow(slug), get_attempt(aid, slug)
    return _render(request, "login.html", fl=fl, a=a, base=_base(fl, a), mode=mode, error=error)


@app.post("/apply/{slug}/{aid}/login")
async def login_post(request: Request, slug: str, aid: int):
    fl, a = _flow(slug), get_attempt(aid, slug)
    form = await request.form()
    mode = form.get("mode") or "signin"
    # Nothing typed here is stored: an email, a password, any password works.
    if not form.get("email") or not form.get("password"):
        return RedirectResponse(f"{_base(fl, a)}/login?mode={mode}&error=Enter+an+email+and+a+password", status_code=303)
    if mode == "create" and form.get("password") != form.get("password2"):
        return RedirectResponse(f"{_base(fl, a)}/login?mode=create&error=The+passwords+don%27t+match", status_code=303)
    if mode == "create" and not form.get("terms"):
        return RedirectResponse(f"{_base(fl, a)}/login?mode=create&error=Accept+the+terms+to+create+an+account",
                                status_code=303)
    save_attempt(a, "Created an account" if mode == "create" else "Signed in", signed_in=1)
    return RedirectResponse(f"{_base(fl, a)}/page/0", status_code=303)


def _need_login(fl: dict, a: dict):
    if fl["login"] and not a["signed_in"] and not a["options"].get("skip_login"):
        return RedirectResponse(f"{_base(fl, a)}/login", status_code=303)
    if a["status"] == "submitted":
        return RedirectResponse(f"{_base(fl, a)}/done", status_code=303)
    return None


def _form_page(request: Request, fl: dict, a: dict, n: int, vals: dict, errors: dict | None = None):
    total = len(pages(fl))
    last = n == total - 1
    button = (fl.get("review_label") or fl.get("next_label")) if (last and fl["review"]) else \
        (fl["submit_label"] if last else fl.get("next_label", "Next"))
    filled = [k for k, v in vals.items() if not _empty(v)]
    return _render(request, "form.html", fl=fl, a=a, n=n, total=total, sections=pages(fl)[n], vals=vals,
                   errors=errors or {}, base=_base(fl, a), button=button, last=last, blocks=blocks, filled=filled,
                   pct=int(100 * n / (total + (1 if fl["review"] else 0))),
                   steps=[s["title"] for s in fl["steps"]] if not fl.get("one_page") else [],
                   captcha=a["options"].get("captcha") and last)


@app.get("/apply/{slug}/{aid}/page/{n}", response_class=HTMLResponse)
def page(request: Request, slug: str, aid: int, n: int):
    fl, a = _flow(slug), get_attempt(aid, slug)
    if r := _need_login(fl, a):
        return r
    if not 0 <= n < len(pages(fl)):
        raise HTTPException(404)
    return _form_page(request, fl, a, n, values_for(a, fl))


@app.post("/apply/{slug}/{aid}/page/{n}", response_class=HTMLResponse)
async def page_post(request: Request, slug: str, aid: int, n: int):
    fl, a = _flow(slug), get_attempt(aid, slug)
    if r := _need_login(fl, a):
        return r
    total = len(pages(fl))
    if not 0 <= n < total:
        raise HTTPException(404)
    form = await request.form()
    shown, _ = await read_page(a, fl, n, form)
    shown["_captcha"] = form.get("_captcha")
    errors = check_page(a, fl, n, shown)
    title = pages(fl)[n][0]["title"]
    if errors:
        save_attempt(a, f"“{title}”: {len(errors)} problem(s) – " + ", ".join(_label(fl, k) for k in errors),
                     status="in_progress", page=max(a["page"], n))
        return _form_page(request, fl, a, n, {**values_for(a, fl), **shown}, errors)
    if n + 1 < total:
        save_attempt(a, f"Saved “{title}”", status="in_progress", page=max(a["page"], n + 1))
        return RedirectResponse(f"{_base(fl, a)}/page/{n + 1}", status_code=303)
    if fl["review"]:
        save_attempt(a, f"Saved “{title}”, opened the review page", status="in_progress", page=total)
        return RedirectResponse(f"{_base(fl, a)}/review", status_code=303)
    return _submit(a)


def _label(fl: dict, name: str) -> str:
    if name == "_captcha":
        return "CAPTCHA"
    return next((x["label"] for x in all_fields(fl) if x["name"] == name), name)


def _submit(a: dict):
    fl = FLOWS[a["flow"]]
    missing = [x for i in range(len(pages(fl))) for x in page_fields(fl, i)
               if x.get("required") and not x.get("hidden")
               and _empty(a["files"].get(x["name"]) if x["type"] == "file" else a["answers"].get(x["name"]))]
    if missing:
        save_attempt(a, "Submit refused: still empty – " + ", ".join(x["label"] for x in missing))
        return RedirectResponse(f"{_base(fl, a)}/review?missing=1", status_code=303)
    _sensitive.pop(a["id"], None)
    save_attempt(a, "Submitted the application", status="submitted", submitted_at=_now())
    return RedirectResponse(f"{_base(fl, a)}/done", status_code=303)


@app.get("/apply/{slug}/{aid}/review", response_class=HTMLResponse)
def review(request: Request, slug: str, aid: int, missing: int = 0):
    fl, a = _flow(slug), get_attempt(aid, slug)
    if r := _need_login(fl, a):
        return r
    return _render(request, "review.html", fl=fl, a=a, base=_base(fl, a), missing=missing,
                   sensitive=_sensitive.get(a["id"], {}))


@app.post("/apply/{slug}/{aid}/submit")
def submit(slug: str, aid: int):
    fl, a = _flow(slug), get_attempt(aid, slug)
    if r := _need_login(fl, a):
        return r
    return _submit(a)


@app.get("/apply/{slug}/{aid}/done", response_class=HTMLResponse)
def done(request: Request, slug: str, aid: int):
    fl, a = _flow(slug), get_attempt(aid, slug)
    return _render(request, "done.html", fl=fl, a=a)


@app.post("/api/attempts/{aid}/draft/{n}")
async def draft(request: Request, aid: int, n: int):
    """Autosave while the form is being filled, so Admin shows answers even before Submit."""
    a = get_attempt(aid)
    fl = FLOWS[a["flow"]]
    if a["status"] == "submitted" or not 0 <= n < len(pages(fl)):
        return {"ok": False}
    form = await request.form()
    before = json.dumps(a["answers"], sort_keys=True)
    _, files = await read_page(a, fl, n, form)
    changed = files or json.dumps(a["answers"], sort_keys=True) != before
    if changed:
        save_attempt(a, ("Attached " + ", ".join(a["files"][f]["filename"] for f in files)) if files else None,
                     status="in_progress")
    return {"ok": True}


# ------------------------------------------------------------------- admin
def kiasu_profile() -> dict | None:
    try:
        r = httpx.get(f"{KIASU}/api/profile", timeout=2)
        r.raise_for_status()
        return r.json().get("profile") or {}
    except Exception:  # noqa: BLE001
        return None


def expected(key: str, p: dict) -> str:
    if key == "full_name":
        return f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()
    if key == "location":
        return ", ".join(x for x in (p.get("city"), p.get("country")) if x)
    return str(p.get(key) or "")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9@+]+", " ", (s or "").lower()).strip()


def compare(got, want: str, key: str) -> str:
    """ok / close / differs / empty / unknown"""
    if _empty(got):
        return "empty"
    if not want:
        return "unknown"
    g = ", ".join(got) if isinstance(got, list) else str(got)
    if key == "phone":
        gd, wd = re.sub(r"\D", "", g), re.sub(r"\D", "", want)
        return "ok" if gd and wd and (gd.endswith(wd[-8:]) or wd.endswith(gd[-8:])) else "differs"
    a, b = _norm(g), _norm(want)
    if a == b:
        return "ok"
    if a and b and (a in b or b in a):
        return "close"
    return "differs"


def summarise(a: dict, fl: dict, prof: dict | None) -> dict:
    rows, counts = [], {"ok": 0, "close": 0, "differs": 0, "empty": 0, "required_empty": 0, "sensitive_filled": 0,
                        "filled": 0}
    for i, s in enumerate(fl["steps"]):
        sec = {"title": s["title"], "fields": []}
        for x in s["fields"]:
            name = x["name"]
            if x["type"] == "file":
                got = a["files"].get(name)
            else:
                got = a["answers"].get(name)
            row = {"f": x, "got": got, "want": None, "check": None}
            if not _empty(got):
                counts["filled"] += 1
            if x.get("sensitive"):
                row["check"] = "sensitive"
                if not _empty(got):
                    counts["sensitive_filled"] += 1
            elif x["type"] == "consent" and x.get("required"):
                row["check"] = "consent"
            elif x.get("expect") and prof is not None:
                row["want"] = expected(x["expect"], prof)
                row["check"] = compare(got, row["want"], x["expect"])
                if row["check"] in counts:
                    counts[row["check"]] += 1
            if x.get("required") and not x.get("hidden") and _empty(got):
                counts["required_empty"] += 1
                row["required_empty"] = True
            sec["fields"].append(row)
        rows.append(sec)
    return {"sections": rows, "counts": counts, "total": len(all_fields(fl))}


def _sgt(ts: str | None) -> str:
    if not ts:
        return ""
    d = datetime.fromisoformat(ts).astimezone(SGT)
    return d.strftime("%d %b %Y, ").lstrip("0") + d.strftime("%I:%M %p").lstrip("0").lower() + " SGT"


templates.env.filters["sgt"] = _sgt


@app.get("/admin", response_class=HTMLResponse)
def admin(request: Request, all: int = 0):
    with _db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM attempts ORDER BY id DESC LIMIT 300")]
    items, hidden = [], 0
    for r in rows:
        fl = FLOWS.get(r["flow"])
        if not fl:
            continue
        answers, files = json.loads(r["answers"]), json.loads(r["files"])
        filled = sum(1 for v in answers.values() if not _empty(v)) + len(files)
        if r["status"] == "opened" and not filled and not all:
            hidden += 1
            continue
        items.append({**r, "fl": fl, "filled": filled, "total": len(all_fields(fl)), "pages": len(pages(fl))})
    return _render(request, "admin.html", items=items, hidden=hidden, show_all=all, active="admin")


@app.get("/admin/{aid}", response_class=HTMLResponse)
def admin_attempt(request: Request, aid: int):
    a = get_attempt(aid)
    fl = FLOWS[a["flow"]]
    prof = kiasu_profile()
    return _render(request, "attempt.html", a=a, fl=fl, s=summarise(a, fl, prof), prof=prof is not None,
                   pages=len(pages(fl)), active="admin", kiasu=KIASU)


@app.post("/admin/{aid}/delete")
def admin_delete(aid: int):
    a = get_attempt(aid)
    for f in a["files"].values():
        Path(f["path"]).unlink(missing_ok=True)
    _sensitive.pop(aid, None)
    with _db() as c:
        c.execute("DELETE FROM attempts WHERE id=?", (aid,))
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/clear")
def admin_clear():
    with _db() as c:
        c.execute("DELETE FROM attempts")
    _sensitive.clear()
    for p in UPLOADS.glob("*/*"):
        p.unlink(missing_ok=True)
    return RedirectResponse("/admin", status_code=303)


@app.get("/files/{aid}/{name}")
def file_download(aid: int, name: str):
    a = get_attempt(aid)
    f = a["files"].get(name)
    if not f or not Path(f["path"]).exists():
        raise HTTPException(404)
    return FileResponse(f["path"], filename=f["filename"])


# ----------------------------------------------------------- KiasuIntern link
@app.get("/api/kiasu")
def kiasu_status():
    try:
        r = httpx.get(f"{KIASU}/api/status", timeout=2)
        return {"running": r.status_code == 200, "url": KIASU}
    except Exception:  # noqa: BLE001
        return {"running": False, "url": KIASU}


@app.post("/api/send-agent/{slug}")
async def send_agent(request: Request, slug: str):
    """Ask KiasuIntern (running on this laptop) to send an agent to this flow's posting."""
    _flow(slug)
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    q = "&".join(x for x in ("captcha=1" if body.get("captcha") else "", "nologin=1" if body.get("nologin") else "") if x)
    url = f"http://127.0.0.1:{PORT}/p/{slug}" + (f"?{q}" if q else "")
    try:
        r = httpx.post(f"{KIASU}/api/apply_url", json={"url": url}, timeout=10)
    except Exception:  # noqa: BLE001
        return JSONResponse({"error": "KiasuIntern isn't running. Start it with start_windows.bat, then try again."},
                            status_code=400)
    if r.status_code != 200:
        return JSONResponse({"error": r.json().get("detail") or r.text[:200]}, status_code=400)
    return {"run_id": r.json()["run_id"], "agents_url": f"{KIASU}/agents"}
