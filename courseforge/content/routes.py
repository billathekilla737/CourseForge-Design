"""Routes for the Build area, under /api/build/{cid}/.

    GET  state                      drafts, manifest summary, last push, needs
    POST draft                      job: Claude drafts {kind, title, module, points, brief, look, source}
    GET  drafts                     every draft (summaries)
    POST drafts                     save human edits {id, title, html, quiz, module, module_id,
                                    position, points, group, publish, brief}; re-scans
    GET  drafts/{id}                one draft in full
    GET  drafts/{id}/preview        {html} sanitised for the review pane
    POST drafts/{id}/again          job: draft it again {brief, mode: replace|new, replace_edits}
    POST drafts/{id}/delete
    POST scan                       {html, kind, quiz} -> findings, nothing saved
    POST place                      job: create the object and its module item (gated, ledgered);
                                    a typed module or group that does not exist is named and created
    GET  manifest / POST manifest   the saved manifest ("course plan file" on screen)
    POST manifest/delete            remove the saved manifest
    POST manifest/verify            verify_slots + check_style, nothing sent
    POST manifest/push              job: dry-run plan; with apply, gated push
    GET  rubrics / POST rubrics     the saved rubric definitions (POST validates)
    POST rubrics/delete             remove the saved rubric definitions
    POST rubrics/push               job: dry-run plan; with apply, gated push
    GET  modules                    for the placement picker
    GET  groups                     assignment groups

Every Canvas write runs inside a job, behind req.app._gate, and is recorded
with ledger.record afterwards. Only app.content is used.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from .. import htmlclean, ledger
from ..routing import HTTPError, route
from . import check_style, generate, manifest as mf, push_pages, push_project
from . import place as placemod, rubrics as rubricsmod, state as statemod, verify_slots
from . import sync as build_sync
from .common import course_url, publish_word
from .paths import BuildDir

AREA = "build"


def install(app) -> None:
    """Register routes and copy drafts to Canvas user files after a local save."""
    app.build_area = {"installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    from . import paths as build_paths

    def _changed(cid):
        build_sync.push(app, cid)

    build_paths.on_change = _changed


# ---------------------------------------------------------------- helpers
def _build(app, cid) -> BuildDir:
    return BuildDir(app.course_dir(cid), cid)


def _course(app, cid) -> dict:
    for c in app.store.courses() or []:
        if str(c.get("id")) == str(cid):
            return c
    return {}


def _course_name(app, cid, client=None) -> str:
    course = _course(app, cid)
    name = course.get("name")
    if not name and client is not None:
        try:
            name = client.course_detail(cid).get("name")
        except Exception:  # noqa: BLE001
            name = None
    return name or f"course {cid}"


def _course_label(app, cid) -> str:
    course = _course(app, cid)
    return " ".join(x for x in (course.get("course_code"), course.get("name")) if x) or ""


def _palette(app) -> set[str]:
    brand = generate.load_brand(getattr(app.cfg, "brand_path", "") or None)
    return generate.palette_of(brand)


def _draft_summary(d: dict) -> dict:
    findings = d.get("findings") or {}
    return {"id": d.get("id"), "kind": d.get("kind"), "title": d.get("title"),
            "module": d.get("module"), "module_id": d.get("module_id"),
            "position": d.get("position"), "group": d.get("group"),
            "points": (d.get("assignment") or {}).get("points"),
            "publish": d.get("publish"), "look": d.get("look"),
            "scan_ok": findings.get("ok"),
            "scan_failed": len((findings.get("style") or {}).get("failed") or [])
            + len((findings.get("quiz") or {}).get("failed") or []),
            "source": d.get("source") or {}, "summary": d.get("summary"),
            "created_at": d.get("created_at"), "updated_at": d.get("updated_at"),
            "placed": d.get("placed"), "chars": len(d.get("html") or ""),
            "buildout": d.get("buildout"), "hand_edited": generate.hand_edited(d),
            "questions": len((d.get("quiz") or {}).get("questions") or []) if d.get("kind") == "quiz" else None}


def _detail(rows: list[dict]) -> str:
    """askConfirm parses `detail` as JSON when it is a list of {label, from, to}."""
    return json.dumps(rows[:40])


def _ago(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        then = datetime.fromisoformat(iso)
        if then.tzinfo is None:
            then = then.replace(tzinfo=timezone.utc)
        secs = (datetime.now(timezone.utc) - then).total_seconds()
    except ValueError:
        return ""
    if secs < 90:
        return "just now"
    if secs < 5400:
        return f"{int(secs // 60)} minutes ago"
    if secs < 129600:
        return f"{int(round(secs / 3600))} hours ago"
    return f"{int(secs // 86400)} days ago"


# ------------------------------------------------------------------ state
@route("GET", "/api/build/{cid}/state", AREA)
def state(req):
    cid = req.params["cid"]
    try:
        sync_info = build_sync.hydrate(req.app, cid) or {}
    except Exception as exc:  # noqa: BLE001
        sync_info = {"did": "error", "reason": f"{type(exc).__name__}: {exc}"}
    build = _build(req.app, cid)
    manifest = build.manifest()
    summary = mf.summary(manifest) if manifest else None
    problems = mf.validate(manifest) if manifest else []
    try:
        st = statemod.load(build)
        state_error = ""
    except ValueError as exc:
        st, state_error = None, str(exc)
    return {
        "course_id": str(cid),
        "course_name": _course_name(req.app, cid),
        "drafts": [_draft_summary(d) for d in build.drafts()],
        "manifest": summary, "manifest_problems": problems,
        "manifest_saved": manifest is not None,
        "rubrics": len(build.rubrics() or []) if isinstance(build.rubrics(), list) else 0,
        "last_push": build.last_push(),
        "state": {"owned": statemod.owns(st, cid), "pages": len((st or {}).get("pages") or {}),
                  "modules": len((st or {}).get("modules") or {}), "error": state_error},
        "kinds": list(generate.KINDS), "looks": list(generate.LOOKS),
        "default_look": getattr(req.app.cfg, "a11y_look", "hybrid") or "hybrid",
        "model": req.app.cfg.model, "models": req.app.cfg.models,
        "needs": [],
        "sync": sync_info,
    }


@route("POST", "/api/build/{cid}/sync", AREA)
def sync_resolve(req):
    """Settle a diverged Build replica. take is local or remote."""
    take = str((req.body or {}).get("take") or "")
    try:
        return build_sync.resolve(req.app, req.params["cid"], take)
    except ValueError as exc:
        raise HTTPError(400, str(exc)) from None
    except RuntimeError as exc:
        raise HTTPError(503, str(exc)) from None


# ----------------------------------------------------------------- drafts
@route("POST", "/api/build/{cid}/draft", AREA)
def draft(req):
    cid = req.params["cid"]
    body = dict(req.body or {})
    if body.get("kind") not in generate.KINDS:
        raise HTTPError(400, "Pick a kind: page, syllabus, assignment, discussion, quiz or study-guide.")
    if not (body.get("title") or "").strip():
        raise HTTPError(400, "Give the draft a title first.")
    app = req.app
    build = _build(app, cid)
    label = _course_label(app, cid)

    def job(log):
        log(f"drafting the {body['kind']} '{body['title']}'", 0, 2)
        record = generate.draft(app.cfg, build, body, log, course_label=label)
        log("scanned and saved", 2, 2)
        return {"draft": record, "id": record["id"]}
    return req.job("build.draft", job)


@route("GET", "/api/build/{cid}/drafts", AREA)
def drafts(req):
    build = _build(req.app, req.params["cid"])
    return {"drafts": [_draft_summary(d) for d in build.drafts()]}


@route("POST", "/api/build/{cid}/drafts", AREA)
def save_draft(req):
    cid = req.params["cid"]
    body = dict(req.body or {})
    did = body.pop("id", None)
    if not did:
        raise HTTPError(400, "Which draft? The id is missing.")
    build = _build(req.app, cid)
    try:
        record = generate.update_draft(build, did, body, _palette(req.app))
    except FileNotFoundError:
        raise HTTPError(404, "That draft no longer exists.") from None
    return {"draft": record}


@route("POST", "/api/build/{cid}/drafts/{id}/again", AREA)
def draft_again(req):
    """Job: draft it again with Claude from the saved brief and settings.

    Body: {brief?, mode: "replace" | "new", replace_edits?: bool}. A placed
    draft always gets a new draft. A draft with hand edits is only replaced with
    replace_edits; otherwise 409 {"edited": [...]} before anything is asked of
    Claude. Nothing is sent to Canvas."""
    cid = req.params["cid"]
    did = req.params["id"]
    body = dict(req.body or {})
    app = req.app
    build = _build(app, cid)
    record = build.draft(did)
    if not record:
        raise HTTPError(404, "That draft no longer exists.")
    mode = "new" if (body.get("mode") == "new" or record.get("placed")) else "replace"
    replace_edits = bool(body.get("replace_edits"))
    edits = generate.hand_edited(record)
    if mode == "replace" and edits and not replace_edits:
        words = " and ".join("the text" if e == "html" else "the questions" for e in edits)
        raise HTTPError(409, f"You have changed {words} of this draft by hand. Nothing was replaced. "
                             "Keep yours and save Claude's as a new draft, or say that Claude's "
                             "version may replace yours.", edited=edits)
    brief = body.get("brief")
    if brief is not None and not isinstance(brief, str):
        raise HTTPError(400, "The brief has to be text.")
    label = _course_label(app, cid)

    def job(log):
        log(f"drafting '{record.get('title') or ''}' again", 0, 2)
        out = generate.redraft(app.cfg, build, did, brief=brief, mode=mode, replace_edits=replace_edits,
                               log=log, course_label=label)
        log("scanned and saved", 2, 2)
        new = out["draft"]
        if out["mode"] == "new":
            said = ("This draft is already in the course, so Claude's new version is saved as a new "
                    "draft. Nothing was sent to Canvas." if record.get("placed")
                    else "Claude's new version is saved as a new draft; yours is kept as it was.")
        else:
            said = ("Claude's new version replaced this draft." if not out["replaced_edits"]
                    else "Claude's new version replaced this draft, including your own changes.")
        return {"draft": new, "id": new["id"], "mode": out["mode"], "from": did, "said": said}
    return req.job("build.draft_again", job)


@route("GET", "/api/build/{cid}/drafts/{id}", AREA)
def draft_one(req):
    build = _build(req.app, req.params["cid"])
    record = build.draft(req.params["id"])
    if not record:
        raise HTTPError(404, "That draft no longer exists.")
    return {"draft": record}


@route("GET", "/api/build/{cid}/drafts/{id}/preview", AREA)
def draft_preview(req):
    build = _build(req.app, req.params["cid"])
    record = build.draft(req.params["id"])
    if not record:
        raise HTTPError(404, "That draft no longer exists.")
    return {"html": htmlclean.clean(record.get("html") or "", req.app.cfg.base_url),
            "title": record.get("title")}


@route("POST", "/api/build/{cid}/drafts/{id}/delete", AREA)
def draft_delete(req):
    build = _build(req.app, req.params["cid"])
    return {"deleted": build.delete_draft(req.params["id"])}


@route("POST", "/api/build/{cid}/scan", AREA)
def scan(req):
    body = req.body or {}
    probe = {"kind": body.get("kind") or "page", "html": body.get("html") or "",
             "quiz": body.get("quiz") or {}, "assignment": body.get("assignment") or {}}
    return {"findings": generate.scan(probe, _palette(req.app))}


# ------------------------------------------------------------------ place
@route("POST", "/api/build/{cid}/place", AREA)
def place(req):
    cid = req.params["cid"]
    body = dict(req.body or {})
    did = body.get("id")
    if not did:
        raise HTTPError(400, "Which draft? The id is missing.")
    app = req.app
    build = _build(app, cid)
    record = build.draft(did)
    if not record:
        raise HTTPError(404, "That draft no longer exists.")
    if record.get("placed"):
        raise HTTPError(409, f"This draft was already put in the course on "
                             f"{record['placed'].get('placed_at', '')[:10]}. To put in a second copy, use "
                             "Draft it again with Claude: that makes a new draft you can place.")
    failures = generate.hard_failures(record)
    if failures:
        raise HTTPError(409, "The draft still fails its checks and cannot be placed: " +
                        "; ".join(failures[:3]))
    module_id = body.get("module_id", record.get("module_id")) or None
    position = body.get("position", record.get("position"))
    publish = bool(body.get("publish", record.get("publish", False)))
    group = body.get("group", record.get("group")) or None
    module_name = body.get("module_name") or record.get("module") or ""
    token = req.confirm

    def job(log):
        client = app.content
        name = _course_name(app, cid, client)
        # Where it goes is read from the course first, so the question names
        # every new thing this creates: a module typed by hand that does not
        # exist yet, an assignment group that does not exist yet.
        target = placemod.resolve_target(client, cid, record, module_id, module_name, group)
        mname = target["module_name"]
        sentence = placemod.sentence(record, mname or None, position, publish, name, target)
        digest = hashlib.sha256((record.get("html") or "").encode("utf-8")).hexdigest()[:16]
        quiz_digest = hashlib.sha256(json.dumps((record.get("quiz") or {}).get("questions") or [],
                                                sort_keys=True).encode("utf-8")).hexdigest()[:16]
        app._gate("build.place",
                  {"course_id": str(cid), "draft": did, "module_id": target["module_id"],
                   "module_name": mname, "new_module": target["new_module"], "position": position,
                   "publish": publish, "group": target["group"], "new_group": target["new_group"],
                   "group_checked": target["group_checked"], "html": digest, "quiz": quiz_digest,
                   "title": record.get("title")},
                  sentence, token,
                  detail=_detail(_place_detail(record, target, publish)),
                  what="placing content in the course")
        result = placemod.place(client, app.cfg.base_url, cid, record, target["module_id"], position,
                                publish, target["group"], log, backup_dir=build.backups_dir,
                                module_name=mname if target["new_module"] else None)
        record["placed"] = result
        record["publish"] = publish
        record["module_id"] = result.get("module_id") or target["module_id"]
        record["module"] = mname or record.get("module")
        if target["group"]:
            record["group"] = target["group"]
        record["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        build.save_draft(record)
        past = placemod.past_tense(sentence)
        ledger.record(app.course_dir(cid), AREA, past, url=result.get("html_url"), count=1,
                      kind="place")
        if result.get("mismatches"):
            log("read back: " + "; ".join(result["mismatches"]))
        return {"placed": result, "draft_id": did, "sentence": past}
    return req.job("build.place", job)


def _place_detail(record: dict, target: dict, publish: bool) -> list[dict]:
    rows = [{"label": record.get("title") or "", "from": record.get("kind"), "to": publish_word(publish)}]
    if target.get("new_module"):
        rows.append({"label": target.get("module_name") or "", "from": "new module", "to": publish_word(publish)})
    if target.get("group") and target.get("new_group"):
        rows.append({"label": target["group"], "from": "new assignment group", "to": "created"})
    elif target.get("group") and not target.get("group_checked", True):
        rows.append({"label": target["group"], "from": "assignment group", "to": "could not be checked"})
    return rows


# --------------------------------------------------------------- manifest
# On screen the manifest is "the course plan file". The checks in manifest.py
# and the plan sentences in push_*.py are shared with the command line, so the
# words are changed here, on the way to the page.
_PLAIN = (
    ("Push the project manifest:", "Build from the course plan file:"),
    ("A pages manifest", "A course plan file of pages only"),
    ("the manifest's modules", "the modules in the course plan file"),
    ("in manifest order", "in the order the course plan file gives"),
    ("The manifest has nothing to push.", "The course plan file has nothing in it to send to Canvas."),
    ("replaces the syllabus body", "replaces the syllabus"),
    ("The manifest", "The course plan file"),
    ("the manifest", "the course plan file"),
    ("manifest", "course plan file"),
    ("nothing to push", "nothing to send"),
    ("pushed", "sent to Canvas"),
    ("does not match the slot title", "does not match the title the course plan file gives it"),
    ("slot", "place in the plan"),
)


def _plain(text):
    if not isinstance(text, str):
        return text
    for old, new in _PLAIN:
        text = text.replace(old, new)
    return text


def _plain_list(rows) -> list:
    return [_plain(r) for r in (rows or [])]


def _manifest_or_none(build):
    manifest = build.manifest()
    return manifest if isinstance(manifest, dict) and manifest else None


def _parse_upload(raw, what: str):
    if isinstance(raw, str):
        if not raw.strip():
            raise HTTPError(400, f"That file is empty, so it is not a {what}. Nothing was saved.")
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise HTTPError(400, f"That file could not be read as a {what}: it is not in the right "
                                 f"format (the problem is near line {exc.lineno}). Nothing was saved.") from None
    return raw


@route("GET", "/api/build/{cid}/manifest", AREA)
def manifest_get(req):
    build = _build(req.app, req.params["cid"])
    manifest = _manifest_or_none(build)
    if manifest is None:
        return {"manifest": None, "summary": None, "problems": [], "root": str(build.root),
                "path": str(build.manifest_path)}
    root = mf.resolve_root(manifest, build.root)
    return {"manifest": manifest, "summary": mf.summary(manifest),
            "problems": _plain_list(mf.validate(manifest, root)), "root": str(root),
            "path": str(build.manifest_path)}


@route("POST", "/api/build/{cid}/manifest", AREA)
def manifest_save(req):
    """Save a course plan file: {manifest: object or the file's text}. Saved
    even with problems, which come back as {problems: [...]} in plain words;
    it cannot be sent to Canvas until they are fixed."""
    build = _build(req.app, req.params["cid"])
    body = req.body or {}
    manifest = _parse_upload(body.get("manifest"), "course plan file")
    if not isinstance(manifest, dict) or not manifest:
        raise HTTPError(400, "That file is not a course plan file: it should describe one course "
                             "(its pages, assignments, quizzes and modules). Nothing was saved.")
    build.save_manifest(manifest)
    root = mf.resolve_root(manifest, build.root)
    return {"summary": mf.summary(manifest), "problems": _plain_list(mf.validate(manifest, root)),
            "root": str(root), "path": str(build.manifest_path)}


def _remove(build, path) -> bool:
    from . import paths as build_paths
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise HTTPError(500, f"The file could not be removed: {exc.strerror or exc}.") from None
    build_paths.notify(build.course_id)
    return True


@route("POST", "/api/build/{cid}/manifest/delete", AREA)
def manifest_delete(req):
    """Remove the saved course plan file from this computer (and, through the
    usual copy, from the Canvas files copy). Nothing in the course changes."""
    build = _build(req.app, req.params["cid"])
    return {"removed": _remove(build, build.manifest_path)}


@route("POST", "/api/build/{cid}/manifest/verify", AREA)
def manifest_verify(req):
    build = _build(req.app, req.params["cid"])
    manifest = (req.body or {}).get("manifest") or _manifest_or_none(build)
    if not isinstance(manifest, dict):
        raise HTTPError(400, "Choose a course plan file first.")
    root = mf.resolve_root(manifest, build.root)
    return verify_slots.verify(manifest, root, palette=_palette(req.app))


@route("POST", "/api/build/{cid}/manifest/push", AREA)
def manifest_push(req):
    cid = req.params["cid"]
    app = req.app
    build = _build(app, cid)
    body = dict(req.body or {})
    manifest = body.get("manifest") or _manifest_or_none(build)
    if not isinstance(manifest, dict):
        raise HTTPError(400, "Choose a course plan file first.")
    mode = body.get("mode") if body.get("mode") in ("pages", "project") else mf.detect_mode(manifest)
    publish = bool(body.get("publish", False))
    rebuild = bool(body.get("rebuild_modules", False))
    skip_modules = bool(body.get("skip_modules", False))
    do_apply = bool(body.get("apply", False))
    token = req.confirm
    root = mf.resolve_root(manifest, build.root)
    problems = _plain_list(mf.validate(manifest, root))
    if problems and do_apply:
        raise HTTPError(400, "The course plan file has problems: " + " ".join(problems[:3]))

    def job(log):
        client = app.content
        log("checking the course plan file", 0, 3)
        st = statemod.load(build)
        verify = verify_slots.verify(manifest, root, palette=_palette(app))
        log("reading the course", 1, 3)
        if mode == "pages":
            plan = push_pages.plan(client, cid, manifest, root, st, publish)
        else:
            plan = push_project.plan(client, cid, manifest, root, st, publish, skip_modules, rebuild)
        plan["problems"] = problems
        failing = [dict(r, problems=_plain_list(r.get("problems"))) for r in verify["rows"]
                   if r["state"] != "ok"][:40]
        plan["verify"] = {"ok": verify["ok"], "summary": _plain(verify["summary"]),
                          "failing": failing, "structural": _plain_list(verify["structural"])}
        plan["sentence"] = _plain(plan.get("sentence") or "")
        if isinstance(plan.get("gate"), dict) and plan["gate"].get("sentence"):
            plan["gate"]["sentence"] = _plain(plan["gate"]["sentence"])
        for r in plan.get("rows") or plan.get("pages") or []:
            if isinstance(r, dict) and r.get("reason"):
                r["reason"] = _plain(r["reason"])
        plan["course_name"] = _course_name(app, cid, client)
        log("plan ready", 3, 3)
        if not do_apply:
            return {"plan": plan, "applied": False}
        if not verify["ok"]:
            raise ValueError("The check found problems, so nothing was sent to Canvas: "
                             + _plain(verify["summary"]))
        if mode == "project" and (plan.get("gate") or {}).get("refused"):
            raise push_project.ModuleWipeRefused(plan["gate"]["sentence"])
        name = plan["course_name"]
        sentence = plan["sentence"].rstrip(".") + f" in {name}."
        rows = plan.get("pages") if mode == "pages" else plan.get("rows")
        detail = _detail([{"label": r.get("title") or r.get("key") or "", "from": r.get("action"),
                           "to": publish_word(publish)} for r in (rows or []) if r.get("action") != "skip"])
        app._gate("build.push",
                  {"course_id": str(cid), "mode": mode, "publish": publish, "rebuild_modules": rebuild,
                   "skip_modules": skip_modules, "keys": plan.get("keys") or []},
                  sentence, token, detail=detail, what="sending course content to Canvas")

        def save_state(s):
            statemod.save(build, s)
        if mode == "pages":
            result = push_pages.apply(client, cid, manifest, root, st, publish, log, on_state=save_state)
            ledger.record(app.course_dir(cid), AREA,
                          f"Sent the course plan file to Canvas: created {result['created']} and updated "
                          f"{result['updated']} {publish_word(publish)} page(s) in {name}.",
                          url=course_url(app.cfg.base_url, cid, "/modules"), count=result["count"], kind="push")
        else:
            result = push_project.apply(client, cid, manifest, root, st, publish, log, skip_modules,
                                        rebuild, on_state=save_state, backup_dir=build.backups_dir)
            ledger.record(app.course_dir(cid), AREA,
                          f"Built the course from the course plan file: {len(result['pages'])} page(s), "
                          f"{len(result['assignments'])} assignment(s), {len(result['discussions'])} "
                          f"discussion(s), {len(result['quizzes'])} quiz(zes), {len(result['modules'])} "
                          f"module(s), {publish_word(publish)}, in {name}.",
                          url=course_url(app.cfg.base_url, cid, "/modules"), count=result["count"], kind="push")
        statemod.save(build, st)
        summary = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "mode": mode,
                   "publish": publish, "count": result.get("count"),
                   "mismatches": result.get("mismatches") or []}
        build.save_last_push(summary)
        if result.get("mismatches"):
            log("read back: " + "; ".join(result["mismatches"][:6]))
        return {"plan": plan, "result": result, "applied": True,
                "review_url": course_url(app.cfg.base_url, cid, "/modules")}
    return req.job("build.push", job)


# ---------------------------------------------------------------- rubrics
@route("GET", "/api/build/{cid}/rubrics", AREA)
def rubrics_get(req):
    build = _build(req.app, req.params["cid"])
    entries = build.rubrics()
    return {"rubrics": entries if isinstance(entries, list) else [], "path": str(build.rubrics_path)}


def rubric_problems(entries) -> list[str]:
    """What is wrong with a rubric file, in plain words. Empty when it is fine."""
    if not isinstance(entries, list) or not entries:
        return ["The file has no rubrics in it."]
    out: list[str] = []
    for i, e in enumerate(entries, 1):
        if not isinstance(e, dict):
            out.append(f"Rubric {i} is not a rubric (it has no title, criteria or ratings).")
            continue
        name = str(e.get("title") or "").strip()
        label = f"'{name}'" if name else f"number {i}"
        if not name:
            out.append(f"Rubric {i} has no title.")
        if not str(e.get("assignment") or "").strip():
            out.append(f"Rubric {label} does not say which assignment it belongs to.")
        crit = e.get("criteria")
        if not isinstance(crit, list) or not crit:
            out.append(f"Rubric {label} has no criteria.")
            continue
        for j, c in enumerate(crit, 1):
            if not isinstance(c, dict):
                out.append(f"Rubric {label}: criterion {j} is not a criterion.")
                continue
            if not str(c.get("description") or "").strip():
                out.append(f"Rubric {label}: criterion {j} has no description.")
            try:
                float(c.get("points"))
            except (TypeError, ValueError):
                out.append(f"Rubric {label}: criterion {j} has points that are not a number.")
            ratings = c.get("ratings")
            if not isinstance(ratings, list) or not ratings:
                out.append(f"Rubric {label}: criterion {j} has no ratings.")
    return out[:20]


@route("POST", "/api/build/{cid}/rubrics", AREA)
def rubrics_save(req):
    """Save a rubric file: {rubrics: list, object or the file's text}. A file
    with problems is refused, with {problems: [...]} in plain words."""
    build = _build(req.app, req.params["cid"])
    entries = _parse_upload((req.body or {}).get("rubrics"), "rubric file")
    if isinstance(entries, dict):
        entries = entries.get("rubrics") or [entries]
    problems = rubric_problems(entries)
    if problems:
        raise HTTPError(400, "That rubric file has problems, so it was not saved: " + problems[0],
                        problems=problems)
    build.save_rubrics(entries)
    return {"count": len(entries), "problems": []}


@route("POST", "/api/build/{cid}/rubrics/delete", AREA)
def rubrics_delete(req):
    """Remove the saved rubric file. Rubrics already in the course stay."""
    build = _build(req.app, req.params["cid"])
    return {"removed": _remove(build, build.rubrics_path)}


@route("POST", "/api/build/{cid}/rubrics/push", AREA)
def rubrics_push(req):
    cid = req.params["cid"]
    app = req.app
    build = _build(app, cid)
    body = dict(req.body or {})
    entries = body.get("rubrics") or build.rubrics()
    if not isinstance(entries, list) or not entries:
        raise HTTPError(400, "Choose a rubric file first.")
    do_apply = bool(body.get("apply", False))
    token = req.confirm

    def job(log):
        client = app.content
        log("reading the course's assignments and rubrics", 0, 2)
        plan = rubricsmod.plan(client, cid, entries)
        plan["course_name"] = _course_name(app, cid, client)
        log("plan ready", 2, 2)
        if not do_apply:
            return {"plan": plan, "applied": False}
        if not plan["keys"]:
            raise ValueError("Every rubric was skipped, so there is nothing to send to Canvas: " +
                             "; ".join(w for r in plan["rows"] for w in r["warnings"][:1]))
        sentence = plan["sentence"].rstrip(".") + f" in {plan['course_name']}."
        # Bound to the definitions themselves, not their titles: a token minted
        # for one set of criteria must not spend on another with the same names.
        app._gate("build.rubrics",
                  {"course_id": str(cid), "titles": plan["keys"], "entries": entries},
                  sentence, token,
                  detail=_detail([{"label": r["title"], "from": r["action"], "to": r["assignment"]}
                                  for r in plan["rows"] if r["action"] != "skip"]),
                  what="adding rubrics to the course")
        result = rubricsmod.apply(client, cid, entries, log)
        ledger.record(app.course_dir(cid), AREA,
                      f"Put {result['count']} rubric(s) in the course and attached them to their "
                      f"assignments in {plan['course_name']}.",
                      url=course_url(app.cfg.base_url, cid, "/rubrics"), count=result["count"], kind="rubrics")
        return {"plan": plan, "result": result, "applied": True}
    return req.job("build.rubrics", job)


# --------------------------------------------------------- course lookups
@route("GET", "/api/build/{cid}/modules", AREA)
def modules(req):
    cid = req.params["cid"]
    rows = []
    for m in req.app.content.modules(cid, include_items=True):
        rows.append({"id": m.get("id"), "name": m.get("name"), "position": m.get("position"),
                     "published": m.get("published"),
                     "items": [{"id": it.get("id"), "title": it.get("title"), "type": it.get("type"),
                                "position": it.get("position"), "published": it.get("published")}
                               for it in (m.get("items") or [])],
                     "items_count": m.get("items_count", len(m.get("items") or []))})
    return {"modules": rows}


@route("GET", "/api/build/{cid}/groups", AREA)
def groups(req):
    cid = req.params["cid"]
    return {"groups": [{"id": g.get("id"), "name": g.get("name"), "weight": g.get("group_weight")}
                       for g in req.app.content.assignment_groups(cid)]}


# -------------------------------------------------------------------- hub
def hub_status(app, course_id) -> dict:
    """Local state only; the hub paints in milliseconds and never calls Canvas."""
    build = BuildDir(app.course_dir(course_id), course_id)
    drafts = build.drafts()
    placed = sum(1 for d in drafts if d.get("placed"))
    waiting = [d for d in drafts if not d.get("placed")]
    lines: list[str] = []
    if drafts:
        lines.append(f"{len(drafts)} draft{'s' if len(drafts) != 1 else ''}, {placed} placed")
    manifest = build.manifest()
    if manifest:
        s = mf.summary(manifest)
        bits = [f"{s['pages']} pages"]
        if s["assignments"]:
            bits.append(f"{s['assignments']} assignments")
        if s["quizzes"]:
            bits.append(f"{s['quizzes']} quizzes")
        lines.append(f"course plan file: {', '.join(bits)}")
    last = build.last_push()
    if last:
        lines.append(f"sent to Canvas {_ago(last.get('at'))}, {publish_word(bool(last.get('publish')))}"
                     + (", some things read back differently" if last.get("mismatches") else ""))
    from . import buildout
    course_build = buildout.load(build)
    if course_build:
        n = len(buildout.planned_items(course_build))
        in_canvas = len(course_build.get("sent") or {})
        lines.insert(0, f"whole-course build ({buildout.level(course_build.get('level'))['label'].lower()}): "
                        f"{n} piece{'s' if n != 1 else ''} planned, {in_canvas} in Canvas")
    if not lines:
        lines = ["Draft a page, assignment, discussion, quiz or study guide with Claude, or build a "
                 "whole new course from a skeleton up. Nothing reaches Canvas until you say so."]
    return {"lines": lines, "badge": len(waiting) or None, "needs": [],
            "actions": [{"label": "New draft", "href": f"#/c/{course_id}/build/new/page"},
                        {"label": "Build a whole course", "href": f"#/c/{course_id}/build/course"},
                        {"label": "Course plan file", "href": f"#/c/{course_id}/build/manifest"}]}
