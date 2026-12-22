"""Helpers shared by the source modules."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from .. import db
from ..matching import location_allowed, match_keywords
from .base import Posting
from .companies import DISPLAY_NAMES

SGT = timezone(timedelta(hours=8))
Log = Callable[[str], None]


@dataclass
class Batch:
    source: str
    board: str | None              # e.g. "greenhouse:stripe"; None for feeds where closures can't be detected
    postings: list[Posting] = field(default_factory=list)
    error: str | None = None
    complete: bool = True          # True if this batch is the full board (lets us detect closures)
    waiting: list[str] = field(default_factory=list)  # boards not reached this time (Workday's limit)


def real_time(ts: str | None) -> str | None:
    """Midnight in Singapore means the source only knows the day, so don't show it as an exact time."""
    if ts and "T" in ts:
        sg = datetime.fromisoformat(ts).astimezone(SGT)
        if (sg.hour, sg.minute, sg.second) == (0, 0, 0):
            return sg.date().isoformat()
    return ts


def display_name(slug: str) -> str:
    return DISPLAY_NAMES.get(slug.lower()) or slug.replace("-", " ").title()


def wanted(ctx: dict, p: Posting) -> bool:
    """Would this posting be kept? Used to fetch details only for postings that matter."""
    s = ctx["settings"]
    return location_allowed(p.location, s.get("locations") or []) and bool(
        match_keywords(p.title, s["keywords"], s["intern_terms"], s["exclude_keywords"], p.is_intern))


def stored(uid: str) -> dict | None:
    return db.query_one("SELECT title, company, location, posted_at, deadline, length(COALESCE(description, '')) AS n "
                        "FROM jobs WHERE uid=?", (uid,))


def singapore_only(ctx: dict) -> bool:
    return [x.strip().lower() for x in ctx["settings"].get("locations") or [] if x.strip()] == ["singapore"]
