"""The same build for the instructor's other sections.

An instructor often teaches two to four sections of one new course. The
designer builds it once in one section; this puts the same build in the
others, so each section's own "Build a whole course" opens with the course
ready to go, and then puts it in all of them behind one question.

    GET  /api/build/{cid}/course/copy             the other sections and where each stands
    POST /api/build/{cid}/course/copy/add         {link}  add a section by its Canvas link or id
    POST /api/build/{cid}/course/copy/remove      {course_id}  take an added section off the list
    POST /api/build/{cid}/course/copy/run         job {course_ids, replace: [ids]}  copy the build
    POST /api/build/{cid}/course/copy/send        job {course_ids, publish, apply, confirm}

Which sections: another course in the designer's list with the same course code
in the same term (courseforge.visit.sections.siblings), plus any the designer
added by pasting its Canvas link, checked against the connected Canvas and
against this course's code and term.

Copying writes this computer only. Each section gets its own plan (a copy of
this one), its own material and its own drafts with new ids; nothing in the
copy is "in Canvas" and nothing is marked placed. The section's course id,
section number and instructor come from that section in Canvas. The syllabus
and the Start Here page name the section and the instructor, so when those
differ from here they are left "not written yet" in the section.

A section with a build of its own that has written pieces is refused unless the
request says to replace it. A copy made earlier from this build is refreshed:
pieces that changed here are brought across; a piece changed by hand there is
kept. What was copied is written down in the section's build folder
(build/buildout/copy.json) so a later refresh can tell the two apart.

Putting it in several sections at once writes to Canvas: one confirmation that
names every course and what each gets (req.app._gate, with each section's own
send fingerprint in the payload), then each section is sent in turn with
buildout.send, whose own gate passes only for the fingerprint that was agreed.
Each section gets its own ledger entry with its own way back.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re

from .. import ledger
from ..routing import HTTPError, error_text, route
from . import buildout
from .common import course_url, quiet_log
from .paths import BuildDir

AREA = "build"
PREFIX = "/api/build/{cid}/course/copy"
COPY_FILE = "copy.json"          # in the section's build folder: what was copied from where
ADDED_FILE = "sections.json"     # in this course's build folder: sections added by link

# The pieces that name the section and the instructor. The syllabus quiz is
# one: it asks about that section's own syllabus (how to reach the instructor,
# office hours), so a copy of it would quiz one section on another's instructor.
OWN_ROLES = ("syllabus", "start", "syllabus-quiz")
# What in a plan's info belongs to one section, not to the course.
OWN_INFO = ("section", "instructor", "email")
# What in a plan belongs to one section's own Canvas course.
SECTION_KEYS = ("mode", "module_map", "cleared_at", "start_existing", "existing_at",
                "kept_syllabus", "use_existing")
# What changes without the build itself changing.
VOLATILE = ("version", "updated_at", "created_at", "sent", "sent_at", "items", "info",
            "course_id") + SECTION_KEYS


def _n(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _build(app, cid) -> BuildDir:
    return BuildDir(app.course_dir(cid), cid)


def _same(a, b) -> bool:
    return " ".join(str(a or "").split()).casefold() == " ".join(str(b or "").split()).casefold()


def _names(teachers) -> list[str]:
    out = []
    for t in teachers or []:
        name = (t.get("display_name") or t.get("name") or "") if isinstance(t, dict) else t
        name = " ".join(str(name or "").split())
        if name:
            out.append(name)
    return out


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------- fingerprints
def plan_fp(plan: dict | None) -> str:
    """The build's shape, without what belongs to one section or changes on its
    own. The weeks are taken whole, whatever keys they carry, less the tie to
    one section's own modules."""
    if not plan:
        return ""
    body = {k: v for k, v in plan.items() if k not in VOLATILE}
    for rows in ("weeks", "units"):                 # a unit course ties its modules the same way
        if isinstance(plan.get(rows), list):
            body[rows] = [{k: v for k, v in w.items() if k != "existing"} if isinstance(w, dict) else w
                          for w in plan[rows]]
    body["info"] = {k: v for k, v in (plan.get("info") or {}).items() if k not in OWN_INFO}
    return _digest(body)


def _piece_hashes(build: BuildDir, plan: dict) -> dict:
    out = {}
    for key, slot in (plan.get("items") or {}).items():
        did = (slot or {}).get("draft_id")
        d = build.draft(did) if did else None
        if d:
            out[key] = buildout.content_hash(d)
    return out


def source_fp(build: BuildDir, plan: dict | None) -> str:
    """This build as a whole: its shape and every written piece."""
    if not plan:
        return ""
    return _digest([plan_fp(plan), _piece_hashes(build, plan)])


def copy_record(build: BuildDir) -> dict | None:
    data = build.read_json(buildout.folder(build) / COPY_FILE)
    return data if isinstance(data, dict) and data.get("from") else None


# ------------------------------------------------------------ which sections
def _store_courses(app) -> list[dict]:
    try:
        return [c for c in (app.store.courses() or []) if isinstance(c, dict)]
    except Exception:  # noqa: BLE001
        return []


def _me(app, cid) -> dict:
    return next((c for c in _store_courses(app) if str(c.get("id")) == str(cid)), {}) or {}


def _code_term(app, cid) -> tuple[str, str]:
    """This course's code ("CPT 1113") and term ("fall 2026"), from the saved
    list, or from its plan when the list does not have it."""
    from ..visit import sections
    me = _me(app, cid)
    code, term = sections.course_key(me), sections.term_key(me)
    plan = buildout.load(_build(app, cid)) or {}
    info = plan.get("info") or {}
    code = code or sections.code_key(info.get("code")) or sections.code_key(info.get("title"))
    term = term or " ".join(str(info.get("term") or "").split()).lower()
    return code, term


def _term_names(*rows) -> tuple[set, set]:
    """(registrar codes, names) a term goes by across these rows. The saved
    course list says "202630" where Canvas's own answer says "Fall 2026", so
    the two are only ever compared like for like."""
    codes, names = set(), set()
    for row in rows:
        for field in ("term_code", "term_label", "term"):
            val = " ".join(str((row or {}).get(field) or "").split()).lower()
            if val:
                (codes if val.isdigit() else names).add(val)
    return codes, names


def same_term(mine: tuple[set, set], theirs: tuple[set, set]) -> bool:
    """False only when both sides name the term the same way and disagree."""
    (my_codes, my_names), (their_codes, their_names) = mine, theirs
    if my_names and their_names:
        return bool(my_names & their_names)
    if my_codes and their_codes:
        return bool(my_codes & their_codes)
    return True                                    # nothing comparable: do not refuse on a guess


def added(app, cid) -> list[dict]:
    rows = _build(app, cid).read_json(buildout.folder(_build(app, cid)) / ADDED_FILE, []) or []
    return [r for r in rows if isinstance(r, dict) and r.get("id")]


def _save_added(app, cid, rows: list[dict]) -> None:
    build = _build(app, cid)
    build.write_json(buildout.folder(build) / ADDED_FILE, rows[:20])


def candidates(app, cid) -> list[dict]:
    """The other sections: {id, name, section, teachers, added}."""
    from ..visit import sections
    out: dict[str, dict] = {}
    try:
        sibs = sections.siblings(app, cid)
    except Exception:  # noqa: BLE001
        sibs = []
    for c in sibs:
        out[str(c.get("id"))] = {"id": str(c.get("id")), "name": sections._label(c),
                                 "section": buildout.section_of(c), "teachers": _names(c.get("teachers")),
                                 "added": False}
    for r in added(app, cid):
        sid = str(r["id"])
        if sid != str(cid) and sid not in out:
            out[sid] = {"id": sid, "name": r.get("name") or f"course {sid}", "section": r.get("section") or "",
                        "teachers": _names(r.get("teachers")), "added": True}
    return list(out.values())


def add_section(app, cid, link: str) -> dict:
    """Add a section by its Canvas link or id. Reads that course in Canvas (its
    name, code, term and who teaches it); changes nothing there."""
    from ..hub.routes import course_from_link
    from ..visit import sections
    text = str(link or "").strip()
    found = course_from_link(app, text)
    if found and found.get("error"):
        raise ValueError(found["error"])
    sid = (found or {}).get("id") or (text if text.isdigit() else "")
    if not sid:
        raise ValueError("Paste the section's link from the browser's address bar while it is open in "
                         "Canvas (it has /courses/ and a number in it), or type that number.")
    if str(sid) == str(cid):
        raise ValueError("That is this course. Paste the link of one of the other sections.")
    try:
        got = buildout.canvas_facts(app, sid)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Canvas did not open that course ({error_text(exc)}). Check the link, and that "
                         "your account can open the course.") from None
    f = got["facts"]
    code, term = _code_term(app, cid)
    theirs_code = sections.code_key(f.get("code")) or sections.code_key(f.get("name"))
    name = f.get("name") or f"course {sid}"
    if code and theirs_code and theirs_code != code:
        raise ValueError(f"{name} is {theirs_code}, not another section of {code}. Nothing was added.")
    mine = _term_names(_me(app, cid), (buildout.load(_build(app, cid)) or {}).get("info") or {})
    if not same_term(mine, _term_names(f)):
        raise ValueError(f"{name} is in {f.get('term')}, not the same term as this course. "
                         "Only sections in the same term are offered.")
    row = {"id": str(sid), "name": name, "section": f.get("section") or "",
           "teachers": list(got.get("teachers") or []), "code": theirs_code, "term": f.get("term") or "",
           "added_at": buildout.now_iso()}
    rows = [r for r in added(app, cid) if str(r.get("id")) != str(sid)]
    rows.insert(0, row)
    _save_added(app, cid, rows)
    try:                                   # so it can be opened from the course list too
        from ..hub.routes import remember_found
        remember_found(app, {"id": row["id"], "name": name, "code": f.get("code") or "",
                             "title": f.get("title") or "", "term": row["term"], "term_label": row["term"],
                             "teachers": row["teachers"]})
    except Exception:  # noqa: BLE001 -- the list here is enough
        pass
    return row


def remove_section(app, cid, sid) -> None:
    _save_added(app, cid, [r for r in added(app, cid) if str(r.get("id")) != str(sid)])


# ------------------------------------------------------- where each stands
def section_state(app, cid, sid, src_fp: str | None = None) -> dict:
    """Where one section stands: no build yet, a copy of this build (and
    whether this build has changed since), or a build of its own. Reads this
    computer only."""
    build = _build(app, sid)
    plan = buildout.load(build)
    if not plan:
        return {"state": "none", "text": "No build yet"}
    drafts = {d["id"]: d for d in build.drafts()}
    written = [k for k, s in (plan.get("items") or {}).items() if (s or {}).get("draft_id") in drafts]
    rec = copy_record(build)
    if rec and str(rec.get("from")) == str(cid):
        if src_fp is None:
            src_fp = source_fp(_build(app, cid), buildout.load(_build(app, cid)))
        behind = bool(src_fp) and src_fp != rec.get("src_fp")
        edited = sum(1 for k, p in (rec.get("pieces") or {}).items()
                     if ((plan.get("items") or {}).get(k) or {}).get("draft_id") == p.get("draft_id")
                     and p.get("draft_id") in drafts and buildout.content_hash(drafts[p["draft_id"]]) != p.get("hash"))
        sent = sum(1 for v in (plan.get("sent") or {}).values() if (v or {}).get("hash"))
        to_write = 0
        try:
            to_write = int(buildout.status(app, sid).get("to_write") or 0)
        except Exception:  # noqa: BLE001
            pass
        bits = ["A copy of this build"]
        bits.append("this build has changed since it was copied" if behind else "up to date with this build")
        if edited:
            bits.append(f"{_n(edited, 'piece')} changed by hand there")
        if to_write:
            bits.append(f"{_n(to_write, 'piece')} to write there")
        if sent:
            bits.append(f"{_n(sent, 'piece')} already in its Canvas course")
        return {"state": "copy", "text": "; ".join(bits[:1]) + ": " + "; ".join(bits[1:]),
                "behind": behind, "edited_here": edited, "to_write": to_write, "in_canvas": sent,
                "copied_at": rec.get("at"), "written": len(written)}
    text = ("A build of its own, with " + _n(len(written), "written piece") if written
            else "A build of its own, set up but with nothing written yet")
    if rec and str(rec.get("from")) != str(cid):
        text += f" (copied from {rec.get('from_name') or 'another section'})"
    return {"state": "own", "text": text, "written": len(written)}


def state(app, cid) -> dict:
    """The other sections and where each stands. This computer only."""
    build = _build(app, cid)
    plan = buildout.load(build)
    fp = source_fp(build, plan)
    code, term = _code_term(app, cid)
    rows = []
    for c in candidates(app, cid):
        st = section_state(app, cid, c["id"], fp)
        rows.append({"course_id": c["id"], "name": c["name"], "section": c["section"],
                     "teachers": c["teachers"], "added": c["added"], **st,
                     "can_replace": st["state"] == "own" and st.get("written", 0) > 0,
                     "href": f"#/c/{c['id']}/build/course"})
    rec = copy_record(build)
    written = len(_piece_hashes(build, plan)) if plan else 0
    # The term as a person says it ("Fall 2026"), not the registrar's code for it.
    said = str((buildout.load(_build(app, cid)) or {}).get("info", {}).get("term") or "") \
        or str(buildout.course_info(app, cid).get("term") or "")
    return {"course_id": str(cid), "code": code.upper() if code else "",
            "term": said or (term.title() if term else ""),
            "has_plan": bool(plan), "written": written, "sections": rows,
            "copied_from": {"course_id": str(rec["from"]), "name": rec.get("from_name") or "",
                            "href": f"#/c/{rec['from']}/build/course"} if rec else None}


# ------------------------------------------------------------------ copying
def _new_draft(dst: BuildDir, src_draft: dict, cid) -> dict:
    d = copy.deepcopy(src_draft)
    did = buildout_new_id()
    while dst.draft(did):
        did = buildout_new_id()
    now = buildout.now_iso()
    d.update(id=did, placed=None, created_at=now, updated_at=now, module_id=None, position=None)
    d["copied_from"] = {"course_id": str(cid), "draft_id": src_draft.get("id"), "at": now}
    dst.save_draft(d)
    return d


def buildout_new_id() -> str:
    from . import generate
    return generate.new_id()


def _copy_material(src: BuildDir, dst: BuildDir, src_plan: dict, have: list[dict] | None,
                   src_name: str) -> list[dict]:
    """The material rows for the section, with their text copied beside its
    plan. Starting fresh or building on old work, what was read from this
    course is carried as one more piece of material."""
    rows = [dict(m) for m in have] if have is not None else []
    known = {m.get("id") for m in rows}
    sdir, ddir = buildout.folder(src) / "material", buildout.folder(dst) / "material"
    ddir.mkdir(parents=True, exist_ok=True)
    for m in src_plan.get("material") or []:
        mid = re.sub(r"[^a-f0-9]", "", str(m.get("id") or ""))[:10]
        if not mid:
            continue
        path = sdir / f"{mid}.txt"
        if not path.is_file():
            continue
        target = ddir / f"{mid}.txt"
        if not target.is_file():
            target.write_bytes(path.read_bytes())
        if mid not in known:
            rows.append(dict(m))
            known.add(mid)
    if src_plan.get("mode") in ("build_on", "fresh") and src_plan.get("use_existing", True):
        from . import existing as existingmod
        texts = existingmod.texts(src)
        if texts:
            mid = hashlib.sha1(f"existing-{src.course_id}".encode("utf-8")).hexdigest()[:10]
            body = "\n\n".join(f"## {name}\n{text}" for name, text in texts)[:buildout.MAX_TEXT]
            (ddir / f"{mid}.txt").write_text(body, encoding="utf-8")
            rows = [m for m in rows if m.get("id") != mid]
            rows.append({"id": mid, "name": f"What was already in {src_name}"[:120], "chars": len(body),
                         "words": len(body.split()), "added_at": buildout.now_iso()})
    return rows


def _fresh_plan(src_plan: dict, sid, facts: dict) -> dict:
    """This build as a new plan for one section: the same course, nothing of
    this section's own Canvas course carried across."""
    p = copy.deepcopy(src_plan)
    kept_syllabus = p.pop("kept_syllabus", False)
    for key in ("start_existing", "existing_at", "cleared_at", "sent_at"):
        p.pop(key, None)
    for rows in ("weeks", "units"):
        for w in (p.get(rows) if isinstance(p.get(rows), list) else []):
            if isinstance(w, dict):
                w.pop("existing", None)        # a module of this course is not one of theirs
                w.pop("adopt_id", None)
    if kept_syllabus and "syllabus" not in (p.get("chosen") or {}):
        p.setdefault("options", {})["syllabus"] = True
    p.update(course_id=str(sid), mode="new", module_map={}, sent={}, items={},
             created_at=buildout.now_iso())
    return p


def _own_info(info: dict, facts: dict, keep_email_from: dict | None) -> dict:
    out = dict(info or {})
    out["section"] = str(facts.get("section") or "")[:40]
    instructor = str(facts.get("instructor") or "")[:120]
    if not _same(instructor, out.get("instructor")):
        out["email"] = ""                         # someone else's address
    out["instructor"] = instructor
    if keep_email_from and _same(keep_email_from.get("instructor"), instructor):
        out["email"] = keep_email_from.get("email") or out.get("email") or ""
    return out


def copy_to(app, cid, sid, facts: dict, name: str, replace: bool = False) -> dict:
    """Copy this course's build into one section's build folder. Writes this
    computer only. Returns one row for the page: {course_id, name, outcome,
    sentence, copied, updated, kept, left, replaced}."""
    src, dst = _build(app, cid), _build(app, sid)
    src_plan = buildout.load(src)
    if not src_plan:
        raise ValueError("Set this course up first: there is no build here to copy.")
    src_info = src_plan.get("info") or {}
    me = _me(app, cid)
    src_name = (me.get("name") or " ".join(x for x in (src_info.get("code"), src_info.get("section") and
                                                       f"section {src_info['section']}") if x)
                or "the first section")
    row = {"course_id": str(sid), "name": name, "outcome": "", "sentence": "", "copied": [], "updated": [],
           "kept": [], "left": [], "replaced": [], "href": f"#/c/{sid}/build/course"}
    differs = not (_same(facts.get("section"), src_info.get("section"))
                   and _same(facts.get("instructor"), src_info.get("instructor")))
    with buildout._lock(dst):
        dst_plan = buildout.load(dst)
        rec = copy_record(dst)
        drafts = {d["id"]: d for d in dst.drafts()}
        refresh = bool(dst_plan and rec and str(rec.get("from")) == str(cid))
        if dst_plan and not refresh:
            written = [((dst_plan.get("items") or {}).get(k) or {}).get("draft_id") for k in (dst_plan.get("items") or {})]
            written = [drafts[d] for d in written if d in drafts]
            if written and not replace:
                row.update(outcome="refused", sentence=(
                    f"{name} already has a build of its own with {_n(len(written), 'written piece')}. "
                    "Nothing was copied there. Tick “Replace its own build” to put this build in its place."))
                return row
            # Replaced, as asked: its drafts go, unless one is the record of what is in Canvas.
            for d in written:
                row["replaced"].append(d.get("title") or "Untitled")
                if not d.get("placed"):
                    dst.delete_draft(d["id"])
            for m in dst_plan.get("material") or []:
                path = buildout.folder(dst) / "material" / f"{re.sub(r'[^a-f0-9]', '', str(m.get('id') or ''))[:10]}.txt"
                if path.is_file() and not any(m.get("id") == s.get("id") for s in src_plan.get("material") or []):
                    path.unlink()
            dst_plan = None
            drafts = {d["id"]: d for d in dst.drafts()}

        keep_plan = refresh and plan_fp(dst_plan) != rec.get("plan_fp")
        if keep_plan:
            plan = dst_plan                       # its outline was changed there: it stays
            plan["material"] = _copy_material(src, dst, src_plan, plan.get("material") or [], src_name)
        else:
            plan = _fresh_plan(src_plan, sid, facts)
            plan["material"] = _copy_material(src, dst, src_plan, [], src_name)
            if refresh:
                for key in SECTION_KEYS:          # its own Canvas course stays its own
                    if key in dst_plan:
                        plan[key] = copy.deepcopy(dst_plan[key])
                for key in ("sent", "sent_at", "created_at"):
                    if key in dst_plan:
                        plan[key] = copy.deepcopy(dst_plan[key])
                if plan.get("mode") not in (None, "new"):
                    from . import existing as existingmod
                    record = existingmod.load(dst)
                    if record:
                        existingmod.apply_to_plan(plan, record)
        plan["info"] = _own_info(plan.get("info") if keep_plan else src_info, facts,
                                 (dst_plan or {}).get("info") if refresh else None)
        # How a section meets is its own. An online section does not take the
        # college's breaks and an in-person one does, so the weeks laid out here
        # may be wrong for it. Its dates are never changed behind the designer's
        # back: the copy says so, and the term is laid out again there.
        theirs = str(facts.get("format") or "").strip()
        if theirs:
            plan["info"]["format"] = theirs
            follows = bool(plan.get("follow_breaks", True))
            if buildout.default_follow_breaks(theirs) != follows:
                row["calendar"] = (
                    f" Check its calendar: this section meets {buildout.format_words(theirs)}, and this build is "
                    f"laid out {'with' if follows else 'without'} the college's breaks. Open its build and, on "
                    f"Set up, {'untick' if follows else 'tick'} Follow the college's breaks and lay the term out "
                    "again before putting it in.")

        items = copy.deepcopy((dst_plan or {}).get("items") or {}) if refresh else {}
        pieces = dict((rec or {}).get("pieces") or {}) if refresh else {}
        for key, slot in (src_plan.get("items") or {}).items():
            did = (slot or {}).get("draft_id")
            d = src.draft(did) if did else None
            if not d:
                continue
            role = (d.get("buildout") or {}).get("role")
            title = d.get("title") or key
            cur_id = (items.get(key) or {}).get("draft_id")
            cur = drafts.get(cur_id) if cur_id else None
            prev = pieces.get(key) or {}
            ours = bool(cur and prev.get("draft_id") == cur_id
                        and buildout.content_hash(cur) == prev.get("hash"))
            if role in OWN_ROLES and differs:
                if cur and ours:                  # an earlier copy that is no longer right for it
                    dst.delete_draft(cur_id)
                    items.pop(key, None)
                    pieces.pop(key, None)
                elif cur:
                    row["kept"].append(title)
                    continue
                row["left"].append(title)
                continue
            if cur and not ours:
                row["kept"].append(title)         # written or changed by hand there
                continue
            src_hash = buildout.content_hash(d)
            if cur and prev.get("src_hash") == src_hash:
                continue                          # the same as here already
            made = _new_draft(dst, d, cid)
            if cur:
                dst.delete_draft(cur_id)
                row["updated"].append(title)
            else:
                row["copied"].append(title)
            items[key] = {"draft_id": made["id"], "written_at": buildout.now_iso(), "error": ""}
            pieces[key] = {"draft_id": made["id"], "hash": buildout.content_hash(made),
                           "src_draft_id": d.get("id"), "src_hash": src_hash}
        plan["items"] = items
        buildout.save(dst, plan)
        dst.write_json(buildout.folder(dst) / COPY_FILE, {
            "from": str(cid), "from_name": src_name, "at": buildout.now_iso(),
            "src_fp": source_fp(src, src_plan), "plan_fp": plan_fp(plan), "pieces": pieces,
            "left": row["left"], "section": plan["info"].get("section") or "",
            "instructor": plan["info"].get("instructor") or "", "outline_kept": keep_plan})

    who = ", ".join(x for x in (f"section {facts['section']}" if facts.get("section") else "",
                                facts.get("instructor") or "no instructor in Canvas yet") if x)
    left = (f" {' and '.join(row['left'])} {'was' if len(row['left']) == 1 else 'were'} left to write for "
            f"this section ({who}), because {'it names' if len(row['left']) == 1 else 'they name'} the section "
            "and the instructor: open its build and write "
            f"{'it' if len(row['left']) == 1 else 'them'} on the Write step." if row["left"] else "")
    kept = (f" {_n(len(row['kept']), 'piece')} changed by hand there {'was' if len(row['kept']) == 1 else 'were'} "
            f"kept as {'it is' if len(row['kept']) == 1 else 'they are'}: " + ", ".join(row["kept"][:6]) + "."
            if row["kept"] else "")
    outline = " Its outline was changed there, so it was kept; only the pieces were brought across." \
        if keep_plan else ""
    left += row.get("calendar") or ""               # said in every outcome, last
    if refresh:
        if row["updated"] or row["copied"]:
            row["outcome"] = "refreshed"
            row["sentence"] = (f"Brought {name} up to date: "
                               + _n(len(row["updated"]) + len(row["copied"]), "piece")
                               + " that changed here " + ("was" if len(row["updated"]) + len(row["copied"]) == 1 else "were")
                               + " brought across." + outline + kept + left)
        else:
            row["outcome"] = "up_to_date"
            row["sentence"] = f"{name} already has the latest of every piece." + outline + kept + left
    else:
        row["outcome"] = "replaced" if row["replaced"] else "copied"
        head = (f"Replaced the build that was in {name} ({_n(len(row['replaced']), 'written piece')}: "
                + ", ".join(row["replaced"][:6]) + ("…" if len(row["replaced"]) > 6 else "")
                + ") with this one: " if row["replaced"] else f"Copied to {name}: ")
        row["sentence"] = (head + f"the plan, the outline, the material and {_n(len(row['copied']), 'written piece')}."
                           + left)
    return row


def copy_many(app, cid, ids: list[str], replace: set[str], names: dict, log=None) -> dict:
    log = quiet_log(log)
    rows = []
    total = len(ids)
    for i, sid in enumerate(ids, 1):
        name = names.get(sid) or f"course {sid}"
        log(f"{name}: reading who teaches it in Canvas", i - 1, total)
        try:
            facts = buildout.canvas_facts(app, sid)["facts"]
            name = facts.get("name") or name
        except Exception as exc:  # noqa: BLE001 -- name it and carry on
            rows.append({"course_id": sid, "name": name, "outcome": "failed", "href": f"#/c/{sid}/build/course",
                         "sentence": f"Canvas did not answer for {name} ({error_text(exc)}), so its section "
                                     "number and instructor are not known. Nothing was copied there."})
            continue
        try:
            rows.append(copy_to(app, cid, sid, facts, name, replace=sid in replace))
        except ValueError:
            raise
        except Exception as exc:  # noqa: BLE001
            rows.append({"course_id": sid, "name": name, "outcome": "failed", "href": f"#/c/{sid}/build/course",
                         "sentence": f"{name}: the copy did not finish ({error_text(exc)})."})
        log(f"{name}: {rows[-1]['outcome'].replace('_', ' ')}", i, total)
    done = [r for r in rows if r["outcome"] in ("copied", "refreshed", "replaced", "up_to_date")]
    return {"courses": rows, "changed_canvas": False,
            "sentence": (f"Copied this build to {_n(len(done), 'section')} on this computer. Nothing in Canvas "
                         "has changed." if done else "Nothing was copied. Nothing in Canvas has changed.")}


# ------------------------------------------------- several sections at once
def _same_fp(a, b) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def check_many(app, cid, ids: list[str], names: dict, publish: bool, log=None) -> list[dict]:
    """What putting the build in each section would do. Reads Canvas; changes
    nothing. A section that holds no copy, that starts fresh with old work
    still to clear, or where nothing would change, is left out and named."""
    log = quiet_log(log)
    rows = []
    for i, sid in enumerate(ids, 1):
        name = names.get(sid) or f"course {sid}"
        log(f"{name}: reading the course", i - 1, len(ids))
        rec = copy_record(_build(app, sid))
        row = {"course_id": sid, "name": name, "href": f"#/c/{sid}/build/course", "left_out": "",
               "plan": None, "error": ""}
        if not buildout.load(_build(app, sid)) or not rec or str(rec.get("from")) != str(cid):
            row["left_out"] = "it holds no copy of this build yet: copy it there first"
            rows.append(row)
            continue
        try:
            p = buildout.send_plan(app, sid, publish=publish)
        except Exception as exc:  # noqa: BLE001
            row["error"] = error_text(exc)
            row["left_out"] = f"Canvas did not answer ({row['error']})"
            rows.append(row)
            continue
        row["name"] = p.get("course_name") or name
        row["plan"] = p
        if p.get("must_clear"):
            row["left_out"] = ("it was set to start fresh and still has the old work in it; clear that out on "
                               "its own last step first")
        elif p.get("nothing") and not any(m.get("action") in ("create", "rename") for m in p.get("modules") or []):
            row["left_out"] = "nothing would change there"
        rows.append(row)
    return rows


def _summary(rows: list[dict]) -> dict:
    """What the page shows for a check: per section, its sentence or why it is left out."""
    out = []
    for r in rows:
        p = r.get("plan") or {}
        out.append({"course_id": r["course_id"], "name": r["name"], "href": r["href"],
                    "left_out": r["left_out"], "sentence": p.get("sentence") or "",
                    "counts": p.get("counts") or {}, "new_modules": p.get("new_modules") or 0})
    return out


def send_many(app, cid, ids: list[str], names: dict, publish: bool, token, log=None) -> dict:
    """Put the copied build in each section. One question names every course
    and what each gets; then each is sent in turn with buildout.send. A section
    that fails is named and the others still go."""
    log = quiet_log(log)
    rows = check_many(app, cid, ids, names, publish, log)
    going = [r for r in rows if not r["left_out"]]
    left = [r for r in rows if r["left_out"]]
    if not going:
        return {"applied": False, "nothing": True, "courses": [
            {**_summary([r])[0], "outcome": "left_out", "why": r["left_out"]} for r in rows],
            "sentence": "Nothing was put in any section: " + "; ".join(
                f"{r['name']}: {r['left_out']}" for r in left) + "."}
    pub = "published" if publish else "unpublished"
    sentence = (f"Put this build in {_n(len(going), 'section')}, each created {pub}. "
                + " ".join(r["plan"]["sentence"] for r in going))
    if left:
        sentence += " Left out: " + "; ".join(f"{r['name']} ({r['left_out']})" for r in left) + "."
    detail = []
    for r in going:
        p = r["plan"]
        detail.append({"label": r["name"], "from": "course", "to": "; ".join(
            x for x in (_n(p.get("new_modules") or 0, "new module") if p.get("new_modules") else "",
                        _n(p["counts"].get("create", 0), "item") + " created" if p["counts"].get("create") else "",
                        _n(p["counts"].get("replace", 0), "item") + " replaced" if p["counts"].get("replace") else "")
            if x) or "modules renamed"})
    for r in going:
        for x in r["plan"]["rows"]:
            if x["action"] != "skip":
                detail.append({"label": x["title"], "from": f"{r['name']}: {x['what']}",
                               "to": x["action"] + (f", {pub}" if x["action"] == "create" else "")})
    payload = {"source": str(cid), "publish": bool(publish),
               "courses": [r["plan"]["fingerprint"] for r in going],
               "left_out": sorted(r["course_id"] for r in left)}
    app._gate("build.course.copy.send", payload, sentence, token, detail=json.dumps(detail[:60]),
              what="putting the build in the instructor's other sections")

    # Agreed. Each section's own gate passes only for exactly what was agreed for it.
    agreed = {str(fp.get("course_id")): fp for fp in payload["courses"]}
    out = []
    for i, r in enumerate(going, 1):
        sid, name = r["course_id"], r["name"]
        log(f"{name}: putting the build in", i - 1, len(going))

        def gate(fp, _sentence, _detail, sid=sid, name=name):
            if sid not in agreed or not _same_fp(fp, agreed[sid]):
                raise ValueError(f"What would go into {name} changed after you were asked, so nothing was put "
                                 "there. Check again and confirm.")
        res = {"course_id": sid, "name": name, "href": r["href"], "outcome": "", "why": "", "sentence": "",
               "review_url": course_url(app.cfg.base_url, sid, "/modules")}
        try:
            got = buildout.send(app, sid, gate, log, publish=publish)
        except buildout.PartialSend as exc:
            ledger.record(app.course_dir(sid), AREA, exc.sentence,
                          url=course_url(app.cfg.base_url, sid, "/modules"), count=exc.made,
                          kind="buildout.partial")
            res.update(outcome="partial", why=str(exc), sentence=exc.sentence)
            out.append(res)
            continue
        except Exception as exc:  # noqa: BLE001 -- one section failing must not stop the rest
            # A refusal (ValueError, a gate that did not pass) comes before any
            # write. Anything else may have come after some: do not say "nothing".
            refused = isinstance(exc, (ValueError, PermissionError))
            res.update(outcome="failed", why=error_text(exc) if not isinstance(exc, ValueError) else str(exc),
                       sentence=(f"Nothing was put in {name}." if refused else
                                 f"It did not finish in {name}, and some of it may be in the course. "
                                 "Open its modules in Canvas to see, then put it in again; nothing is created twice."))
            out.append(res)
            continue
        if not got.get("applied"):
            res.update(outcome="left_out", why="nothing would change there", sentence=f"Nothing new for {name}.")
            out.append(res)
            continue
        ledger.record(app.course_dir(sid), AREA, got["sentence"],
                      url=course_url(app.cfg.base_url, sid, "/modules"),
                      count=got["result"]["count"] + got["result"]["modules_created"], kind="buildout",
                      undo={"route": f"/build/{sid}/course/unsend",
                            "body": {"send": got["send_id"], "apply": True}})
        res.update(outcome="sent", sentence=got["sentence"])
        out.append(res)
        log(f"{name}: done", i, len(going))
    out += [{"course_id": r["course_id"], "name": r["name"], "href": r["href"], "outcome": "left_out",
             "why": r["left_out"], "sentence": f"{r['name']} was left out: {r['left_out']}.", "review_url": ""}
            for r in left]
    sent = [x for x in out if x["outcome"] == "sent"]
    bad = [x for x in out if x["outcome"] in ("failed", "partial")]
    return {"applied": bool(sent), "courses": out,
            "sentence": (f"Put the build in {_n(len(sent), 'section')}"
                         + (f"; {_n(len(bad), 'section')} did not go in fully: "
                            + "; ".join(f"{x['name']} ({x['why']})" for x in bad) if bad else "")
                         + ".")}


# ------------------------------------------------------------------- routes
def _ids(req, key: str = "course_ids") -> list[str]:
    ids = (req.body or {}).get(key) or []
    if not isinstance(ids, list):
        ids = [ids]
    return [str(x).strip() for x in ids if str(x).strip()]


def _allowed(req, ids: list[str]) -> dict:
    """{id: name} for the ticked sections, refusing any that is not one."""
    cid = req.params["cid"]
    known = {c["id"]: c["name"] for c in candidates(req.app, cid)}
    if not ids:
        raise HTTPError(400, "Tick at least one other section first.")
    if any(i not in known for i in ids):
        raise HTTPError(400, "That course is not another section of this one. Reload the page.")
    return {i: known[i] for i in ids}


@route("GET", PREFIX, AREA)
def copy_state(req):
    return state(req.app, req.params["cid"])


@route("POST", PREFIX + "/add", AREA)
def copy_add(req):
    cid = req.params["cid"]
    try:
        row = add_section(req.app, cid, (req.body or {}).get("link") or "")
    except ValueError as exc:
        raise HTTPError(400, str(exc)) from None
    return {"added": row, "state": state(req.app, cid)}


@route("POST", PREFIX + "/remove", AREA)
def copy_remove(req):
    cid = req.params["cid"]
    remove_section(req.app, cid, str((req.body or {}).get("course_id") or ""))
    return state(req.app, cid)


@route("POST", PREFIX + "/run", AREA)
def copy_run(req):
    """Copy this build into each ticked section. This computer only: no gate."""
    cid = req.params["cid"]
    app = req.app
    if not buildout.load(_build(app, cid)):
        raise HTTPError(400, "Set this course up first: there is no build here to copy.")
    names = _allowed(req, _ids(req))
    replace = set(_ids(req, "replace"))

    def job(log):
        from ..courseops.common import Refused
        try:
            out = copy_many(app, cid, list(names), replace, names, log)
        except ValueError as exc:
            raise Refused(str(exc)) from None
        out["state"] = state(app, cid)
        return out
    return req.job("build.course.copy", job)


@route("POST", PREFIX + "/send", AREA)
def copy_send(req):
    """Without apply, what would happen in each section. With apply, one
    confirmation for all of them, then each is sent and recorded."""
    cid = req.params["cid"]
    app = req.app
    body = req.body or {}
    names = _allowed(req, _ids(req))
    publish = bool(body.get("publish"))
    do_apply = bool(body.get("apply"))
    token = req.confirm

    def job(log):
        if not do_apply:
            rows = check_many(app, cid, list(names), names, publish, log)
            return {"applied": False, "courses": _summary(rows)}
        out = send_many(app, cid, list(names), names, publish, token, log)
        out["state"] = state(app, cid)
        return out
    return req.job("build.course.copy.send", job)


__all__ = ["state", "section_state", "candidates", "add_section", "copy_to", "copy_many",
           "check_many", "send_many", "plan_fp", "source_fp"]
