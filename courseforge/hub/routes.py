"""The course hub, the course list, and finding a course to work on.

The hub payload is assembled from what is already on disk (each area's own
manifests through its `hub_status`, the ledger), so it paints in tens of
milliseconds and never calls Canvas.

The course list is the courses the designer is enrolled in (Designer, Teacher
or TA). Most of the courses a designer works on are someone else's, so the
search reaches further: a course id, the enrolled list, and, when the token
administers an account, Canvas's own course search by name, code or teacher.
"""
from __future__ import annotations

import importlib
import re
from datetime import datetime, timezone
from pathlib import Path

from .. import coursenames, folders, ledger, terms
from ..areas import AREAS
from ..routing import HTTPError, route

# Which hub card each area package reports into. Accessibility is three
# packages (HTML restyling, Office documents, PDFs) and one card.
CARD_OF = {
    "a11y": "a11y", "docs": "a11y", "pdf": "a11y",
    "content": "build", "courseops": "tools", "assistant": "assistant",
}
CARDS = ("a11y", "build", "tools", "assistant")
# The most courses one search returns, all sources together.
SEARCH_LIMIT = 25


def install(app) -> None:  # noqa: ARG001  (the routes register on import)
    return None


# --------------------------------------------------------------------- routes
@route("GET", "/api/picker", area="hub")
def picker(req):
    """The course list, from disk unless `?refresh=1`."""
    return picker_payload(req.app, req.flag("refresh"))


@route("POST", "/api/picker/refresh", area="hub")
def picker_refresh(req):
    """Re-read the course list from Canvas. Reads only."""
    app = req.app

    def job(log):
        log("Reading your courses from Canvas (reads only)", 0, 1)
        out = picker_payload(app, True)
        log(f"{len(out['courses'])} courses", 1, 1)
        return out

    return req.job("picker.refresh", job)


@route("GET", "/api/course-search", area="hub")
def course_search(req):
    """Find a course to work on: `?q=` a name, a course code, a teacher's
    name, or a Canvas course id. Reads only."""
    return search_courses(req.app, req.q("q") or "")


@route("GET", "/api/courses/{cid}/hub", area="hub")
def hub(req):
    return build_hub(req.app, req.params["cid"])


@route("GET", "/api/courses/{cid}/ledger", area="hub")
def ledger_rows(req):
    cid = req.params["cid"]
    try:
        limit = max(1, min(int(req.q("limit", "50")), 500))
    except ValueError:
        limit = 50
    rows = ledger.read(req.app.course_dir(cid), limit=limit, area=req.q("area") or None)
    return {"course_id": cid, "rows": rows}


# Which install_plan row gets a tool that an "Install X to enable" card names.
# The Python libraries all arrive in one pip call, so several card names lead
# to the same row.
INSTALL_ROW = {
    "tesseract": "tesseract", "java": "java", "verapdf": "verapdf",
    "pymupdf": "python", "pikepdf": "python", "fonttools": "python",
    "pypdf": "python", "python_pptx": "python", "python_docx": "python",
    "pillow": "python", "pdf_engine": "python",
}


@route("POST", "/api/tools/install", area="hub")
def tools_install(req):
    """Install the optional tools named in `{"tools": [...]}`, or all missing.

    A job rather than a plain request, because winget can sit for a minute and
    veraPDF is a 33 MB download. Nothing here touches Canvas, so there is no
    confirm token -- but it does install software on the machine, so the button
    that calls it asks first.
    """
    from .. import tools as _tools
    body = req.body if isinstance(req.body, dict) else {}
    asked = [str(t) for t in (body.get("tools") or []) if str(t)]
    unknown = [t for t in asked if t not in INSTALL_ROW]
    if unknown:
        raise HTTPError(400, "CourseForge does not install " + ", ".join(unknown) + ".")
    only = sorted({INSTALL_ROW[t] for t in asked}) or None

    def job(log):
        step = [0]

        def say(line):
            step[0] += 1
            log(line, step[0], step[0] + 1)

        out = _tools.install_stream(req.app.cfg, on_line=say, only=only)
        _tools.wire_env(req.app.cfg)
        found = _tools.detect(req.app.cfg)
        out["tools"] = found
        names = [found.get(t, {}).get("label", t) for t in out["installed"]]
        out["sentence_done"] = ("Installed " + ", ".join(names) + "."
                                if names else "Nothing new was installed.")
        return out

    return req.job("tools.install", job)


@route("POST", "/api/courses/{cid}/hub/refresh", area="hub")
def refresh(req):
    """Rebuild the hub. Nothing here reads Canvas; each area refreshes its own."""
    return req.job("hub.refresh", lambda log: build_hub(req.app, req.params["cid"]))


# ------------------------------------------------------------ the course list
def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _iso(stamp: float) -> str | None:
    if not stamp:
        return None
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="seconds")


def local_state(app, course_id) -> dict:
    """What this machine already knows about one course. No Canvas, no model.

    A course never opened here is left alone: reading it would create the
    folder.
    """
    cdir = folders.under(Path(app.store.root), course_id)
    if not cdir.is_dir():
        return {"known": False, "writes_today": 0, "worked_at": None}
    # Every Canvas write an area makes goes through ledger.record, which also
    # copies it into the audit chain. Count the ledger only, or each write
    # would be counted twice.
    writes = 0
    if (cdir / ledger.FILE).is_file():
        writes = ledger.today_counts(cdir).get("writes", 0)
    newest = _mtime(cdir / ledger.FILE)
    try:
        for child in cdir.iterdir():
            newest = max(newest, _mtime(child))
    except OSError:
        pass
    return {"known": True, "writes_today": writes, "worked_at": _iso(newest)}


def picker_payload(app, refresh_courses: bool = False) -> dict:
    """The home page, from disk. `refresh_courses` re-reads the course list."""
    courses = [dict(c) for c in app.courses(refresh_courses)]
    for course in courses:
        course.update(local_state(app, course.get("id")))
    for c in _found(app):
        if not any(str(c["id"]) == str(x.get("id")) for x in courses):
            courses.append({**c, **local_state(app, c["id"]), "found": True})
    return {
        "courses": courses,
        "terms": app.term_summary(False),
        "resume": _resume(courses),
    }


def _resume(courses: list[dict]) -> dict | None:
    """The course worked on most recently on this machine, or None."""
    done = [c for c in courses if c.get("worked_at") and not c.get("excluded")]
    if not done:
        return None
    best = max(done, key=lambda c: c["worked_at"])
    return {
        "course_id": best.get("id"),
        "title": best.get("title") or best.get("name", ""),
        "code": best.get("code", ""),
        "term_label": best.get("term_label", ""),
        "worked_at": best.get("worked_at"),
        "ago": _ago(best.get("worked_at")),
    }


# ----------------------------------------------------------------- search
FOUND_FILE = "found-courses.json"


def _row(c: dict, how: str) -> dict:
    # `c` is either a course as Canvas sends it or a row this app saved from
    # one. A saved row already has its term worked out and its teachers as
    # plain names; both are kept rather than worked out again from less.
    term = terms.term_of(c)
    if c.get("term_label") and not term.get("code"):
        term = {"code": c.get("term_code"), "label": c["term_label"],
                "sort": c.get("term_sort", term["sort"])}
    teachers = [(t.get("display_name") or t.get("name") or "") if isinstance(t, dict) else str(t or "")
                for t in (c.get("teachers") or [])]
    return {
        "id": c.get("id"), "name": c.get("name", ""), "code": c.get("course_code", "")
        or c.get("code", ""),
        "title": c.get("title") or coursenames.course_title(c),
        "term": (c.get("term") or {}).get("name", "") if isinstance(c.get("term"), dict)
        else c.get("term", ""),
        "term_code": term["code"], "term_label": term["label"], "term_sort": term["sort"],
        "teachers": [t for t in teachers if t],
        "how": how,
    }


def _found(app) -> list[dict]:
    """Courses opened from a search before, so they stay on the list."""
    rows = app.store.read(Path(app.store.root) / FOUND_FILE, []) or []
    return [r for r in rows if isinstance(r, dict) and r.get("id")]


def remember_found(app, row: dict) -> None:
    rows = [r for r in _found(app) if str(r.get("id")) != str(row.get("id"))]
    rows.insert(0, {k: row.get(k) for k in ("id", "name", "code", "title", "term",
                                             "term_code", "term_label", "term_sort",
                                             "teachers")})
    app.store.write(Path(app.store.root) / FOUND_FILE, rows[:50])


LINK = re.compile(r"^(?:https?://)?([\w.-]+\.[a-z]{2,})(?::\d+)?/courses/(\d+)(?:[/?#].*)?$", re.I)


def course_from_link(app, q: str) -> dict | None:
    """{"id"} when `q` is a Canvas course link on the Canvas this app is
    connected to, {"error"} when it is a course link somewhere else, and None
    when it is not a link at all."""
    m = LINK.match((q or "").strip())
    if not m:
        return None
    host, cid = m.group(1).lower(), m.group(2)
    ours = ""
    try:
        from urllib.parse import urlparse
        ours = (urlparse(str(getattr(app.cfg, "base_url", "") or "")).hostname or "").lower()
    except ValueError:
        ours = ""
    if ours and host != ours:
        return {"error": f"That link is on {host}, but this app is connected to {ours}. "
                         "Open the course there and copy its link, or search by name."}
    return {"id": cid}


def search_courses(app, q: str) -> dict:
    """A course id, then the enrolled list, then each administered account's
    own search by course and by teacher. Every step reads only, through the
    content-scoped client, so a search can never return a roster."""
    q = (q or "").strip()
    if len(q) < 2 and not q.isdigit():
        raise HTTPError(400, "Type at least two letters of a course name, code or teacher.")
    out: dict[str, dict] = {}
    notes: list[str] = []

    # A link copied from the browser's address bar while the course is open
    # in Canvas: the instructor's surest way of saying which shell they mean.
    link = course_from_link(app, q)
    if link:
        if link.get("error"):
            return {"q": q, "courses": [], "admin": False, "notes": [link["error"]], "link": True}
        try:
            row = _row(app.client.course(link["id"]), "id")
        except Exception:  # noqa: BLE001
            return {"q": q, "courses": [], "admin": False, "link": True,
                    "notes": [f"That link is to course {link['id']}, which your account cannot open."]}
        return {"q": q, "courses": [row], "admin": False, "notes": [], "link": True,
                "direct": row.get("id")}

    def add(row):
        key = str(row.get("id"))
        if key and key not in out and len(out) < SEARCH_LIMIT:
            out[key] = row

    if q.isdigit():
        try:
            add(_row(app.client.course(q), "id"))
        except Exception:  # noqa: BLE001
            notes.append(f"No course {q} that your account can open.")

    low = q.lower()
    for c in app.courses(False):
        hay = " ".join(str(c.get(k) or "") for k in ("name", "code", "title", "id")).lower()
        if low in hay:
            add({**_row(c, "enrolled"), "title": c.get("title") or c.get("name", "")})

    accounts: list[dict] = []
    try:
        accounts = app.client.admin_accounts()
    except Exception:  # noqa: BLE001
        accounts = []
    if not accounts:
        notes.append("Searching the courses you are enrolled in. Your account does "
                     "not administer a sub-account, so Canvas's own course search "
                     "is not available to it; open someone else's course by its "
                     "Canvas course id.")
    for account in accounts[:5]:
        for by in ("course", "teacher"):
            try:
                for c in app.client.account_courses(account["id"], q, by=by,
                                                    limit=SEARCH_LIMIT):
                    add(_row(c, f"account:{by}"))
            except Exception as exc:  # noqa: BLE001
                notes.append(f"{account.get('name') or account['id']}: {str(exc).splitlines()[0][:160]}")
    return {"q": q, "courses": list(out.values()), "admin": bool(accounts), "notes": notes}


@route("POST", "/api/course-search/open", area="hub")
def course_search_open(req):
    """Keep a course found by search on the home list. Body: the search row."""
    body = req.body if isinstance(req.body, dict) else {}
    if not body.get("id"):
        raise HTTPError(400, "No course given.")
    remember_found(req.app, body)
    return {"ok": True}


# ------------------------------------------------------------------ the hub
def build_hub(app, cid) -> dict:
    cdir = Path(app.course_dir(cid))
    course = _course(app, cid)

    modules = {name: _module_status(app, name, cid) for name in AREAS}
    areas: dict[str, dict] = {}
    for card in CARDS:
        parts = [(name, modules[name]) for name in AREAS if CARD_OF.get(name) == card]
        areas[card] = _merge(card, parts, cid)
    # The raw per-package statuses too, so a sub-area's badge can be read by
    # its own name (the PDF tab asks for hub.pdf.badge).
    for name, status in modules.items():
        areas.setdefault(name, status)

    # The record is not an area -- it has no verbs of its own -- but it gets a
    # card, because a paper trail nobody can find is not a paper trail.
    try:
        from ..record.routes import hub_status as record_status
        areas["record"] = _normalise(record_status(app, cid))
    except Exception as exc:  # noqa: BLE001
        areas["record"] = _not_installed(f"{type(exc).__name__}: {exc}")

    # The visit leads the hub: where it stands and the one thing to do next.
    try:
        from ..visit.routes import hub_status as visit_status
        areas["visit"] = _normalise(visit_status(app, cid))
    except Exception as exc:  # noqa: BLE001
        areas["visit"] = _not_installed(f"{type(exc).__name__}: {exc}")

    rows = ledger.read(cdir, limit=8)
    needs = sorted({n for a in areas.values() for n in (a.get("needs") or []) if n})
    state = local_state(app, cid)
    stats = [
        {"label": "Canvas writes today", "value": state.get("writes_today", 0)},
        {"label": "Changes recorded", "value": len(ledger.read(cdir, limit=500))},
    ]
    return {
        "course": course,
        "stats": stats,
        "areas": areas,
        "needs": needs,
        "ledger": rows,
        "stale": False,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _course(app, cid) -> dict:
    for c in list(app.store.courses() or []) + _found(app):
        if str(c.get("id")) == str(cid):
            return {
                "id": c.get("id"), "name": c.get("name") or f"Course {cid}",
                "code": c.get("code"), "term_label": c.get("term_label") or c.get("term"),
                "teachers": c.get("teachers") or [],
            }
    return {"id": cid, "name": f"Course {cid}"}


# ------------------------------------------------------------------- areas
def _not_installed(detail: str = "") -> dict:
    return {"installed": False, "lines": ["Not installed"], "badge": None, "needs": [],
            "actions": [], **({"detail": detail} if detail else {})}


def _module_status(app, name: str, cid) -> dict:
    status = (getattr(app, "area_status", None) or {}).get(name) or {}
    if not status.get("ok"):
        return _not_installed(status.get("error", ""))
    try:
        module = importlib.import_module(f"courseforge.{name}.routes")
    except Exception as exc:  # noqa: BLE001
        return _not_installed(f"{type(exc).__name__}: {exc}")
    fn = getattr(module, "hub_status", None)
    if fn is None:
        return {"installed": True, "lines": [], "badge": None, "needs": [], "actions": []}
    try:
        raw = fn(app, cid) or {}
    except Exception as exc:  # noqa: BLE001
        return {"installed": True, "lines": [], "badge": None, "needs": [], "actions": [],
                "error": f"Status unavailable: {type(exc).__name__}: {exc}"}
    return _normalise(raw)


def _normalise(raw: dict) -> dict:
    lines = raw.get("lines") or []
    if isinstance(lines, str):
        lines = [lines]
    badge = raw.get("badge")
    if badge in ("", 0, "0"):
        badge = None
    out = {
        "installed": True,
        "lines": [str(x) for x in lines if x],
        "badge": badge,
        "needs": [str(x) for x in (raw.get("needs") or []) if x],
        "actions": [a for a in (raw.get("actions") or []) if isinstance(a, dict) and a.get("label")],
    }
    for key in ("badge_title", "error", "summary"):
        if raw.get(key):
            out[key] = raw[key]
    # Anything else the area reported rides along for its own tab to read.
    for key, value in raw.items():
        if key not in out and key not in ("lines", "badge", "needs", "actions"):
            out[key] = value
    return out


def _merge(card: str, parts: list[tuple[str, dict]], cid) -> dict:
    installed = [(n, p) for n, p in parts if p.get("installed")]
    if not installed:
        return _not_installed()
    lines: list[str] = []
    needs: list[str] = []
    actions: list[dict] = []
    badge_total = 0
    badge_seen = False
    error = None
    for _name, p in installed:
        lines.extend(p.get("lines") or [])
        for n in p.get("needs") or []:
            if n not in needs:
                needs.append(n)
        actions.extend(p.get("actions") or [])
        b = p.get("badge")
        if isinstance(b, (int, float)) and b:
            badge_total += int(b)
            badge_seen = True
        elif b not in (None, "", 0):
            badge_seen = True
            badge_total += 1
        error = error or p.get("error")
    out = {
        "installed": True,
        "lines": lines,
        "badge": badge_total if badge_seen else None,
        "needs": needs,
        "actions": actions or [{"label": f"Open {card.capitalize() if card != 'a11y' else 'Accessibility'}",
                                "href": f"#/c/{cid}/{card}"}],
        "modules": {n: p for n, p in parts},
    }
    if error:
        out["error"] = error
    return out


# ------------------------------------------------------------------ helpers
def _ago(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        when = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return str(iso)
    if when.tzinfo is None:
        when = when.astimezone()
    seconds = (datetime.now(timezone.utc) - when.astimezone(timezone.utc)).total_seconds()
    if seconds < 90:
        return "just now"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min ago"
    hours = round(minutes / 60)
    if hours < 36:
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    days = round(hours / 24)
    return f"{days} day{'s' if days != 1 else ''} ago"
