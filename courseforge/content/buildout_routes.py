"""Routes for building a whole course, under /api/build/{cid}/course.

    GET  course                 the plan, its pieces and what is known about the course, the
                                college calendar's term formats and format_suggested
    POST course/start           {start, end|weeks, weeks_count, format_id, by, units,
                                 unit_weeks, lesson_each_week, level, title, format,
                                 follow_breaks, follow_breaks_chosen, ...}  make or remake the plan;
                                changing follow_breaks lays the term out again, like a date
    POST course/plan            {weeks: [...], points, look}           the designer's outline edits
    POST course/material        {name, data: base64 | text}            add something the instructor brought
    POST course/material/remove {id}
    POST course/outline         job: Claude proposes topics, objectives and titles
    POST course/write           job (can be stopped): Claude writes what is not written yet
    POST course/send            job: without apply, what would happen; with apply, gated and ledgered
    POST course/discard         {drafts}                               throw the plan away

    GET  /api/build/syllabus-template           which syllabus new ones are modelled on
    POST /api/build/syllabus-template           {course_id} keep that course's syllabus as the model
    POST /api/build/syllabus-template/clear     go back to the neutral layout

Only course/send with apply writes to Canvas. It runs behind req.app._gate and
is recorded with ledger.record. Setting the template READS one syllabus body.
"""
from __future__ import annotations

import base64
import binascii
import json

from .. import ledger
from ..routing import HTTPError, route
from . import buildout, existing
from .common import course_url
from .paths import BuildDir

AREA = "build"
PREFIX = "/api/build/{cid}/course"


def _build(app, cid) -> BuildDir:
    return BuildDir(app.course_dir(cid), cid)


def _plain(fn):
    """A ValueError from buildout is a sentence for the person; say it."""
    try:
        return fn()
    except ValueError as exc:
        raise HTTPError(400, str(exc)) from None


@route("GET", PREFIX, AREA)
def get_state(req):
    cid = req.params["cid"]
    from . import sync as build_sync
    try:
        if not buildout.load(_build(req.app, cid)):
            # Nothing here yet: it may be waiting in the designer's Canvas files
            # from another PC. Opening Drafts would fetch it; so does this.
            build_sync.hydrate(req.app, cid)
        build_sync.watch(req.app, cid)        # and what is done here goes back the other way
    except Exception:  # noqa: BLE001 -- the copy to another PC is never worth failing a page for
        pass
    out = buildout.status(req.app, cid)
    if out.get("plan") is None or req.flag("canvas"):
        # Nothing laid out yet (or the designer asked again): read the course
        # as it stands in Canvas, so the form opens filled in and only what
        # Canvas does not know is typed. A read. Anything Canvas does not
        # answer is left for the designer.
        try:
            got = buildout.canvas_facts(req.app, cid)
            known = out.setdefault("known", {})
            for key, value in got["facts"].items():
                if value:
                    known[key] = value
            out["canvas"] = {"found": got["found"], "said": got["said"], "shell": got["shell"],
                             "teachers": got["teachers"]}
        except Exception as exc:  # noqa: BLE001
            from ..routing import error_text
            out["canvas"] = {"found": [], "said": {}, "shell": None, "teachers": [],
                             "error": error_text(exc)}
    # The term the form pre-picks: from how the course meets and its start date.
    # A plan that already names its format keeps it (plan.info.format_id).
    known = out.get("known") or {}
    out["format_suggested"] = buildout.suggest_format(out.get("formats") or [], known.get("start"),
                                                      known.get("format") or "")
    # And for each way of meeting, so changing "How it meets" on the form can
    # re-pick the term when the pick was this automatic suggestion.
    out["format_suggested_by"] = {h: buildout.suggest_format(out.get("formats") or [], known.get("start"), h)
                                  for h in ("",) + buildout.HOW_MEETS}
    return out


@route("POST", PREFIX + "/start", AREA)
def start(req):
    cid = req.params["cid"]
    _plain(lambda: buildout.new_plan(req.app, cid, dict(req.body or {})))
    return buildout.status(req.app, cid)


@route("POST", PREFIX + "/plan", AREA)
def edit(req):
    cid = req.params["cid"]
    _plain(lambda: buildout.edit_plan(_build(req.app, cid), dict(req.body or {})))
    return buildout.status(req.app, cid)


@route("POST", PREFIX + "/material", AREA)
def material_add(req):
    cid = req.params["cid"]
    body = req.body or {}
    if not body:
        # The server drops a body over its size limit before it gets here.
        raise HTTPError(400, "Nothing arrived. A file over 10 MB is too large to add: split it, "
                             "or paste the part that matters.")
    data = None
    if body.get("data"):
        try:
            data = base64.b64decode(str(body["data"]).split(",", 1)[-1], validate=False)
        except (binascii.Error, ValueError):
            raise HTTPError(400, "That file did not arrive whole. Try adding it again.") from None
    row = _plain(lambda: buildout.add_material(_build(req.app, cid), body.get("name") or "",
                                               data=data, text=body.get("text")))
    return {"added": row, "state": buildout.status(req.app, cid)}


@route("POST", PREFIX + "/material/remove", AREA)
def material_remove(req):
    cid = req.params["cid"]
    buildout.remove_material(_build(req.app, cid), (req.body or {}).get("id"))
    return buildout.status(req.app, cid)


@route("POST", PREFIX + "/outline", AREA)
def outline(req):
    cid = req.params["cid"]
    app = req.app
    if not buildout.load(_build(app, cid)):
        raise HTTPError(400, "Set the course up first.")

    def job(log):
        buildout.outline(app, cid, log)
        return {"state": buildout.status(app, cid)}
    return req.job("build.course.outline", job)


@route("POST", PREFIX + "/write", AREA)
def write(req):
    cid = req.params["cid"]
    app = req.app
    body = req.body or {}
    keys = body.get("keys")
    if keys is not None and not isinstance(keys, list):
        raise HTTPError(400, "Which pieces? The list is not a list.")
    if not buildout.load(_build(app, cid)):
        raise HTTPError(400, "Set the course up first.")
    redo = bool(body.get("redo"))

    def job(log):
        return buildout.write(app, cid, log, keys=[str(k) for k in keys] if keys is not None else None,
                              redo=redo)
    jobs = getattr(app, "jobs", None)
    if jobs is not None and hasattr(jobs, "start"):
        # Started here so Stop is offered: writing a full course is long, and a
        # piece already written stays written when it stops.
        return {"job": jobs.start("build.course.write", job, key=f"build.course.write.{cid}",
                                  cancellable=True)}
    return req.job("build.course.write", job)


@route("POST", PREFIX + "/send", AREA)
def send(req):
    cid = req.params["cid"]
    app = req.app
    body = req.body or {}
    do_apply = bool(body.get("apply"))
    replace_syllabus = bool(body.get("replace_syllabus"))
    publish = bool(body.get("publish"))
    token = req.confirm
    if not buildout.load(_build(app, cid)):
        raise HTTPError(400, "Set the course up first.")

    def job(log):
        if not do_apply:
            log("reading the course")
            return {"plan": buildout.send_plan(app, cid, replace_syllabus=replace_syllabus,
                                               publish=publish), "applied": False}

        def gate(payload, sentence, detail):
            app._gate("build.course", payload, sentence, token, detail=json.dumps(detail[:60]),
                      what="building out the course")
        from ..courseops.common import Refused
        try:
            out = buildout.send(app, cid, gate, log, replace_syllabus=replace_syllabus, publish=publish)
        except buildout.PartialSend as exc:
            # Canvas was changed, so it goes in the record even though it did not finish.
            ledger.record(app.course_dir(cid), AREA, exc.sentence,
                          url=course_url(app.cfg.base_url, cid, "/modules"), count=exc.made,
                          kind="buildout.partial")
            raise Refused(str(exc)) from None
        except ValueError as exc:
            raise Refused(str(exc)) from None
        if out.get("applied"):
            # The way back takes out exactly what this send put in (content/unsend.py).
            ledger.record(app.course_dir(cid), AREA, out["sentence"],
                          url=course_url(app.cfg.base_url, cid, "/modules"),
                          count=out["result"]["count"] + out["result"]["modules_created"],
                          kind="buildout",
                          undo={"route": f"/build/{cid}/course/unsend",
                                "body": {"send": out["send_id"], "apply": True}})
        out["state"] = buildout.status(app, cid)
        return out
    return req.job("build.course.send", job)


@route("POST", PREFIX + "/read", AREA)
def read_existing(req):
    """Read what the instructor already put in the course onto this computer:
    its modules, pages, assignments, quizzes, syllabus and the words of its
    documents. Reads Canvas; changes nothing there."""
    cid = req.params["cid"]
    app = req.app
    if not buildout.load(_build(app, cid)):
        raise HTTPError(400, "Set the course up first.")
    files = (req.body or {}).get("files", True) is not False

    def job(log):
        record = existing.ingest(app, cid, log, read_files=files)
        return {"read": existing.summary_sentence(record), "state": buildout.status(app, cid)}
    return req.job("build.course.read", job)


@route("POST", PREFIX + "/clear", AREA)
def clear_existing(req):
    """Start fresh: delete what was in the course before, after a backup.
    Without apply, what would go and whether it may. With apply, behind the
    confirm gate, recorded in the ledger with the backup as the way back."""
    cid = req.params["cid"]
    app = req.app
    do_apply = bool((req.body or {}).get("apply"))
    token = req.confirm

    def job(log):
        if not do_apply:
            log("reading the course")
            return {"plan": existing.clear_plan(app, cid), "applied": False}

        def gate(payload, sentence, detail):
            app._gate("build.course.clear", payload, sentence, token, detail=json.dumps(detail[:60]),
                      what="starting the course fresh")
        try:
            out = existing.clear(app, cid, gate, log)
        except ValueError as exc:
            from ..courseops.common import Refused
            raise Refused(str(exc)) from None
        if out.get("applied"):
            # The way back is the backup: importing it puts the old work in again.
            ledger.record(app.course_dir(cid), AREA, out["sentence"],
                          url=course_url(app.cfg.base_url, cid, "/modules"), count=out["count"],
                          kind="buildout.clear",
                          undo={"route": f"/tools/{cid}/import",
                                "body": {"imscc_path": out["backup"]["path"], "force": True, "apply": True}})
        out["state"] = buildout.status(app, cid)
        return out
    return req.job("build.course.clear", job)


@route("POST", PREFIX + "/discard", AREA)
def discard(req):
    cid = req.params["cid"]
    out = buildout.discard(_build(req.app, cid), drafts_too=bool((req.body or {}).get("drafts")))
    return {**out, "state": buildout.status(req.app, cid)}


# ---------------------------------------------------- the syllabus template
@route("GET", "/api/build/syllabus-template", AREA)
def template_get(req):
    return buildout.template_info(req.app)


@route("POST", "/api/build/syllabus-template", AREA)
def template_set(req):
    course_id = str((req.body or {}).get("course_id") or "").strip()
    if not course_id:
        raise HTTPError(400, "Which course's syllabus? Pick one.")
    return _plain(lambda: buildout.set_template(req.app, course_id))


@route("POST", "/api/build/syllabus-template/clear", AREA)
def template_clear(req):
    return buildout.clear_template(req.app)
