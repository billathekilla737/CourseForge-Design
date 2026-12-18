"""Other sections: do the work once when an instructor teaches several sections.

An instructor often has three or four sections of one course, built from the
same master and holding the same files. The answers gathered in one (what a
picture shows, what a slide is called, whether a bold line is a heading)
should not be asked again in the others.

    GET  /api/visit/{cid}/sections         the other sections and how many of
                                           their files are the same file as here
    POST /api/visit/{cid}/sections/carry   {course_ids}   (job) copy this
                                           course's answers onto the same files there

A sibling is another course in the designer's list with the same course code
and the same term; never a course from another term. "The same file" means
identical bytes, by a SHA-256 of the downloaded original, kept beside the file
so it is worked out once. A file not downloaded yet is only "probably the
same" (same name and size), and nothing is carried to it.

Carrying writes only to this computer, never to Canvas, so it needs no
confirmation. It never replaces an answer a person gave in the other section;
it fills what is empty, or what Claude wrote there, and says what it left
alone and why. Uploading stays where it is: the cross-course pages put fixed
files in Canvas for several courses behind one confirmation.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from ..docs import gateway
from ..pdf import course_pdfs
from ..routing import HTTPError, route
from . import core

OFFICE = core.OFFICE
KINDS = (("pptx", "PowerPoint"), ("docx", "Word"), ("pdf", "PDF"))
HASH_SUFFIX = ".sha256.json"

# A course code as people write it: "CPT 1113", "CPT-1113-01", "cpt1113".
CODE_RE = re.compile(r"(?<![A-Za-z])([A-Za-z]{2,5})[\s_.\-]*(\d{3,4}[A-Za-z]?)(?![0-9])")


# ------------------------------------------------------------ which courses
def code_key(text) -> str:
    """'CPT 1113' from any way of writing it, or '' when there is none."""
    m = CODE_RE.search(str(text or ""))
    return f"{m.group(1).upper()} {m.group(2).upper()}" if m else ""


def course_key(c: dict) -> str:
    for field in ("code", "course_code", "name", "title"):
        key = code_key(c.get(field))
        if key:
            return key
    return ""


def term_key(c: dict) -> str:
    for field in ("term_code", "term_label", "term"):
        val = " ".join(str(c.get(field) or "").split()).lower()
        if val:
            return val
    return ""


def _courses(app) -> list[dict]:
    # The saved list only: app.courses() can go to Canvas when its cache is
    # old, and this runs every time the report card is painted.
    try:
        return [c for c in (app.store.courses() or []) if isinstance(c, dict)]
    except Exception:  # noqa: BLE001
        return []


def siblings(app, cid) -> list[dict]:
    """Other courses with the same course code in the same term."""
    courses = _courses(app)
    me = next((c for c in courses if str(c.get("id")) == str(cid)), None)
    if not me:
        return []
    key, term = course_key(me), term_key(me)
    if not key or not term:
        return []           # an unknown term could be any term: never guess across
    return [c for c in courses
            if str(c.get("id")) != str(cid) and not c.get("excluded")
            and course_key(c) == key and term_key(c) == term]


def _label(c: dict) -> str:
    # Canvas's full name first: it carries the section number, which is the
    # only thing that tells two sections of one course apart.
    return c.get("name") or c.get("title") or c.get("code") or f"course {c.get('id')}"


# ------------------------------------------------------------ which files
def file_hash(path: Path) -> str | None:
    """SHA-256 of a downloaded original, kept beside it so it is read once."""
    path = Path(path)
    try:
        st = path.stat()
    except OSError:
        return None
    cache = path.with_name(path.name + HASH_SUFFIX)
    stamp = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
    have = core._read(cache) or {}
    if have.get("sha256") and all(have.get(k) == v for k, v in stamp.items()):
        return have["sha256"]
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
    except OSError:
        return None
    try:
        core._write(cache, {**stamp, "sha256": h.hexdigest()})
    except OSError:
        pass
    return h.hexdigest()


def _files(app, cid, kind_id) -> dict:
    """{listed, files: [{id, name, size, original}]} from what is on this
    computer. `original` is the downloaded file, or None."""
    root = Path(app.course_dir(cid))
    if kind_id == "pdf":
        base = root / course_pdfs.AREA
        listed = core._read(base / "files.json") or {}
        rows = [{"id": str(f.get("id")), "name": f.get("display_name") or "", "size": f.get("size"),
                 "original": base / str(f.get("id")) / "original.pdf"}
                for f in listed.get("files") or []]
    else:
        base = root / gateway.AREA / kind_id
        listed = core._read(base / "files.json") or {}
        rows = [{"id": str(f.get("id")), "name": f.get("display_name") or "", "size": f.get("size"),
                 "original": base / str(f.get("id")) / f"original{f.get('ext') or ''}"}
                for f in listed.get("files") or []]
    for r in rows:
        if not r["original"].is_file():
            r["original"] = None
    return {"listed": bool(listed.get("at")), "files": rows}


def _name_size(r: dict):
    return (str(r.get("name") or "").strip().lower(), r.get("size"))


def match_files(app, cid, sib_id, kind_id) -> dict:
    """Which of the sibling's files are this course's files, byte for byte.

    same:     [{"here": id, "there": id, "name"}]  identical bytes
    probably: [{"here": id, "there": id, "name"}]  same name and size, but one
              side is not downloaded yet, so the bytes are unknown
    """
    here, there = _files(app, cid, kind_id), _files(app, sib_id, kind_id)
    by_hash: dict[str, dict] = {}
    by_name: dict = {}
    for r in here["files"]:
        if r["original"] is not None:
            h = file_hash(r["original"])
            if h:
                by_hash.setdefault(h, r)
        by_name.setdefault(_name_size(r), r)
    same, probably = [], []
    for r in there["files"]:
        twin = by_name.get(_name_size(r))
        if r["original"] is not None:
            h = file_hash(r["original"])
            mine = by_hash.get(h) if h else None
            if mine is not None:
                same.append({"here": mine["id"], "there": r["id"], "name": r["name"]})
            elif twin is not None and twin["original"] is None:
                probably.append({"here": twin["id"], "there": r["id"], "name": r["name"]})
        elif twin is not None:
            probably.append({"here": twin["id"], "there": r["id"], "name": r["name"]})
    return {"listed": there["listed"], "total": len(there["files"]),
            "downloaded": sum(1 for r in there["files"] if r["original"] is not None),
            "same": same, "probably": probably}


# ----------------------------------------------------------------- the list
def _prep(app, cid) -> dict:
    return core._read(Path(app.course_dir(cid)) / "visit" / "prep.json") or {}


def state(app, cid) -> dict:
    """The other sections and how much of each is the same as here. Reads
    only this computer."""
    me = next((c for c in _courses(app) if str(c.get("id")) == str(cid)), {}) or {}
    rows = []
    for c in siblings(app, cid):
        sid = str(c.get("id"))
        prep = _prep(app, sid)
        files = {}
        for kind_id, label in KINDS:
            m = match_files(app, cid, sid, kind_id)
            files[kind_id] = {"label": label, "total": m["total"], "listed": m["listed"],
                              "downloaded": m["downloaded"], "same": len(m["same"]),
                              "probably": len(m["probably"])}
        same = sum(f["same"] for f in files.values())
        probably = sum(f["probably"] for f in files.values())
        looked = bool(prep.get("at"))
        if not looked and not any(f["listed"] for f in files.values()):
            note = "Not looked at yet, so its files cannot be compared."
        elif not same and not probably:
            note = "None of its files are the same as here."
        else:
            bits = []
            if same:
                bits.append(core._n(same, "file") + (" is" if same == 1 else " are")
                            + " exactly the same as here")
            if probably:
                one = probably == 1
                bits.append(f"{core._n(probably, 'file')} {'is' if one else 'are'} probably the same "
                            f"(same name and size, but not downloaded yet, so not checked)")
            note = "; ".join(bits) + "."
            note = note[0].upper() + note[1:]
        rows.append({"course_id": sid, "name": _label(c), "teachers": c.get("teachers") or [],
                     "looked_at": looked, "prepared_at": prep.get("at"),
                     "prep_errors": prep.get("errors") or [], "files": files,
                     "same": same, "probably": probably, "note": note})
    return {"course_id": str(cid), "course": core.course_name(app, cid),
            "code": course_key(me), "term": me.get("term_label") or me.get("term") or "",
            "siblings": rows}


# ---------------------------------------------------------------- carrying
def _office_fixes_path(app, cid, kind_id, fid) -> Path:
    return gateway.item_dir(app, cid, gateway.KINDS[kind_id], fid) / "work" / gateway.KINDS[kind_id].fixes_name


def _item(app, cid, kind_id, fid):
    return next(iter(gateway.items(app, cid, gateway.KINDS[kind_id], [fid])), None)


def _who(sources: dict, key: str, value) -> str | None:
    """Who wrote an answer: 'human', 'model', or None when it is empty. An
    answer with no record of who wrote it is treated as a person's."""
    if value is None:
        return None
    return sources.get(key) or "human"


def _fill(mine: dict, my_src: dict, theirs: dict, their_src: dict, empty, what: str,
          left: list, file: str, allow=None) -> int:
    """Copy each of `mine` into `theirs` where theirs is empty or Claude's and
    mine is a person's. Returns how many were copied; adds the rest to `left`."""
    n = 0
    for key, val in (mine or {}).items():
        key = str(key)
        if val is None or (allow is not None and key not in allow):
            continue
        if isinstance(val, str) and empty(val) and what == "slide title":
            continue
        cur = theirs.get(key)
        cur_who = None if (cur is None or empty(cur)) else (their_src.get(key) or "human")
        my_who = my_src.get(key)
        if cur_who is None:
            pass
        elif cur == val:
            continue                                     # already the same there
        elif cur_who == "model" and (my_who or "human") == "human":
            pass                                         # a person's answer beats Claude's
        else:
            left.append({"file": file, "what": what,
                         "why": "a person already answered it there" if cur_who == "human"
                         else "Claude already wrote one there"})
            continue
        theirs[key] = val
        if my_who:
            their_src[key] = my_who
        else:
            their_src.pop(key, None)
        n += 1
    return n


def _carry_office(app, cid, sid, kind_id, pair, marks_here, marks_there, log) -> dict:
    kind = gateway.KINDS[kind_id]
    src = _item(app, cid, kind_id, pair["here"])
    dst = _item(app, sid, kind_id, pair["there"])
    name = pair["name"]
    out = {"carried": {}, "left": []}
    if src is None or dst is None:
        return out
    mine = src.fixes or {}
    if dst.legacy and not (dst.converts and dst.converted.is_file() and dst.report):
        if mine:
            out["left"].append({"file": name, "what": "answers",
                                "why": "the old-format file there has not been converted yet"})
        return out
    if not dst.source.is_file():
        return out
    theirs = dict(dst.fixes or {})
    alts, alt_src = dict(theirs.get("alts") or {}), dict(theirs.get("sources") or {})
    titles, title_src = dict(theirs.get("titles") or {}), dict(theirs.get("title_sources") or {})
    allow = None
    if dst.report:
        allow = {str(im.get("key")) for im in dst.report.get("images") or []}
    blank = lambda v: not str(v or "").strip()  # noqa: E731
    n_alt = _fill(mine.get("alts") or {}, mine.get("sources") or {}, alts, alt_src,
                  lambda v: False, "picture description", out["left"], name, allow)
    n_title = _fill(mine.get("titles") or {}, mine.get("title_sources") or {}, titles, title_src,
                    blank, "slide title", out["left"], name)

    # Headings: a "yes" lives in the fixes, a "no" among the visit's marks.
    heads = {str(k): v for k, v in (theirs.get("headings") or {}).items()}
    n_head = 0
    mine_heads = {str(k): v for k, v in (mine.get("headings") or {}).items()
                  if v not in (None, "", 0, "0")}
    for idx, level in mine_heads.items():
        if idx in heads:
            continue
        if marks_there.get(f"{kind_id}:{dst.id}:heading:{idx}", {}).get("how") == "no":
            out["left"].append({"file": name, "what": "heading",
                                "why": "the instructor said no to it there"})
            continue
        heads[idx] = level
        n_head += 1
    prefix = f"{kind_id}:{src.id}:heading:"
    for iid, mark in marks_here.items():
        if not iid.startswith(prefix) or (mark or {}).get("how") != "no":
            continue
        idx = iid[len(prefix):]
        there_id = f"{kind_id}:{dst.id}:heading:{idx}"
        if idx in heads:
            if idx not in mine_heads:
                out["left"].append({"file": name, "what": "heading",
                                    "why": "it was already made a heading there"})
            continue
        if marks_there.get(there_id, {}).get("how") in ("no", "answered"):
            continue
        marks_there[there_id] = {"at": core.now_iso(), "how": "no", "carried_from": str(cid)}
        n_head += 1

    n_table = 0
    if mine.get("table_headers") is False and "table_headers" in mine:
        if "table_headers" not in theirs:
            theirs["table_headers"] = False
            n_table = 1
        elif theirs.get("table_headers") is not False:
            out["left"].append({"file": name, "what": "table header rows",
                                "why": "it is set differently there"})

    if n_alt or n_title or n_head or n_table:
        theirs["alts"], theirs["sources"] = alts, alt_src
        theirs["titles"], theirs["title_sources"] = titles, title_src
        theirs["headings"] = heads
        theirs.setdefault("table_headers", True)
        theirs["saved_at"] = core.now_iso()
        # Written directly, not through save_fixes: that marks every change as
        # a person's, and an answer Claude wrote here must stay Claude's there.
        gateway.write_json(_office_fixes_path(app, sid, kind_id, dst.id), theirs)
        log(f"{name}: carried to {core.course_name(app, sid)}")
    out["carried"] = {k: v for k, v in (("picture description", n_alt), ("slide title", n_title),
                                         ("heading", n_head), ("table setting", n_table)) if v}
    if out["carried"] or out["left"]:
        out["file"] = name
    return out


def _carry_pdfs(app, cid, sid, pairs) -> dict:
    """Picture descriptions are kept per course in alt.json, keyed by the
    picture's hash. Copy the ones the other section is also waiting on, for
    pictures in its PDFs that are the same file as one here."""
    out = {"carried": 0, "left": [], "waiting": 0}
    if not pairs:
        return out
    here_wd = Path(app.course_dir(cid)) / course_pdfs.AREA
    there_wd = Path(app.course_dir(sid)) / course_pdfs.AREA
    todo = core._read(there_wd / "alt-todo.json") or {}
    if not todo:
        out["left"].append({"file": "", "what": "PDF pictures",
                            "why": "the PDFs there have not been repaired yet, so there is nothing "
                                   "waiting for a description"})
        return out
    same_dirs = {p["there"] for p in pairs}
    waiting = {str(d) for d, entry in todo.items()
               if any(Path(str(u.get("dir") or "")).name in same_dirs
                      for u in (entry or {}).get("used_by") or [])}
    out["waiting"] = len(waiting)
    mine, my_src = course_pdfs.load_alt(here_wd), course_pdfs.load_alt_sources(here_wd)
    theirs, their_src = course_pdfs.load_alt(there_wd), course_pdfs.load_alt_sources(there_wd)
    # A person's words carry as a person's and an accepted description as
    # accepted. Claude's drafts nobody here has accepted are not carried:
    # that section describes and reviews its own.
    final = course_pdfs.FINAL_SOURCES
    send: dict[str, dict] = {"human": {}, "accepted": {}}
    for digest in sorted(waiting):
        val = mine.get(digest)
        who = my_src.get(digest)
        if not isinstance(val, str) or who not in final:
            continue
        cur = theirs.get(digest)
        cur_who = None if cur is None else their_src.get(digest)
        if cur is None or cur_who not in final:
            send[who][digest] = val
        elif cur == val:
            continue
        else:
            out["left"].append({"file": "", "what": "PDF picture description",
                                "why": "a person already answered it there"})
    for who, batch in send.items():
        if batch:
            res = course_pdfs.merge_alt(there_wd, batch, source=who)
            out["carried"] += res.get("written") or 0
    return out


# Either section may be the one missing its copy, so the sentence names neither.
NOT_BOTH = "not downloaded in both sections yet, so not checked as the same file"


def _summarise_left(left: list) -> list[dict]:
    seen: dict = {}
    for row in left:
        key = (row.get("what"), row.get("why"))
        seen.setdefault(key, {"what": row.get("what"), "why": row.get("why"), "count": 0, "files": []})
        seen[key]["count"] += int(row.get("count") or 1)
        if row.get("file") and row["file"] not in seen[key]["files"]:
            seen[key]["files"].append(row["file"])
    out = []
    for g in seen.values():
        n = g["count"]
        what = g["what"] if n == 1 or g["what"].endswith("s") else g["what"] + "s"
        text = f"{n} {what}: {g['why']}"
        if g["files"]:
            text += " (" + ", ".join(g["files"][:3]) + (", …" if len(g["files"]) > 3 else "") + ")"
        out.append({**g, "text": text})
    return out


def carry(app, cid, course_ids, log=gateway.QUIET) -> dict:
    """Copy this course's saved answers onto the identical files in the other
    sections. Writes only to this computer."""
    allowed = {str(c.get("id")): c for c in siblings(app, cid)}
    ids = [str(x) for x in course_ids if str(x) in allowed]
    marks_here = core._answers(app, cid)
    courses = []
    for n, sid in enumerate(ids, 1):
        name = _label(allowed[sid])
        log(f"{name}: comparing files", n - 1, len(ids))
        marks_there = dict(core._answers(app, sid))
        before = dict(marks_there)
        carried: dict[str, int] = {}
        left: list = []
        files_touched = 0
        pending = False
        for kind_id in OFFICE:
            m = match_files(app, cid, sid, kind_id)
            for pair in m["same"]:
                res = _carry_office(app, cid, sid, kind_id, pair, marks_here, marks_there, log)
                for k, v in res["carried"].items():
                    carried[k] = carried.get(k, 0) + v
                files_touched += 1 if res["carried"] else 0
                left += res["left"]
            if m["probably"]:
                left.append({"file": "", "what": f"{gateway.KINDS[kind_id].label} file",
                             "why": NOT_BOTH, "count": len(m["probably"])})
        m = match_files(app, cid, sid, "pdf")
        pdf = _carry_pdfs(app, cid, sid, m["same"])
        if pdf["carried"]:
            carried["PDF picture description"] = pdf["carried"]
            pending = True
            marks_there["_pdf_pending"] = True
        left += pdf["left"]
        if m["probably"]:
            left.append({"file": "", "what": "PDF", "why": NOT_BOTH, "count": len(m["probably"])})
        if marks_there != before:
            core._write(core.vdir(app, sid) / "ask.json", marks_there)
        total = sum(carried.values())
        if total:
            hist = core._read(core.vdir(app, sid) / "carried.json") or []
            hist.append({"at": core.now_iso(), "from": str(cid), "carried": carried})
            core._write(core.vdir(app, sid) / "carried.json", hist[-50:])
        lines = [core._n(v, k) for k, v in carried.items()]
        courses.append({"course_id": sid, "name": name, "carried": carried, "carried_total": total,
                        "carried_text": ", ".join(lines), "files": files_touched,
                        "left": _summarise_left(left), "pdf_pending": pending,
                        "ask_href": f"#/c/{sid}/visit/ask"})
        log(f"{name}: " + (", ".join(lines) + " carried" if lines else "nothing to carry"),
            n, len(ids))
    total = sum(c["carried_total"] for c in courses)
    return {"courses": courses, "carried": total, "uploaded": False,
            "sentence": (f"Carried {core._n(total, 'answer')} to "
                         f"{core._n(len(courses), 'other section')}. Saved on this computer only; "
                         "nothing has been uploaded to Canvas." if total else
                         "Nothing needed carrying. Nothing has been uploaded to Canvas.")}


# ------------------------------------------------------------------- routes
@route("GET", "/api/visit/{cid}/sections", "visit")
def sections_state(req):
    return state(req.app, req.params["cid"])


@route("POST", "/api/visit/{cid}/sections/carry", "visit")
def sections_carry(req):
    cid = req.params["cid"]
    ids = (req.body or {}).get("course_ids") or []
    if not isinstance(ids, list):
        ids = [ids]
    ids = [str(x) for x in ids if str(x).strip()]
    if not ids:
        raise HTTPError(400, "Tick at least one other section to carry the answers to.")
    allowed = {str(c.get("id")) for c in siblings(req.app, cid)}
    stray = [i for i in ids if i not in allowed]
    if stray:
        raise HTTPError(400, "That course is not another section of this one. Reload the page.")

    def job(log):
        return carry(req.app, cid, ids, log)
    return req.job("visit.sections.carry", job)


# ------------------------------------------------------------- report card
def card_extra(app, cid) -> dict:
    sibs = siblings(app, cid)
    if not sibs:
        return {}
    n = len(sibs)
    text = (f"This course has {n} other section{'' if n == 1 else 's'}; answers given here "
            f"can be carried to {'it' if n == 1 else 'them'}")
    return {"first": [{"text": text, "href": f"#/c/{cid}/visit/sections"}],
            "sections": {"count": n, "names": [_label(c) for c in sibs]}}


core.CARD_EXTRAS.append(card_extra)
