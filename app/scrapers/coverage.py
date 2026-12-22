"""Which company career sites were read, which failed and which are waiting (Settings -> Company coverage)."""
from __future__ import annotations

from .. import db
from .common import Batch, display_name


def _save(board: str, status: str, message: str = "", jobs: int | None = None, singapore: int | None = None,
          matched: int | None = None) -> None:
    now = db.now_iso()
    # A failure keeps the numbers and the date of the last time it worked.
    db.execute(
        """INSERT INTO board_status(board, status, message, jobs, singapore, matched, last_checked, last_ok)
           VALUES(?,?,?,?,?,?,?,?)
           ON CONFLICT(board) DO UPDATE SET status=excluded.status, message=excluded.message,
              jobs=COALESCE(excluded.jobs, jobs), singapore=COALESCE(excluded.singapore, singapore),
              matched=COALESCE(excluded.matched, matched), last_checked=excluded.last_checked,
              last_ok=COALESCE(excluded.last_ok, last_ok)""",
        (board, status, message[:300], jobs, singapore, matched, now, now if status == "ok" else None))


def _is_company(board: str | None) -> bool:
    from .companies import SEED_COMPANIES
    return bool(board) and (board.split(":")[0] in SEED_COMPANIES or board == "amazon:sg")


def read(batch: Batch, singapore: int, matched: int) -> None:
    if _is_company(batch.board):
        _save(batch.board, "ok", "", len(batch.postings), singapore, matched)


def failed(batch: Batch) -> None:
    if batch.waiting:
        for board in batch.waiting:
            _save(board, "waiting", f"{board.split(':')[0].title()} asked us to slow down. This company goes first next time.")
    elif _is_company(batch.board):
        _save(batch.board, "failed", batch.error or "")


def _name(ats: str, entry: str) -> str:
    return display_name(entry.split(".")[0] if ats == "workday" else entry)


def overview(companies: dict, sources: dict) -> list[dict]:
    """One row per company on your lists, problems first."""
    rows = {r["board"]: r for r in db.query("SELECT * FROM board_status")}
    out = []
    for ats, entries in [*companies.items(), ("amazon", ["sg"])]:
        for entry in entries:
            r = rows.get(f"{ats}:{entry.lower()}") or {}
            state = "off" if not sources.get(ats) else r.get("status") or "never"
            out.append({"ats": ats, "entry": entry, "name": "Amazon" if ats == "amazon" else _name(ats, entry), "status": state,
                        **{k: r.get(k) for k in ("message", "jobs", "singapore", "matched", "last_checked", "last_ok")}})
    order = {"failed": 0, "waiting": 1, "never": 2, "ok": 3, "off": 4}
    return sorted(out, key=lambda x: (order.get(x["status"], 9), -(x["matched"] or 0), x["name"].lower()))
