"""Sign-off and undo: the instructor approves the changes by name, and
everything changed in Canvas during a visit can be put back.

    /api/visit/{cid}/signoff       GET   what is waiting to go to Canvas, and the sign-offs
    /api/visit/{cid}/signoff       POST  {name, agreed: true, note}   record the approval
    /api/visit/{cid}/undo          GET   ?since=session|today|all     changes, newest first
    /api/visit/{cid}/undo/mark     POST  {key, since}                 remember one was undone

Nothing in this module writes to Canvas. A sign-off is a record, kept under
the course's visit/ folder and in the tamper-evident record (audit.py); it
locks nothing and uploads nothing. Undo only lists what the ledger already
offers as Roll back: the page calls each entry's own undo route, which runs as
a job behind that route's own confirmation, exactly as the Record page does.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from .. import audit, ledger
from ..a11y import push as a11y_push
from ..a11y.workdir import KIND_LABEL, load_manifest, load_push_result, workdir as a11y_workdir
from ..content import buildout, unsend as unsendmod
from ..content.paths import BuildDir
from ..docs import gateway
from ..routing import HTTPError, route
from . import core

AREA = "visit"
PREFIX = "/api/visit/{cid}"
SIGNOFFS = "signoffs.json"
UNDONE = "undone.json"
AGREEMENT = "I have seen these changes and agree to them being made to my course"
MAX_NAME = 80
MAX_NOTE = 600

# What a fixed file is called, as an instructor would say it.
FILE_WORDS = {"pptx": ("fixed PowerPoint file", "fixed PowerPoint files"),
              "docx": ("fixed Word file", "fixed Word files"),
              "pdf": ("fixed PDF", "fixed PDFs")}
PAGE_WORDS = {"page": ("restyled page", "restyled pages"),
              "assignment": ("restyled assignment", "restyled assignments"),
              "discussion": ("restyled discussion", "restyled discussions"),
              "quiz": ("restyled quiz description", "restyled quiz descriptions")}
AREA_WORDS = {"a11y": "Accessibility", "docs": "Accessibility", "pdf": "Accessibility",
              "content": "Build", "build": "Build", "courseops": "Tools", "tools": "Tools",
              "assistant": "Assistant", "visit": "Visit"}


def _words(n: int, pair: tuple[str, str]) -> str:
    return f"{n} {pair[0] if n == 1 else pair[1]}"


# ------------------------------------------------------------------ waiting
def _sections(app, cid) -> list[dict]:
    """The report card's file sections, built the way core.card builds them.

    Not core.card itself: this also runs from a CARD_EXTRAS hook, inside
    core.card, and calling it from there would never end. The pages section
    always says 0 waiting; restyled pages are counted from the push plan.
    """
    out = []
    for fn in (lambda: core._office_section(app, cid, "pptx"),
               lambda: core._office_section(app, cid, "docx"),
               lambda: core._pdf_section(app, cid)):
        try:
            out.append(fn())
        except Exception:  # noqa: BLE001 -- one unreadable area must not hide the rest
            continue
    return out


def _restyled(app, cid) -> list[dict]:
    """Restyled bodies that are verified and ready to apply, and not already
    applied. A course with nothing restyled (or nothing verified) is zero."""
    wd = a11y_workdir(app.course_dir(cid))
    try:
        p = a11y_push.plan(wd, exclude=a11y_push.excluded_keys(wd))
    except Exception:  # noqa: BLE001 -- PushRefused, or nothing fetched: nothing waiting
        return []
    m = load_manifest(wd) or {}
    last = load_push_result(wd) or {}
    pushed = set()
    if last.get("dumped_at") == m.get("dumped_at") and not last.get("restored_at"):
        pushed = set(last.get("keys") or [])
    by_kind: dict[str, list[str]] = {}
    for row in p.get("rows") or []:
        if row["key"] in pushed:
            continue
        by_kind.setdefault(row["kind"], []).append(row["key"])
    out = []
    for kind, keys in by_kind.items():
        if kind == "syllabus":
            text = "the restyled syllabus"
        else:
            label = KIND_LABEL.get(kind, kind).lower()
            text = _words(len(keys), PAGE_WORDS.get(kind, (f"restyled {label}", f"restyled {label}s")))
        out.append({"id": f"pages:{kind}", "text": text, "count": len(keys), "keys": sorted(keys)})
    return out


def _build_pieces(app, cid) -> dict:
    """The build-out's written pieces, from the plan and the drafts on this
    computer: {"new": [(key, hash)], "changed": [(key, hash)], "unsent": n}.
    "new" and "changed" pass their checks and could go to Canvas now;
    "unsent" counts every written piece that has never gone, checked or not."""
    out = {"new": [], "changed": [], "unsent": 0}
    build = BuildDir(app.course_dir(cid), cid)
    plan = buildout.load(build)
    if not plan:
        return out
    drafts = {d.get("id"): d for d in build.drafts()}
    sent = plan.get("sent") or {}
    for it in buildout.planned_items(plan):
        rec = (plan.get("items") or {}).get(it["key"]) or {}
        d = drafts.get(rec.get("draft_id") or "")
        if not d:
            continue
        h = buildout.content_hash(d)
        was = (sent.get(it["key"]) or {}).get("hash")
        if not was:
            out["unsent"] += 1
        ok = bool((d.get("findings") or {}).get("ok"))
        if ok and not was:
            out["new"].append((it["key"], h))
        elif ok and was != h:
            out["changed"].append((it["key"], h))
    return out


def _buildout(app, cid) -> list[dict]:
    """Pieces of "Build a whole course" written and not in Canvas yet, and
    pieces changed since they went. Each key carries the piece's content, so
    a piece edited after the instructor signed off is not covered by it."""
    try:
        got = _build_pieces(app, cid)
    except Exception:  # noqa: BLE001 -- an unreadable plan must not hide the rest
        return []
    rows = got["new"] + got["changed"]
    if not rows:
        return []
    n = len(rows)
    text = _words(n, ("piece of the course build", "pieces of the course build"))
    if got["changed"] and got["new"]:
        text += f" ({len(got['changed'])} changed since {'it' if len(got['changed']) == 1 else 'they'} went in)"
    elif got["changed"]:
        text += " changed since " + ("it" if n == 1 else "they") + " went in"
    return [{"id": "buildout", "text": text, "count": n, "keys": sorted(f"{k}@{h}" for k, h in rows)}]


def waiting(app, cid) -> list[dict]:
    """What is prepared on this computer and not in Canvas yet, in plain words.
    From local files only; nothing is read from Canvas."""
    out = []
    for sec in _sections(app, cid):
        n = int(sec.get("waiting_upload") or 0)
        if not n:
            continue
        pair = FILE_WORDS.get(sec.get("id"), (f"fixed file ({sec.get('label')})",
                                               f"fixed files ({sec.get('label')})"))
        out.append({"id": str(sec.get("id")), "text": _words(n, pair), "count": n, "keys": []})
    return out + _restyled(app, cid) + _buildout(app, cid)


# ----------------------------------------------------------------- sign-off
def signoffs(app, cid) -> list[dict]:
    """Every sign-off for the course, newest first."""
    rows = core._read(core.vdir(app, cid) / SIGNOFFS) or []
    rows = [(str(r.get("at") or ""), i, r) for i, r in enumerate(rows) if isinstance(r, dict)]
    rows.sort(key=lambda t: (t[0], t[1]), reverse=True)      # same second: the later one first
    return [r for _, _, r in rows]


def _visit_start(app, cid) -> str:
    sess = core.session(app, cid)
    return str(sess.get("started_at") or "")


def _covering(app, cid, rows: list[dict] | None = None) -> dict | None:
    """The sign-off that counts for what is waiting now: the newest one given
    during the current visit, or the newest one at all if no visit started."""
    start = _visit_start(app, cid)
    for s in (signoffs(app, cid) if rows is None else rows):
        if not start or str(s.get("at") or "") >= start:
            return s
    return None


def not_covered(items: list[dict], signed: dict | None) -> list[dict]:
    """What is waiting now that the sign-off did not list: a kind that was not
    there, more of a kind than was signed for, or a restyled page that was not
    among those signed for."""
    if signed is None:
        return list(items)
    had = {w.get("id"): w for w in signed.get("waiting") or []}
    out = []
    for w in items:
        before = had.get(w["id"])
        if before is None:
            out.append(w)
            continue
        if int(w.get("count") or 0) > int(before.get("count") or 0):
            out.append(w)
            continue
        if w.get("keys") and not set(w["keys"]) <= set(before.get("keys") or []):
            out.append(w)
    return out


def _public(s: dict | None) -> dict | None:
    if not s:
        return None
    return {"at": s.get("at"), "name": s.get("name") or "", "designer": s.get("designer") or "",
            "note": s.get("note") or "", "course": s.get("course") or "",
            "what": [w.get("text") for w in s.get("waiting") or []],
            "statement": s.get("statement") or AGREEMENT}


def signoff_state(app, cid) -> dict:
    sess = core.session(app, cid)
    items = waiting(app, cid)
    all_ = signoffs(app, cid)
    covering = _covering(app, cid, all_)
    newer = not_covered(items, covering)
    return {
        "course_id": str(cid), "course": core.course_name(app, cid),
        "visit": {"started_at": sess.get("started_at"), "ended_at": sess.get("ended_at"),
                  "live": bool(sess.get("started_at") and not sess.get("ended_at")),
                  "instructor": sess.get("instructor") or ""},
        "instructor": sess.get("instructor") or (all_[0].get("name") if all_ else "") or "",
        "statement": AGREEMENT,
        "waiting": [{"id": w["id"], "text": w["text"], "count": w["count"]} for w in items],
        "waiting_total": sum(w["count"] for w in items),
        "latest": _public(covering),
        "covered": bool(covering) and not newer,
        "not_covered": [{"id": w["id"], "text": w["text"], "count": w["count"]} for w in newer],
        "earlier": [_public(s) for s in all_ if s is not covering][:20],
    }


def _designer() -> str:
    """The Canvas account this app is signed in as (audit.actor, the same name
    the tamper-evident record carries)."""
    who = audit.actor() or {}
    return str(who.get("name") or "")


def sign(app, cid, name, agreed, note="") -> dict:
    """Record that the instructor approved what is waiting now. Writes to this
    computer and to the tamper-evident record; never to Canvas."""
    name = " ".join(str(name or "").split())[:MAX_NAME]
    if not name:
        raise ValueError("Type the instructor's name before recording the approval.")
    if agreed is not True:
        raise ValueError("The instructor has to tick the box saying they have seen the "
                         "changes and agree to them. Nothing was recorded.")
    note = " ".join(str(note or "").split())[:MAX_NOTE]
    items = waiting(app, cid)
    who = audit.actor() or {}
    course = core.course_name(app, cid)
    sess = core.session(app, cid)
    rec = {"at": core.now_iso(), "name": name, "agreed": True, "statement": AGREEMENT,
           "note": note, "course_id": str(cid), "course": course,
           "designer": str(who.get("name") or ""), "designer_id": who.get("id"),
           "visit_started_at": sess.get("started_at"),
           "waiting": items}
    what = "; ".join(w["text"] for w in items) or "nothing was waiting to go to Canvas"
    sentence = f"{name} approved the changes waiting for {course}: {what}"
    entry = audit.record(app.course_dir(cid), AREA, "signoff", sentence,
                         count=sum(w["count"] for w in items),
                         detail={"instructor": name, "designer": rec["designer"],
                                 "statement": AGREEMENT, "note": note,
                                 "waiting": [{"id": w["id"], "text": w["text"], "count": w["count"]}
                                             for w in items]},
                         course_id=str(cid))
    rec["audit_seq"] = (entry or {}).get("seq")
    rec["audit_hash"] = (entry or {}).get("hash")
    path = core.vdir(app, cid) / SIGNOFFS
    rows = core._read(path) or []
    rows.append(rec)
    core._write(path, rows[-200:])
    return {"signed": _public(rec), "state": signoff_state(app, cid)}


# --------------------------------------------------------------------- undo
def _key(row: dict, nth: int) -> str:
    blob = json.dumps([row.get("at"), row.get("area"), row.get("kind"), row.get("sentence"),
                       row.get("undo"), nth], sort_keys=True, default=str)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def _keyed(app, cid) -> list[dict]:
    """Every ledger entry, newest first, each with a stable key. Identical
    entries in the same second are told apart by their order in the file."""
    rows = ledger.read(Path(app.course_dir(cid)), limit=100_000)
    seen: dict[str, int] = {}
    for row in reversed(rows):                      # oldest first: the file's order
        base = json.dumps([row.get("at"), row.get("sentence"), row.get("undo")], default=str)
        n = seen.get(base, 0)
        seen[base] = n + 1
        row["_key"] = _key(row, n)
    return rows


def _routes(cid) -> dict[str, re.Pattern]:
    """The undo routes this page knows how to drive, for this course only."""
    c = re.escape(str(cid))
    kinds = "|".join(re.escape(k) for k, v in gateway.KINDS.items() if not v.report_only)
    return {
        "html": re.compile(rf"^/a11y/{c}/html/restore$"),
        "files": re.compile(rf"^/a11y/{c}/({kinds})/restore$"),
        "pdf": re.compile(rf"^/pdf/{c}/rollback$"),
        "dates": re.compile(rf"^/tools/{c}/dates/apply$"),
        "nav": re.compile(rf"^/tools/{c}/nav$"),
        # Starting a course fresh is undone by importing the backup made first.
        # (Build a whole course's own sends are below.)
        "import": re.compile(rf"^/tools/{c}/import$"),
        # A build-out is taken back out by the send it recorded (content/unsend.py).
        "unsend": re.compile(rf"^/build/{c}/course/unsend$"),
    }


def _unsend_state(app, cid, body: dict) -> tuple[str, str | None]:
    """(why this build-out cannot be taken back here, or ""; when it was
    already taken back, or None). From this computer's record only."""
    send_id = str((body or {}).get("send") or "")
    if not send_id:
        return "CourseForge did not note which build-out this was, so it cannot take it back from here.", None
    try:
        entry, refusal = unsendmod.which(BuildDir(app.course_dir(cid), cid), send_id)
    except Exception:  # noqa: BLE001
        return "The record of what this build-out put in the course could not be read.", None
    if entry and entry.get("undone_at"):
        return "", str(entry["undone_at"])
    return refusal, None


def _which(route_: str, cid) -> str | None:
    for name, pat in _routes(cid).items():
        if pat.match(route_ or ""):
            return name
    return None


def _undone(app, cid) -> dict:
    return core._read(core.vdir(app, cid) / UNDONE) or {}


def undo_list(app, cid, since: str | None = "session") -> dict:
    start, label = core._since(app, cid, since or "session")
    rows = _keyed(app, cid)
    marks = _undone(app, cid)
    # The pages' Restore puts back the originals kept by the LAST restyle only,
    # so only the newest restyle entry can be undone with it.
    newest_html = next((r["_key"] for r in rows
                        if _which(((r.get("undo") or {}).get("route") or ""), cid) == "html"), None)
    last_push = load_push_result(a11y_workdir(app.course_dir(cid))) or {}
    out = []
    for r in rows:
        if start and str(r.get("at") or "") < start:
            continue
        undo = r.get("undo") if isinstance(r.get("undo"), dict) else None
        route_ = str((undo or {}).get("route") or "")
        kind = _which(route_, cid) if route_ else None
        mark = marks.get(r["_key"])
        why = ""
        is_undo = False
        if not route_:
            k = str(r.get("kind") or "")
            said = str(r.get("sentence") or "").lower()
            if k.endswith(("restore", "rollback", "unsend")) or \
                    said.startswith(("put ", "rolled back", "took the build-out")):
                why = "This was itself an undo of an earlier change."
                is_undo = True
            else:
                why = "CourseForge kept no way to put this back. Change it back in Canvas if it needs to be."
        elif kind is None:
            why = "This change can be rolled back from the Record page, but not from here."
        elif kind == "html" and r["_key"] != newest_html:
            why = ("A later restyle of the pages replaced this one, and only the most recent "
                   "restyle can be put back.")
        undone_elsewhere = (kind == "html" and r["_key"] == newest_html and not mark
                            and str(last_push.get("restored_at") or "") >= str(r.get("at") or "￿"))
        elsewhere_at = last_push.get("restored_at") if undone_elsewhere else None
        if kind == "unsend" and not why:
            # Taken back already (here or on the build-out page), or built on by a later one.
            why, back_at = _unsend_state(app, cid, (undo or {}).get("body") or {})
            if back_at and not mark:
                undone_elsewhere, elsewhere_at = True, back_at
        body = dict((undo or {}).get("body") or {})
        # The pages' Restore answers with a preview unless asked to apply;
        # every other undo route ignores the word or already carries it.
        body.setdefault("apply", True)
        out.append({
            "key": r["_key"], "at": r.get("at"), "sentence": r.get("sentence") or "",
            "area": r.get("area") or "", "area_label": AREA_WORDS.get(r.get("area"), r.get("area") or ""),
            "count": r.get("count"), "url": r.get("url"),
            "can_undo": bool(kind) and not why,
            "why_not": why,
            "is_undo": is_undo,
            "undone": bool(mark) or undone_elsewhere,
            "undone_at": (mark or {}).get("at") or (elsewhere_at if undone_elsewhere else None),
            "undone_here": bool(mark),
            "route": route_ if kind and not why else "",
            "body": body if kind and not why else {},
        })
    return {"course_id": str(cid), "course": core.course_name(app, cid),
            "since": since or "session", "covers": label, "from": start,
            "visit_started": bool(_visit_start(app, cid)),
            "rows": out,
            "counts": {"total": len(out),
                       "undoable": sum(1 for x in out if x["can_undo"] and not x["undone"]),
                       "undone": sum(1 for x in out if x["undone"]),
                       # An undo is not a change left standing, so it is not counted
                       # among the ones that "cannot be undone here".
                       "not_here": sum(1 for x in out if not x["can_undo"] and not x["undone"]
                                       and not x["is_undo"])}}


def mark_undone(app, cid, key: str) -> dict:
    """Remember that one change was undone (the page calls this after that
    entry's own undo route finished). Writes to this computer only."""
    key = str(key or "").strip()
    row = next((r for r in _keyed(app, cid) if r["_key"] == key), None)
    if row is None:
        raise ValueError("That change is no longer in the course's record. Reload the page.")
    marks = _undone(app, cid)
    marks[key] = {"at": core.now_iso(), "entry_at": row.get("at"),
                  "sentence": row.get("sentence") or ""}
    core._write(core.vdir(app, cid) / UNDONE, marks)
    return marks[key]


# -------------------------------------------------------------------- hooks
def _day(iso) -> str:
    try:
        d = datetime.fromisoformat(str(iso)).astimezone()
    except (TypeError, ValueError):
        return str(iso or "")
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def card_extra(app, cid) -> dict:
    sess = core.session(app, cid)
    live = bool(sess.get("started_at") and not sess.get("ended_at"))
    items = waiting(app, cid)
    covering = _covering(app, cid)
    newer = not_covered(items, covering)
    out = {"signoff": {"waiting": sum(w["count"] for w in items),
                       "covered": bool(covering) and not newer,
                       "latest": _public(covering)}}
    if live and newer:
        text = ("Changes are waiting and the instructor has not signed off" if covering is None
                else "Changes were prepared after the instructor signed off")
        out["first"] = [{"text": text, "href": f"#/c/{cid}/visit/signoff"}]
    return out


def summary_extra(app, cid, summary) -> dict | None:
    start = str((summary or {}).get("since") or "")
    lines = []
    for s in reversed(signoffs(app, cid)):          # oldest first, like the rest of it
        if start and str(s.get("at") or "") < start:
            continue
        what = "; ".join(w.get("text") or "" for w in s.get("waiting") or []) \
            or "nothing was waiting to go to Canvas"
        line = f"Approved by {s.get('name')} on {_day(s.get('at'))}: {what}"
        if s.get("note"):
            line += f" (note: {s['note']})"
        lines.append(line)
    return {"title": "Approval", "lines": lines} if lines else None


def buildout_card_extra(app, cid) -> dict:
    """A "start here" line when "Build a whole course" has pieces written and
    not in Canvas yet. Reads this computer only."""
    try:
        n = _build_pieces(app, cid)["unsent"]
    except Exception:  # noqa: BLE001
        return {}
    if not n:
        return {}
    text = (f"{_words(n, ('piece of the course build', 'pieces of the course build'))} "
            f"{'is' if n == 1 else 'are'} written and not in Canvas yet")
    return {"first": [{"text": text, "href": f"#/c/{cid}/build/course/canvas"}],
            "buildout": {"unsent": n}}


core.CARD_EXTRAS.append(card_extra)
core.CARD_EXTRAS.append(buildout_card_extra)
core.SUMMARY_EXTRAS.append(summary_extra)


# ------------------------------------------------------------------- routes
@route("GET", PREFIX + "/signoff", AREA)
def signoff_get(req):
    return signoff_state(req.app, req.params["cid"])


@route("POST", PREFIX + "/signoff", AREA)
def signoff_post(req):
    body = req.body or {}
    try:
        return sign(req.app, req.params["cid"], body.get("name"), body.get("agreed"),
                    body.get("note") or "")
    except ValueError as exc:
        raise HTTPError(400, str(exc)) from None


@route("GET", PREFIX + "/undo", AREA)
def undo_get(req):
    since = req.q("since", "session") or "session"
    if since not in ("session", "today", "week", "all"):
        raise HTTPError(400, "Show changes from this visit, today, or everything on record.")
    return undo_list(req.app, req.params["cid"], since)


@route("POST", PREFIX + "/undo/mark", AREA)
def undo_mark(req):
    body = req.body or {}
    cid = req.params["cid"]
    if not body.get("key"):
        raise HTTPError(400, "Which change was undone?")
    try:
        mark_undone(req.app, cid, body["key"])
    except ValueError as exc:
        raise HTTPError(400, str(exc)) from None
    since = body.get("since") if body.get("since") in ("session", "today", "week", "all") else "session"
    return undo_list(req.app, cid, since)
