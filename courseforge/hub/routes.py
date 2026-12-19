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
    return search_courses(req.app, req.q("q") or "", term=req.q("term") or "current")


@route("GET", "/api/course-search/terms", area="hub")
def course_search_terms(req):  # noqa: ARG001
    """What the term box beside a course search offers. From the calendar; reads nothing."""
    return {"terms": term_choices(), "default": TERM_CURRENT}


@route("GET", "/api/courses/{cid}/access", area="hub")
def access(req):
    """Whether Canvas will take changes to this course from this account. One
    small read of the course itself; `?fresh=1` asks again."""
    return course_access(req.app, req.params["cid"], fresh=bool(req.q("fresh")))


@route("POST", "/api/courses/{cid}/files/list", area="hub")
def files_list_start(req):
    """Opening a course reads the names of its files, once, in the background,
    so the Word, PowerPoint and PDF tabs are not empty. Answers at once.
    Body: {"force": true} to read again though the lists are fresh."""
    from . import filelist
    body = req.body if isinstance(req.body, dict) else {}
    return filelist.start(req.app, req.params["cid"], force=bool(body.get("force")))


@route("GET", "/api/courses/{cid}/files/list", area="hub")
def files_list_status(req):
    from . import filelist
    return filelist.status(req.app, req.params["cid"])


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


TERM_CURRENT, TERM_ALL = "current", "all"


def term_choices() -> list[dict]:
    """What the term box offers, in the order a person reaches for them."""
    return ([{"value": TERM_CURRENT, "label": "Current and upcoming terms"}]
            + [{"value": t["code"], "label": t["label"]} for t in terms.recent()]
            + [{"value": TERM_ALL, "label": "All terms"}])


def search_courses(app, q: str, term: str = TERM_CURRENT) -> dict:
    """A course id, then the enrolled list, then each administered account's
    own search by course and by teacher. Every step reads only, through the
    content-scoped client, so a search can never return a roster.

    `term` keeps the answer to the terms a visit is about: "current" (the
    default) is this term and the ones coming, a code such as "202630" is that
    term alone, and "all" is everything. Without it an instructor's name
    brought back every section they had taught for years, and the handful that
    mattered were somewhere in the pile or cut off the end of it. A course id
    or a pasted link names one course outright and is never filtered."""
    q = (q or "").strip()
    typed = q
    term = (term or TERM_CURRENT).strip().lower()
    if term not in (TERM_CURRENT, TERM_ALL) and terms.parse_code(term) != term:
        term = TERM_CURRENT
    # "Brian Donegan Fall 2026": the term is read out of what was typed. Sent
    # to Canvas whole it matched nothing, because "Fall 2026" is in nobody's
    # name. A link or a bare course id is left exactly as typed.
    said_term = None
    if not q.isdigit() and not course_from_link(app, q):
        said_term, rest = terms.from_text(q)
        if said_term:
            if len(rest) < 2:
                raise HTTPError(400, "Type a course name, code or teacher's name as well as the term.")
            q, term = rest, said_term
    if len(q) < 2 and not q.isdigit():
        raise HTTPError(400, "Type at least two letters of a course name, code or teacher.")
    now = terms.current_code()
    # Asked of Canvas as well as checked here: the limit on how many courses
    # come back is spent on the ones that can match, not on 2019.
    ends_after = None if term == TERM_ALL else terms.first_day(now if term == TERM_CURRENT else term).isoformat()
    out: dict[str, dict] = {}
    notes: list[str] = []
    older: set = set()                 # ids left out by the term filter, each counted once

    def fits(row) -> bool:
        if term == TERM_ALL:
            return True
        code = row.get("term_code")
        if term == TERM_CURRENT:
            # No code at all is a sandbox or an undated shell: kept, there are few.
            return not code or int(code) >= int(now)
        return code == term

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

    def add(row, named=False):
        key = str(row.get("id"))
        if not key or key in out:
            return
        if not named and not fits(row):
            older.add(key)
            return
        if len(out) < SEARCH_LIMIT:
            out[key] = row

    if q.isdigit():
        try:
            add(_row(app.client.course(q), "id"), named=True)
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
    # A sub-account's courses are already in its parent's search: asking both
    # spends the calls twice. Twelve accounts is more than any designer holds.
    ids = {str(a.get("id")) for a in accounts}
    searched = [a for a in accounts if str(a.get("parent_account_id") or "") not in ids][:12]
    failed: set = set()

    def sweep(text, after, bys=("course", "teacher"), keep=None):
        for account in searched:
            for by in bys:
                try:
                    for c in app.client.account_courses(
                            account["id"], text, by=by, ends_after=after,
                            # More than will be shown when a term is being kept to: Canvas's
                            # own term dates are often a year off, so last year's sections
                            # come back too and must not use up the places.
                            limit=SEARCH_LIMIT if term == TERM_ALL else SEARCH_LIMIT * 4):
                        row = _row(c, f"account:{by}")
                        if keep is None or keep(row):
                            add(row)
                except Exception as exc:  # noqa: BLE001
                    line = f"{account.get('name') or account['id']}: {str(exc).splitlines()[0][:160]}"
                    if line not in failed:
                        failed.add(line)
                        notes.append(line)

    sweep(q, ends_after)
    if searched and not out and ends_after:
        # Canvas left out by date what the term code says belongs: its term
        # dates are not dependable (see terms.py). Asked again with no date;
        # the term is still kept to here, by each course's own code.
        sweep(q, None)
    words = [w for w in re.split(r"[\s,]+", q.lower()) if len(w) >= 2]
    if searched and not out and len(words) >= 2:
        # A full name Canvas holds differently ("Donegan, Brian", a middle
        # initial): look for the longest word as a teacher and keep the courses
        # whose teachers' names carry every word typed.
        def all_words(row):
            names = " ".join(row.get("teachers") or []).lower()
            return all(w in names for w in words)
        sweep(max(words, key=len), None, bys=("teacher",), keep=all_words)
    # Newest term first, then by name: the order a person scans for "this fall's".
    rows = sorted(out.values(), key=lambda r: (-(r.get("term_sort") if isinstance(r.get("term_sort"), int)
                                                 else terms.OTHER_SORT), str(r.get("title") or r.get("name") or "").lower()))
    where = ""
    if searched:
        names = [str(a.get("name") or a.get("id")) for a in searched]
        where = (" Looked in your own courses and in " + _and_words(names[:4])
                 + (f" and {len(names) - 4} more accounts" if len(names) > 4 else "")
                 + ", by course name and by teacher.")
    if said_term:
        notes.insert(0, f"Looking in {terms.label_for(term)} for \"{q}\": the term was read from what you typed.")
    if term != TERM_ALL and not rows:
        which = "the current or coming terms" if term == TERM_CURRENT else terms.label_for(term)
        notes.insert(0, f"Nothing in {which} matches \"{q}\"."
                     + (f" {len(older)} in other terms {'does' if len(older) == 1 else 'do'}: choose All terms "
                        "to see them." if older else " Choose All terms to look further back.") + where)
    elif not rows:
        notes.insert(0, f"Nothing matches \"{q}\"." + where)
    elif term != TERM_ALL and older:
        notes.append(f"{len(older)} from other terms {'is' if len(older) == 1 else 'are'} not shown. "
                     "Choose All terms to see them.")
    return {"q": q, "typed": typed, "courses": rows, "admin": bool(accounts), "notes": notes,
            "term": term, "terms": term_choices(), "older": len(older),
            "term_from_query": bool(said_term)}


# ----------------------------------------------------------------- access
# Whether Canvas will take changes to a course from this account, asked when
# the course is opened rather than found out at "Apply to Canvas" after an
# hour's work. A designer can often open a course on another campus and not
# change it. One read of the course itself; nobody in it is read.
ACCESS_TTL_S = 600
_ACCESS: dict = {}

# The rights this tool uses, asked of Canvas by name. A designer is usually an
# admin of a sub-account and not a teacher in the course, so the answer has to
# come from Canvas working out every role the account holds; the course's own
# `permissions` field only reports two discussion rights and read "view only"
# for exactly those designers. Each kind of work lists the newer name(s) and
# the older one; a Canvas that does not know a name answers no for it, so one
# yes in a group is a yes.
RIGHT_GROUPS = (
    ("pages", "pages", ("manage_wiki_update", "manage_wiki_create", "manage_wiki")),
    ("files", "files", ("manage_files_edit", "manage_files_add", "manage_files")),
    ("assignments", "assignments and quizzes",
     ("manage_assignments_edit", "manage_assignments_add", "manage_assignments")),
    ("content", "modules and other course content",
     ("manage_course_content_edit", "manage_course_content_add", "manage_content")),
)
RIGHT_NAMES = tuple(n for _g, _w, names in RIGHT_GROUPS for n in names)


def _yes(value) -> bool:
    return value is True or str(value).strip().lower() == "true"


def _and_words(words: list[str]) -> str:
    words = [w for w in words if w]
    if len(words) < 2:
        return "".join(words)
    return ", ".join(words[:-1]) + " and " + words[-1]


# Worded as what Canvas reported, not as a certainty. Nothing is blocked by it.
VIEW_ONLY = ("Canvas says your account can look at this course but has none of the rights to change "
             "its pages, files, assignments or modules, so Apply, Upload and Put it in Canvas will "
             "probably be refused here. This usually means the course belongs to another campus or "
             "sub-account. You can still check it and prepare fixes on this computer; to send them, "
             "ask that campus's designer, or have your account added. This is a warning only: nothing "
             "here is blocked.")
ENDED = ("This course has ended in Canvas and your account cannot change it now. You can still check it "
         "and prepare fixes on this computer, but nothing can be sent until the course is reopened.")
CLOSED = ("Your Canvas account cannot open this course. Check that it is the right course and that your "
          "account has been given it.")


def course_access(app, cid, fresh: bool = False) -> dict:
    """{can_edit: True | False | None, kind, sentence, detail}. None means it
    could not be found out (no network, or Canvas did not say): nothing is
    claimed then, and the page shows no warning."""
    import time
    key = (str(getattr(getattr(app, "cfg", None), "base_url", "") or ""), str(cid))
    hit = _ACCESS.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < ACCESS_TTL_S:
        return hit[1]
    out = {"course_id": str(cid), "can_edit": None, "kind": "unknown", "sentence": "", "detail": ""}
    try:
        c = app.client.course_access(cid)
    except Exception as exc:  # noqa: BLE001 -- a check must never break the page it sits on
        status = getattr(exc, "status", None)
        if status in (403, 404) and "Rate Limit" not in str(getattr(exc, "body", "") or ""):
            out.update(can_edit=False, kind="closed", sentence=CLOSED,
                       detail=f"Canvas answered HTTP {status} for course {cid}.")
        else:
            out["detail"] = str(exc).splitlines()[0][:200]
            return out                                  # not known: not remembered either
    else:
        # Asked by name first: the content rights of this account in this
        # course, whichever role they come from.
        rights = None
        try:
            got = app.client.course_rights(cid, RIGHT_NAMES)
            if isinstance(got, dict) and got:
                rights = {n: _yes(got.get(n)) for n in RIGHT_NAMES}
        except Exception as exc:  # noqa: BLE001 -- an older Canvas, or it did not answer
            out["detail"] = str(exc).splitlines()[0][:200]
        have = [g for g, _w, names in RIGHT_GROUPS if rights and any(rights[n] for n in names)]
        perms = c.get("permissions") if isinstance(c, dict) else None
        # The course's own two rights still count as a yes (a teacher has them),
        # never as a no: an admin role can lack both and edit everything.
        proxy = isinstance(perms, dict) and any(
            bool(perms.get(k)) for k in ("create_discussion_topic", "create_announcement"))
        ended = isinstance(c, dict) and (bool(c.get("concluded")) or c.get("workflow_state") == "completed")
        if rights is not None:
            out["rights"] = {g: (g in have) for g, _w, _n in RIGHT_GROUPS}
        if have or proxy:
            lacks = [w for g, w, _n in RIGHT_GROUPS if rights is not None and g not in have]
            out.update(can_edit=True, kind="ok", detail=(
                "Canvas did not report the right to change " + _and_words(lacks) + " for this account."
                if lacks and have else ""))
        elif rights is None:
            return out                                  # Canvas would not say: nothing is claimed
        elif ended:
            out.update(can_edit=False, kind="ended", sentence=ENDED,
                       detail="Canvas reports the course as concluded.")
        else:
            out.update(can_edit=False, kind="view_only", sentence=VIEW_ONLY,
                       detail="Canvas answered no for every content right asked about: "
                              + _and_words([w for _g, w, _n in RIGHT_GROUPS]) + ".")
    _ACCESS[key] = (time.monotonic(), out)
    return out


@route("POST", "/api/course-search/open", area="hub")
def course_search_open(req):
    """Keep a course found by search on the home list. Body: the search row."""
    body = req.body if isinstance(req.body, dict) else {}
    if not body.get("id"):
        raise HTTPError(400, "No course given.")
    remember_found(req.app, body)
    # Said now, when the course is added, not at Apply after the work is done.
    return {"ok": True, "access": course_access(req.app, body["id"])}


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
