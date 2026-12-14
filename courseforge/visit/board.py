"""Follow-ups and the course board: where each course stands, and what the
designer promised to come back to.

    /api/visit/{cid}/board   GET   status, notes, a suggested status
    /api/visit/{cid}/board   POST  {action: status|add|edit|done|reopen|delete, ...}
    /api/visit/board         GET   every course with something to show, for the home page

Per course, <course>/visit/board.json holds the status the designer chose and
the follow-up notes. Beside the course folders, visit-board-index.json keeps a
short copy of each board (status, open notes with dates), so the home page reads
one file instead of a folder per course and never creates a course folder just
by listing. Nothing here touches Canvas. The designer sets the status; a
suggestion is only ever offered, never applied.
"""
from __future__ import annotations

import re
import secrets
import threading
from datetime import date, timedelta
from pathlib import Path

from .. import folders
from ..routing import HTTPError, route
from . import core

STATUSES = ("Not started", "In progress", "Waiting on the instructor", "Done")
DEFAULT = STATUSES[0]
BOARD = "board.json"
INDEX = "visit-board-index.json"
MAX_TEXT = 500
SOON_DAYS = 7
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LOCK = threading.RLock()


# ------------------------------------------------------------------ helpers
def today() -> date:
    """The designer's own date: the server runs on their computer."""
    return date.today()


def _parse_due(value) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if not _DAY.match(text):
        raise ValueError("That date could not be read. Pick a day from the calendar, "
                         "or leave the date empty.")
    try:
        date.fromisoformat(text)
    except ValueError:
        raise ValueError("That date does not exist. Pick a day from the calendar, "
                         "or leave the date empty.") from None
    return text


def _clean_text(value) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        raise ValueError("Type what needs following up before saving it.")
    if len(text) > MAX_TEXT:
        raise ValueError(f"A follow-up can be at most {MAX_TEXT} characters. "
                         "Shorten it, or split it into two.")
    return text


def say_day(iso: str | None) -> str:
    """"2026-12-03" -> "December 3, 2026", the same on every computer."""
    if not iso:
        return ""
    try:
        d = date.fromisoformat(str(iso))
    except ValueError:
        return str(iso)
    return f"{MONTHS[d.month - 1]} {d.day}, {d.year}"


def _due_key(n: dict):
    return (n.get("due") is None, n.get("due") or "", n.get("written_at") or "")


def _root(app) -> Path | None:
    """The folder the course folders sit in, without creating any of them."""
    root = getattr(getattr(app, "store", None), "root", None)
    if root:
        return Path(root)
    data = getattr(getattr(app, "cfg", None), "data", None)
    return Path(data) if data else None


def _find_dir(app, cid) -> Path | None:
    """The course's folder if it already exists. Creates nothing."""
    store = getattr(app, "store", None)
    finder = getattr(store, "find_course_dir", None)
    if callable(finder):
        try:
            return finder(cid)
        except ValueError:
            return None
    root = _root(app)
    return folders.find(root, str(cid)) if root else None


# -------------------------------------------------------------- one course
def _load(app, cid) -> dict:
    raw = core._read(core.vdir(app, cid) / BOARD) or {}
    status = raw.get("status") if raw.get("status") in STATUSES else None
    notes = [n for n in raw.get("notes") or [] if isinstance(n, dict) and n.get("id")]
    return {"status": status, "status_at": raw.get("status_at"), "notes": notes}


def _save(app, cid, rec: dict) -> None:
    core._write(core.vdir(app, cid) / BOARD, rec)
    _index_put(app, cid, rec)


def suggest(app, cid, current: str) -> dict | None:
    """What is known about the course says this status; None if nothing does,
    or if the designer's status already says it."""
    sess = core.session(app, cid)
    pick = why = None
    if sess.get("started_at") and not sess.get("ended_at"):
        pick, why = "In progress", "a visit is in progress"
    elif sess.get("started_at") and sess.get("ended_at"):
        try:
            open_q = sum(1 for q in core.ask_items(app, cid) if q.get("open"))
        except Exception:  # noqa: BLE001 -- a suggestion is a nicety
            open_q = 0
        if open_q:
            pick = "Waiting on the instructor"
            why = ("the last visit ended with " + core._n(open_q, "question")
                   + " only the instructor can answer")
    if not pick or pick == current:
        return None
    return {"status": pick, "why": why}


def _note_view(n: dict, now: date) -> dict:
    due = n.get("due")
    overdue = bool(due and not n.get("done") and due < now.isoformat())
    soon = bool(due and not n.get("done") and not overdue
                and due <= (now + timedelta(days=SOON_DAYS)).isoformat())
    return {"id": n["id"], "text": n.get("text") or "", "due": due,
            "done": bool(n.get("done")), "done_at": n.get("done_at"),
            "written_at": n.get("written_at"), "edited_at": n.get("edited_at"),
            "overdue": overdue, "due_soon": soon}


def state(app, cid) -> dict:
    rec = _load(app, cid)
    now = today()
    notes = sorted((_note_view(n, now) for n in rec["notes"]),
                   key=lambda n: (n["done"],) + _due_key(n))
    current = rec["status"] or DEFAULT
    return {"course_id": str(cid), "course": core.course_name(app, cid),
            "status": current, "chosen": rec["status"] is not None,
            "status_at": rec["status_at"], "statuses": list(STATUSES),
            "notes": notes, "open": sum(1 for n in notes if not n["done"]),
            "overdue": sum(1 for n in notes if n["overdue"]),
            "today": now.isoformat(), "suggestion": suggest(app, cid, current)}


def change(app, cid, body: dict) -> dict:
    """One change the designer made. Raises ValueError with a sentence."""
    body = body or {}
    action = str(body.get("action") or "").strip()
    with _LOCK:
        rec = _load(app, cid)
        notes = rec["notes"]

        def find():
            nid = str(body.get("id") or "")
            hit = next((n for n in notes if n["id"] == nid), None)
            if hit is None:
                raise ValueError("That follow-up is no longer on the list. Reload the page.")
            return hit

        if action == "status":
            status = str(body.get("status") or "").strip()
            if status not in STATUSES:
                raise ValueError("Pick one of: " + ", ".join(STATUSES) + ".")
            rec["status"], rec["status_at"] = status, core.now_iso()
        elif action == "add":
            notes.append({"id": secrets.token_hex(5), "text": _clean_text(body.get("text")),
                          "due": _parse_due(body.get("due")), "done": False,
                          "written_at": core.now_iso()})
        elif action == "edit":
            n = find()
            text, due = _clean_text(body.get("text")), _parse_due(body.get("due"))
            n.update(text=text, due=due, edited_at=core.now_iso())
        elif action == "done":
            n = find()
            n.update(done=True, done_at=core.now_iso())
        elif action == "reopen":
            n = find()
            n.update(done=False, done_at=None)
        elif action == "delete":
            n = find()
            notes.remove(n)
        else:
            raise ValueError("That change is not one the board knows how to make.")
        _save(app, cid, rec)
    return state(app, cid)


# ------------------------------------------------------------- the index
def _index_path(app, cid=None) -> Path | None:
    if cid is not None:
        return core.history_path(app, cid).parent / INDEX
    root = _root(app)
    return root / INDEX if root else None


def _summary(app, cid, rec: dict) -> dict:
    open_notes = [n for n in rec.get("notes") or [] if not n.get("done")]
    return {"name": core.course_name(app, cid), "status": rec.get("status"),
            "open": len(open_notes),
            "dated": sorted(({"id": n["id"], "text": n.get("text") or "", "due": n["due"]}
                             for n in open_notes if n.get("due")),
                            key=lambda n: n["due"]),
            "at": core.now_iso()}


def _index_put(app, cid, rec: dict) -> None:
    path = _index_path(app, cid)
    with _LOCK:
        idx = core._read(path)
        if isinstance(idx, dict) and isinstance(idx.get("courses"), dict):
            courses = idx["courses"]
        else:                          # first board, or the index was lost
            courses = _rebuild_index(app, path.parent)
        row = _summary(app, cid, rec)
        if row["open"] or (row["status"] and row["status"] != DEFAULT) or rec.get("notes"):
            courses[str(cid)] = row
        else:
            courses.pop(str(cid), None)
        core._write(path, {"version": 1, "courses": courses})


def _rebuild_index(app, root: Path) -> dict:
    """The index went missing: read each board once and write it again."""
    courses = {}
    for d in folders.children(root):
        raw = core._read(d / "visit" / BOARD)
        if not raw:
            continue
        cid = folders.id_of(d)
        rec = {"status": raw.get("status") if raw.get("status") in STATUSES else None,
               "notes": [n for n in raw.get("notes") or [] if isinstance(n, dict) and n.get("id")]}
        row = _summary_without_store(cid, d, rec)
        if row["open"] or (row["status"] and row["status"] != DEFAULT) or rec["notes"]:
            courses[cid] = row
    if courses:                        # nothing to keep is not worth a file
        core._write(root / INDEX, {"version": 1, "courses": courses})
    return courses


def _summary_without_store(cid, folder: Path, rec: dict) -> dict:
    open_notes = [n for n in rec["notes"] if not n.get("done")]
    name = folder.name.split(folders.SEP, 1)[1] if folders.SEP in folder.name else ""
    return {"name": name, "status": rec["status"], "open": len(open_notes),
            "dated": sorted(({"id": n["id"], "text": n.get("text") or "", "due": n["due"]}
                             for n in open_notes if n.get("due")), key=lambda n: n["due"]),
            "at": core.now_iso()}


def _names(app, root: Path) -> dict:
    out = {}
    try:
        for c in (app.store.courses() or []):
            if isinstance(c, dict) and c.get("id") is not None:
                out[str(c["id"])] = c.get("title") or c.get("name") or c.get("course_code") or ""
    except Exception:  # noqa: BLE001
        pass
    for c in core._read(root / "found-courses.json") or []:
        if isinstance(c, dict) and c.get("id") is not None:
            out.setdefault(str(c["id"]), c.get("title") or c.get("name") or "")
    return out


def across(app) -> dict:
    """Every course with a status other than "Not started", a note, or a
    recorded visit. Reads the index and one small file per course folder that
    already has a visit; creates nothing."""
    now = today()
    root = _root(app)
    empty = {"courses": [], "soon": [], "counts": {s: 0 for s in STATUSES},
             "statuses": list(STATUSES), "today": now.isoformat()}
    if root is None or not root.is_dir():
        return empty
    with _LOCK:
        idx = core._read(root / INDEX)
        if isinstance(idx, dict) and isinstance(idx.get("courses"), dict):
            board = idx["courses"]
        else:
            board = _rebuild_index(app, root)

    visits: dict[str, Path] = {}
    for d in folders.children(root):
        if (d / "visit" / "session.json").is_file():
            visits[folders.id_of(d)] = d

    names = _names(app, root)
    soon_edge = (now + timedelta(days=SOON_DAYS)).isoformat()
    today_s = now.isoformat()
    rows, soon = [], []
    for cid in sorted(set(board) | set(visits)):
        b = board.get(cid) or {}
        folder = visits.get(cid) or _find_dir(app, cid)
        sess = core._read(folder / "visit" / "session.json") or {} if folder else {}
        prep = core._read(folder / "visit" / "prep.json") or {} if folder else {}
        name = names.get(cid) or b.get("name") or f"course {cid}"
        dated = [n for n in b.get("dated") or [] if n.get("due")]
        overdue = [n for n in dated if n["due"] < today_s]
        status = b.get("status") if b.get("status") in STATUSES else DEFAULT
        rows.append({"course_id": cid, "name": name, "status": status,
                     "chosen": bool(b.get("status")), "open": int(b.get("open") or 0),
                     "next_due": dated[0]["due"] if dated else None,
                     "overdue": bool(overdue), "overdue_count": len(overdue),
                     "prepared_at": prep.get("at"), "visited_at": sess.get("started_at"),
                     "visit_live": bool(sess.get("started_at") and not sess.get("ended_at")),
                     "href": f"#/c/{cid}/visit"})
        for n in dated:
            if n["due"] <= soon_edge:
                soon.append({"course_id": cid, "name": name, "id": n["id"], "text": n["text"],
                             "due": n["due"], "overdue": n["due"] < today_s})
    rows.sort(key=lambda r: (STATUSES.index(r["status"]), not r["overdue"],
                             r["next_due"] or "9999", r["name"].lower()))
    soon.sort(key=lambda n: (n["due"], n["name"].lower()))
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in STATUSES}
    return {**empty, "courses": rows, "soon": soon, "counts": counts}


# ------------------------------------------------------------------ hooks
def card_extra(app, cid) -> dict:
    """A "start here" line when a follow-up is overdue. Reads one small file;
    the page fetches the full board (with its suggestion) on its own."""
    now = today()
    over = sorted((n for n in (_note_view(x, now) for x in _load(app, cid)["notes"])
                   if n["overdue"]), key=_due_key)
    first = []
    if len(over) == 1:
        first.append({"text": f"A follow-up is overdue: {over[0]['text']} "
                              f"(was due {say_day(over[0]['due'])})",
                      "href": f"#/c/{cid}/visit"})
    elif over:
        first.append({"text": f"{len(over)} follow-ups are overdue, the oldest due "
                              f"{say_day(over[0]['due'])}",
                      "href": f"#/c/{cid}/visit"})
    return {"first": first, "board": {"overdue": len(over)}}


def summary_extra(app, cid, summary) -> dict | None:  # noqa: ARG001
    rec = _load(app, cid)
    open_notes = sorted((n for n in rec["notes"] if not n.get("done")), key=_due_key)
    if not open_notes:
        return None
    lines = [f"{n['text']} (by {say_day(n['due'])})" if n.get("due") else n["text"]
             for n in open_notes]
    return {"title": "Follow-ups", "lines": lines}


core.CARD_EXTRAS.append(card_extra)
core.SUMMARY_EXTRAS.append(summary_extra)


# ----------------------------------------------------------------- routes
@route("GET", "/api/visit/board", "visit")
def board_all(req):
    return across(req.app)


@route("GET", "/api/visit/{cid}/board", "visit")
def board_get(req):
    return state(req.app, req.params["cid"])


@route("POST", "/api/visit/{cid}/board", "visit")
def board_post(req):
    try:
        return change(req.app, req.params["cid"], req.body or {})
    except ValueError as exc:
        raise HTTPError(400, str(exc)) from None
