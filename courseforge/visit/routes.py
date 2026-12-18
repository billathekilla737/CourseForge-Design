"""HTTP routes for the visit.

    /api/visit/prep                 POST  {course_ids, fix_pdfs}   (job) look at courses ahead
    /api/visit/prep/status          POST  {course_ids}             when each was last prepared
    /api/visit/{cid}/card           GET   the report card
    /api/visit/{cid}/ask            GET   the questions for the instructor
    /api/visit/{cid}/ask/answer     POST  {id, text, decorative, skip, heading}
    /api/visit/{cid}/ask/polish     POST  {said, context, what}    Claude turns it into alt text
    /api/visit/{cid}/ask/finish     POST                           (job) write PDF answers in
    /api/visit/{cid}/session        POST  {action: start|end|purpose, instructor, purpose: fix|build}
    /api/visit/{cid}/session        GET   whether a visit is in progress (the strip in other areas)
    /api/visit/{cid}/guide          GET   the order of the visit and the one thing to do next
    /api/visit/{cid}/summary        GET   ?since=session|today|week|all

None of these writes to Canvas. Prep reads it; answers are saved on this
computer next to the files they belong to; uploads stay in the areas, behind
their own confirmation.
"""
from __future__ import annotations

from ..routing import HTTPError, route
from . import core
# Feature modules of the visit. Each registers its own routes and hooks when
# imported (docs/VISIT-EXTENSIONS.md). The order is the order their "start
# here" lines appear on the report card: approval and overdue follow-ups first.
from . import safety, board, checks, sections, estimate  # noqa: F401,E401

# Said outright, not left to whichever module happened to be imported first
# (a test or a command-line verb may import one on its own): the report card
# keeps only the first eight lines, so what matters most must come first.
_ORDER = ("safety", "board", "checks", "sections", "estimate")


def _rank(fn) -> int:
    name = fn.__module__.rsplit(".", 1)[-1]
    return _ORDER.index(name) if name in _ORDER else len(_ORDER)


core.CARD_EXTRAS.sort(key=_rank)
core.SUMMARY_EXTRAS.sort(key=_rank)

AREA = "visit"
PREFIX = "/api/visit/{cid}"


def install(app) -> None:
    """Routes register at import; nothing to hang on the app."""


def _ids(body) -> list[str]:
    ids = (body or {}).get("course_ids") or []
    if not isinstance(ids, list):
        ids = [ids]
    return [str(x) for x in ids if str(x).strip()]


@route("POST", "/api/visit/prep", AREA)
def prep(req):
    ids = _ids(req.body)
    if not ids:
        raise HTTPError(400, "Pick at least one course to prepare.")
    fix_pdfs = (req.body or {}).get("fix_pdfs", True) is not False

    def job(log):
        return core.prepare(req.app, ids, fix_pdfs=fix_pdfs, log=log)
    return req.job("visit.prep", job)


@route("POST", "/api/visit/prep/status", AREA)
def prep_status(req):
    return {"courses": core.prep_status(req.app, _ids(req.body))}


@route("GET", PREFIX + "/card", AREA)
def card(req):
    return core.card(req.app, req.params["cid"])


@route("GET", PREFIX + "/ask", AREA)
def ask(req):
    return core.ask_state(req.app, req.params["cid"])


@route("POST", PREFIX + "/ask/answer", AREA)
def ask_answer(req):
    body = req.body or {}
    if not body.get("id"):
        raise HTTPError(400, "Which question is this the answer to?")
    try:
        return core.answer(req.app, req.params["cid"], body["id"], text=body.get("text") or "",
                           decorative=bool(body.get("decorative")), skip=bool(body.get("skip")),
                           heading=body.get("heading"))
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPError(400, str(exc)) from None


@route("POST", PREFIX + "/ask/polish", AREA)
def ask_polish(req):
    body = req.body or {}
    try:
        return core.polish(req.app, body.get("said") or "", context=body.get("context") or "",
                           what=body.get("what") or "image")
    except ValueError as exc:
        raise HTTPError(400, str(exc)) from None


@route("POST", PREFIX + "/ask/finish", AREA)
def ask_finish(req):
    cid = req.params["cid"]

    def job(log):
        return core.finish_answers(req.app, cid, log)
    return req.job("visit.ask.finish", job)


@route("GET", PREFIX + "/guide", AREA)
def guide(req):
    """The order of the visit and the one thing to do next. From this computer
    only; nothing is read from Canvas."""
    cid = req.params["cid"]
    signoff = None
    try:                                      # sign-off is a feature of its own; without it the step is left out
        from . import safety
        signoff = safety.signoff_state(req.app, cid)
    except Exception:  # noqa: BLE001
        signoff = None
    if req.flag("light"):
        # For the strip the other areas show: only "what is next" of a visit
        # that is for building the course. No report card is built for it.
        sess = core.session(req.app, cid)
        live = bool(sess.get("started_at") and not sess.get("ended_at"))
        if not (live and sess.get("purpose") == "build"):
            return {"course_id": str(cid), "next": None,
                    "visit": {"live": live, "purpose": sess.get("purpose") or ""}}
        return core.guide_from({"course_id": str(cid), "course": core.course_name(req.app, cid),
                                "session": sess}, signoff, build_state(req.app, cid))
    return core.guide(req.app, cid, signoff, build_state(req.app, cid))


def build_state(app, cid) -> dict | None:
    """Where Build a whole course stands for this course, in the few numbers the
    path needs. From this computer only. None when it cannot be read."""
    try:
        from ..content import buildout
        st = buildout.status(app, cid)
    except Exception:  # noqa: BLE001 -- the path works without it
        return None
    counts = st.get("counts") or {}
    out = {"has_plan": bool(st.get("plan")), "total": len(st.get("items") or []),
           **{k: int(counts.get(k) or 0) for k in ("planned", "failed", "to_fix", "written", "in_canvas", "changed")}}
    # A piece the last send left out on purpose (a syllabus that was kept, a page
    # of the same name already there) stays "written" for good. It is not still
    # waiting: counted as waiting, the path would say "put it in" for ever.
    left = 0
    try:
        from ..content import unsend
        from ..content.paths import BuildDir
        sent = [r for r in unsend.sends(BuildDir(app.course_dir(cid), cid))
                if not r.get("undone_at") and not r.get("partial")]
        last = str(sent[-1].get("at") or "") if sent else ""
        slots = (st.get("plan") or {}).get("items") or {}
        if last:
            for it in st.get("items") or []:
                wrote = str((slots.get(it.get("key")) or {}).get("written_at") or "")
                if it.get("state") == "written" and wrote and wrote <= last:
                    left += 1
    except Exception:  # noqa: BLE001
        left = 0
    out["left_out"] = left
    out["written"] = max(0, out["written"] - left)
    out["total"] = max(0, out["total"] - left)
    return out


def hub_status(app, cid) -> dict:
    """The Visit card on the course hub: where the visit stands, and the next
    step as its button. From this computer only."""
    signoff = None
    try:
        from . import safety
        signoff = safety.signoff_state(app, cid)
    except Exception:  # noqa: BLE001
        signoff = None
    g = core.guide(app, cid, signoff, build_state(app, cid))
    v, nx = g["visit"], g["next"]
    if v["live"]:
        first = "A visit is in progress" + (f" with {v['instructor']}" if v["instructor"] else "") + "."
    elif v["ended_at"] and nx["step"] == "wrap":
        first = "The last visit has ended."
    elif v["ended_at"]:
        first = "No visit is in progress. The last one has ended."
    else:
        first = "No visit has been started for this course."
    # What is still open, less the step "Next" already names and steps that are only waiting on it.
    todo = [s["label"] + ": " + s["note"] for s in g["steps"]
            if s["state"] != "done" and s["id"] not in ("wrap", nx["step"]) and not s["note"].startswith("after step")]
    lines = [first, "Next: " + nx["text"]] + (["Still open: " + "; ".join(todo) + "."] if todo else [])
    here = f"#/c/{cid}/visit"
    # Starting, ending and getting ready are buttons on the Visit page itself.
    label = {"start": "Start a visit", "end": "Back to the visit", "prep": "Open the visit"}.get(nx["action"], nx["label"])
    return {"lines": lines, "actions": [{"label": label, "href": here if nx["action"] else nx["href"]}]}


@route("GET", PREFIX + "/session", AREA)
def session_now(req):
    """Whether a visit is in progress, for the strip the other areas show."""
    sess = core.session(req.app, req.params["cid"])
    return {"live": bool(sess.get("started_at") and not sess.get("ended_at")),
            "started_at": sess.get("started_at"), "ended_at": sess.get("ended_at"),
            "instructor": sess.get("instructor") or "",
            "purpose": sess.get("purpose") if sess.get("purpose") in core.PURPOSES else ""}


@route("POST", PREFIX + "/session", AREA)
def session(req):
    cid = req.params["cid"]
    body = req.body or {}
    if body.get("action") == "end":
        return core.end_session(req.app, cid)
    if body.get("action") == "purpose":
        want = str(body.get("purpose") or "")
        rec = core.set_purpose(req.app, cid, want)
        if rec.get("purpose") != want:             # an ended visit, or not one of the two
            raise HTTPError(409, "That could not be changed: no visit is in progress. Start one first.")
        return rec
    return core.start_session(req.app, cid, instructor=body.get("instructor") or "",
                              purpose=str(body.get("purpose") or ""))


@route("GET", PREFIX + "/summary", AREA)
def summary(req):
    return core.summary(req.app, req.params["cid"], since=req.q("since") or None)
