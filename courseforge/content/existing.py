"""What the instructor already built, for "Build a whole course".

An instructor who got a head start has modules, pages, a quiz or two and some
files in the course before they ever sit down with a designer. Two ways on:

    build on it    read what is there, lay each existing module on its week of
                   the term, and write only what each week still lacks, to fit
                   beside the instructor's own work.
    start fresh    back the course up, keep the old work as material to draw
                   from, and then clear it out so the new build stands alone.

Reading (`ingest`) only reads Canvas and writes this computer. Clearing
(`clear`) is the one thing here that changes Canvas, and it deletes: it is
refused without a backup made in the last day, refused outright if any
assignment has work handed in, behind the confirm gate, and it never touches
what this tool itself put in the course or the course's files.

The record lives beside the plan: build/buildout/existing.json, with each
item's text in build/buildout/existing/<key>.txt.
"""
from __future__ import annotations

import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..routing import error_text
from . import buildout, state as statemod
from .common import quiet_log, visible_text
from .paths import BuildDir

RECORD = "existing.json"
BACKUP_FRESH_HOURS = 24
MAX_FILES = 40                    # course files read for their words
MAX_ITEM_TEXT = 60_000
READABLE = (".docx", ".pptx", ".pdf", ".txt", ".md", ".html", ".htm", ".doc", ".ppt")
KIND_WORDS = {"page": ("page", "pages"), "assignment": ("assignment", "assignments"),
              "discussion": ("discussion", "discussions"), "quiz": ("quiz", "quizzes"),
              "module": ("module", "modules"), "file": ("file", "files")}
ITEM_KIND = {"Page": "page", "Assignment": "assignment", "Discussion": "discussion", "Quiz": "quiz"}

# A module that is the course's front door, not a week of it.
INTRO = re.compile(r"\b(start here|getting started|welcome|course info(rmation)?|syllabus|orientation|"
                   r"introduction to the course|read (this|me) first|begin here|resources?)\b", re.I)
NUMBERED = re.compile(r"\b(week|wk|module|mod|unit|lesson|chapter|part|session)\s*#?\s*(\d{1,2})\b", re.I)


def _n(n: int, kind: str) -> str:
    one, many = KIND_WORDS[kind]
    return f"{n} {one if n == 1 else many}"


def record_path(build: BuildDir) -> Path:
    return buildout.folder(build) / RECORD


def load(build: BuildDir) -> dict | None:
    data = build.read_json(record_path(build))
    return data if isinstance(data, dict) and data.get("items") is not None else None


def _text_path(build: BuildDir, key: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", str(key))[:80]
    return buildout.folder(build) / "existing" / f"{safe}.txt"


def item_key(module_item: dict) -> str | None:
    """The content a module item points at, keyed the way iter_content_bodies
    keys it, or None for a header, a link or a file."""
    kind = ITEM_KIND.get(str(module_item.get("type") or ""))
    if kind == "page" and module_item.get("page_url"):
        return f"page_{module_item['page_url']}"
    if kind and module_item.get("content_id") is not None:
        return f"{kind}_{module_item['content_id']}"
    return None


# ------------------------------------------------------------------ reading
def ingest(app, cid, log=None, client=None, read_files: bool = True) -> dict:
    """Read everything already in the course onto this computer: the modules
    and what is in them, the words of every page, assignment, discussion and
    quiz, the syllabus, and the text of the course's Word, PowerPoint and PDF
    files. Reads Canvas; writes nothing there."""
    log = quiet_log(log)
    client = client or app.content
    build = BuildDir(app.course_dir(cid), cid)
    st = statemod.load(build)
    ours = _ours(st)
    notes: list[str] = []

    log("reading the modules")
    mods = []
    in_module: dict[str, list] = {}
    for m in client.modules(cid, include_items=True):
        items = m.get("items")
        if items is None:
            try:
                items = list(client.module_items(cid, m["id"]))
            except Exception:  # noqa: BLE001
                items = []
        rows = []
        for it in items:
            key = item_key(it)
            rows.append({"type": it.get("type"), "title": it.get("title") or "", "key": key})
            if key:
                in_module.setdefault(key, []).append(str(m.get("id")))
        mods.append({"id": m.get("id"), "name": (m.get("name") or "").strip(),
                     "position": m.get("position"), "published": bool(m.get("published")),
                     "ours": str(m.get("id")) in ours["modules"], "items": rows})

    log("reading the pages, assignments, discussions and quizzes")
    points = {}
    submitted = 0
    try:
        for a in client.assignments_content(cid):
            points[f"assignment_{a.get('id')}"] = a.get("points_possible")
            if a.get("quiz_id"):
                points[f"quiz_{a['quiz_id']}"] = a.get("points_possible")
            topic = a.get("discussion_topic")
            if isinstance(topic, dict) and topic.get("id"):
                points[f"discussion_{topic['id']}"] = a.get("points_possible")
            if a.get("has_submitted_submissions"):
                submitted += 1
    except Exception as exc:  # noqa: BLE001
        notes.append("The assignments' points could not be read: " + error_text(exc))

    items: dict[str, dict] = {}
    tdir = buildout.folder(build) / "existing"
    tdir.mkdir(parents=True, exist_ok=True)
    for old in tdir.glob("*.txt"):
        old.unlink()
    syllabus_words = 0
    count = 0
    for it in client.iter_content_bodies(cid):
        key = str(it.get("key") or "")
        text = buildout.html_to_text(it.get("body") or "")
        if it.get("kind") == "syllabus":
            syllabus_words = len(text.split())
            if syllabus_words > 20 and not st.get("buildout_syllabus"):
                _text_path(build, "syllabus").write_text(text[:MAX_ITEM_TEXT], encoding="utf-8")
            continue
        if _is_ours(ours, it):
            continue                              # what this tool put there is not "the instructor's"
        if it.get("kind") == "quiz":
            try:
                qs = [visible_text(q.get("question_text") or "") for q in client.quiz_questions(cid, it["id"])]
                qs = [q for q in qs if q][:40]
                if qs:
                    text += "\nQuestions:\n" + "\n".join(f"- {q}" for q in qs)
            except Exception:  # noqa: BLE001 -- the description is still worth having
                pass
        items[key] = {"kind": it.get("kind"), "id": it.get("id"), "title": it.get("title") or "Untitled",
                      "words": len(text.split()), "published": bool(it.get("published")),
                      "points": points.get(key), "modules": in_module.get(key, []),
                      "url": it.get("url") or "", "front_page": bool(it.get("front_page"))}
        if text.strip():
            _text_path(build, key).write_text(text[:MAX_ITEM_TEXT], encoding="utf-8")
        count += 1
        if count % 10 == 0:
            log(f"read {count} items")

    files = _read_files(app, cid, build, client, log, notes) if read_files else []
    counts = {k: sum(1 for i in items.values() if i["kind"] == k)
              for k in ("page", "assignment", "discussion", "quiz")}
    counts["module"] = sum(1 for m in mods if not m["ours"])
    counts["file"] = len(files)
    record = {"at": buildout.now_iso(), "modules": mods, "items": items, "files": files,
              "counts": counts, "syllabus_words": syllabus_words, "submitted": submitted,
              "notes": notes}
    build.write_json(record_path(build), record)

    with buildout._lock(build):
        plan = buildout.load(build)
        if plan:
            apply_to_plan(plan, record)
            buildout.save(build, plan)
    log("read " + summary_sentence(record))
    return record


def _read_files(app, cid, build: BuildDir, client, log, notes: list[str]) -> list[dict]:
    """The words in the course's own documents. Each is downloaded to a
    temporary file, read, and thrown away: only its text is kept."""
    try:
        listed = list(client.course_files(cid))
    except Exception as exc:  # noqa: BLE001
        notes.append("The course's files could not be listed: " + error_text(exc))
        return []
    rows = []
    readable = [f for f in listed
                if Path(str(f.get("display_name") or f.get("filename") or "")).suffix.lower() in READABLE]
    readable.sort(key=lambda f: str(f.get("updated_at") or ""), reverse=True)
    for f in listed:
        name = str(f.get("display_name") or f.get("filename") or f"file {f.get('id')}")
        row = {"id": f.get("id"), "name": name, "size": int(f.get("size") or 0), "read": False, "why": ""}
        if f not in readable:
            row["why"] = "not a document that can be read for its words"
        elif readable.index(f) >= MAX_FILES:
            row["why"] = f"only the {MAX_FILES} most recent documents are read"
        elif row["size"] > buildout.MAX_FILE_BYTES:
            row["why"] = "larger than 10 MB"
        elif not f.get("url"):
            row["why"] = "Canvas gave no way to download it"
        else:
            log(f"reading {name}")
            try:
                with tempfile.TemporaryDirectory(prefix="cf-existing-") as tmp:
                    dest = Path(tmp) / ("file" + Path(name).suffix.lower())
                    client.download_file(f["url"], dest, expect_size=f.get("size") or None)
                    text = buildout.extract_text(name, dest.read_bytes())
                _text_path(build, f"file_{f.get('id')}").write_text(text[:buildout.MAX_TEXT], encoding="utf-8")
                row.update(read=True, words=len(text.split()))
            except ValueError as exc:
                row["why"] = str(exc).replace(name, "It").replace("It:", "It").strip()
            except Exception as exc:  # noqa: BLE001 -- one file must not stop the rest
                row["why"] = "could not be downloaded: " + error_text(exc)
        rows.append(row)
    return rows


def _ours(state: dict) -> dict:
    """What "Build a whole course" itself created, so it is never mistaken for
    the instructor's work, read back as material, or cleared out."""
    return {"modules": {str(v) for v in (state.get("buildout_modules") or {}).values()
                        if str(v) not in {str(x) for x in (state.get("buildout_adopted") or [])}},
            "page": {str((v or {}).get("url") or k) for k, v in (state.get("pages") or {}).items()},
            "assignment": {str(v) for v in (state.get("assignments") or {}).values()},
            "discussion": {str(v) for v in (state.get("discussions") or {}).values()},
            "quiz": {str(v) for v in (state.get("quizzes") or {}).values()}}


def _is_ours(ours: dict, item: dict) -> bool:
    return str(item.get("id")) in ours.get(str(item.get("kind")), set())


def summary_sentence(record: dict) -> str:
    c = record.get("counts") or {}
    bits = [_n(c[k], k) for k in ("module", "page", "assignment", "discussion", "quiz") if c.get(k)]
    read = sum(1 for f in record.get("files") or [] if f.get("read"))
    if c.get("file"):
        bits.append(f"{_n(c['file'], 'file')} ({read} read for their words)")
    if record.get("syllabus_words", 0) > 20:
        bits.append("a syllabus")
    return ", ".join(bits) if bits else "nothing: the course is empty"


# ------------------------------------------------- laying it on the calendar
def topic_from(name: str) -> str:
    """"Module 3: Character and Motivation (Sep 7-11)" -> "Character and Motivation"."""
    rest = NUMBERED.sub("", name or "", count=1)
    rest = re.sub(r"\(([^)]*\d[^)]*)\)", " ", rest)                 # a bracket with dates in it
    rest = re.sub(r"\b\d{1,2}/\d{1,2}(/\d{2,4})?\b", " ", rest)
    rest = rest.strip(" \t-–—:|.,")
    return " ".join(rest.split())[:160]


WEEK_REF = re.compile(r"\b(?:weeks?|wks?)\s*#?\s*(\d{1,2})", re.I)
FINALS = re.compile(r"\b(final exam|finals?( week)?|final project)\b", re.I)
BY_ORDER_NEEDS = 3                # unnumbered modules it takes before their order is read as weeks


def week_number(name: str) -> int | None:
    """The week a module's name points at. A week named anywhere in it wins
    ("Unit 2 (Weeks 4-6)" is week 4); otherwise the module's own number."""
    hit = WEEK_REF.search(name or "")
    if hit:
        return int(hit.group(1))
    hit = NUMBERED.search(name or "")
    return int(hit.group(2)) if hit else None


def unit_number(plan: dict, name: str) -> int | None:
    """In a course by units, the unit a module's name points at: "Unit 3",
    "Module 3", "Chapter 3" are unit 3 (their own number wins); a name that
    only names a week ("Weeks 4-6", "Week 5") is the unit holding that week,
    or finals when it is finals week. "Week 0" / "Unit 0" is 0, the front door."""
    for hit in NUMBERED.finditer(name or ""):
        if hit.group(1).lower() not in ("week", "wk"):
            return int(hit.group(2))
    hit = WEEK_REF.search(name or "")
    if not hit:
        return None
    week = int(hit.group(1))
    if week == 0:
        return 0
    for s in buildout.slots(plan):
        if week in (s.get("weeks") or []):
            return s["n"]
    return None


def map_modules(plan: dict, record: dict) -> dict:
    """Which existing module is which week (or unit). Returns {"weeks": {n:
    module}, "start": module | None, "left": [modules not placed]}; in a
    course by units n is the unit's number (see unit_number).

    - A numbered module goes on its number: "Week 3", "Module 3", "Unit 3", and
      "Unit 2 (Weeks 4-6)" on week 4.
    - A front-door module ("Start Here", "Welcome", "Week 0") is Start Here.
    - "Final Exam" goes on finals week.
    - Modules with no numbers are read in their own order, but only when there
      are at least three of them: one catch-all "Course Content" module is not
      week 1, and is left for the designer to place.
    - Anything that does not fit is left exactly as it is.
    """
    teach = buildout.slots(plan)
    units = buildout.by_units(plan)
    mods = [m for m in record.get("modules") or [] if not m.get("ours")]
    by_week: dict[int, dict] = {}
    start = None
    left = []
    numbers = {str(m["id"]): (unit_number(plan, m["name"]) if units else week_number(m["name"])) for m in mods}
    use_numbers = sum(1 for n in numbers.values() if n is not None) >= max(1, len(mods) // 2)
    finals_n = next((w["n"] for w in teach if w.get("kind") == "finals"), None)
    # "Unit 7" in a six-unit course is not finals; a week reference to finals week is.
    top = sum(1 for w in teach if w.get("kind") == "unit") if units else len(teach)
    plain = []
    for m in mods:
        n = numbers[str(m["id"])]
        if units and n is not None and n == finals_n and finals_n not in by_week and WEEK_REF.search(m["name"]) \
                and not any(h.group(1).lower() not in ("week", "wk") for h in NUMBERED.finditer(m["name"])):
            by_week[finals_n] = m
        elif start is None and (n == 0 or (n is None and INTRO.search(m["name"]))):
            start = m
        elif n is None and finals_n and FINALS.search(m["name"]) and finals_n not in by_week:
            by_week[finals_n] = m
        elif use_numbers:
            if n and 1 <= n <= top and n not in by_week:
                by_week[n] = m
            else:
                left.append(m)
        else:
            plain.append(m)
    if len(plain) >= BY_ORDER_NEEDS:
        free = [w["n"] for w in teach if w["n"] not in by_week and (not units or w.get("kind") == "unit")]
        for m, n in zip(plain, free):
            by_week[n] = m
        left += plain[len(free):]
    else:
        left += plain
    return {"weeks": by_week, "start": start, "left": left}


def _has(module: dict, record: dict) -> dict:
    out = {"page": 0, "assignment": 0, "discussion": 0, "quiz": 0, "other": 0, "titles": []}
    for it in module.get("items") or []:
        kind = (record["items"].get(it.get("key") or "") or {}).get("kind") or ITEM_KIND.get(str(it.get("type")))
        if kind in out:
            out[kind] += 1
        elif it.get("type") != "SubHeader":
            out["other"] += 1
        if it.get("title") and it.get("type") != "SubHeader":
            out["titles"].append(f"{it.get('type')}: {it['title']}")
    out["titles"] = out["titles"][:12]
    out["overview"] = any(re.search(r"\b(overview|introduction|this week|agenda)\b", t, re.I)
                          for t in out["titles"] if t.startswith("Page"))
    return out


def attach(week: dict, module: dict | None, record: dict) -> None:
    """Say that one week of the plan is one existing module (or none)."""
    if not module:
        week.pop("existing", None)
        return
    week["existing"] = {"id": module["id"], "name": module["name"], "has": _has(module, record)}
    topic = topic_from(module["name"])
    if topic and not (week.get("topic") or "").strip():
        week["topic"], week["topic_source"] = topic, "course"


def apply_to_plan(plan: dict, record: dict) -> None:
    """Put what was read onto the plan, by its mode. Building on it lays the
    modules on the weeks; starting fresh leaves the weeks clear and keeps the
    old work only as something to draw from."""
    mode = plan.get("mode") or "new"
    # The layout not in use (weeks, or units) holds no module: only one of them goes to Canvas.
    in_use = buildout.slots(plan)
    for w in buildout.teaching_weeks(plan) + [u for u in plan.get("units") or [] if isinstance(u, dict)]:
        if mode != "build_on" or not any(w is s for s in in_use):
            w.pop("existing", None)
    plan.pop("start_existing", None)
    if mode == "build_on":
        placed = map_modules(plan, record)
        chosen = plan.get("module_map") or {}             # the designer's own choices win
        by_id = {str(m["id"]): m for m in record.get("modules") or [] if not m.get("ours")}
        # The designer's picks are placed first, so a module they put on a slot
        # is never taken by an earlier slot's automatic placement. Finals week
        # in a course by units is picked under "fin" (buildout.map_key).
        picks = {}
        for w in in_use:
            pick = chosen.get(buildout.map_key(plan, w["n"]))
            if pick == "new":
                picks[id(w)] = None
            elif pick and str(pick) in by_id:
                # One module, one slot: a second slot picking it gets a new module.
                taken = any(m is not None and str(m["id"]) == str(pick) for m in picks.values())
                picks[id(w)] = None if taken else by_id[str(pick)]
        used = {str(m["id"]) for m in picks.values() if m is not None}
        for w in in_use:
            if id(w) in picks:
                module = picks[id(w)]
            else:
                module = placed["weeks"].get(w["n"])
                if module is not None and str(module["id"]) in used:
                    module = None
            if module is not None:
                used.add(str(module["id"]))
            attach(w, module, record)
        if placed["start"] and str(placed["start"]["id"]) not in used:
            plan["start_existing"] = {"id": placed["start"]["id"], "name": placed["start"]["name"]}
        # The instructor's syllabus stays theirs unless the designer says otherwise.
        if record.get("syllabus_words", 0) > 20 and "syllabus" not in (plan.get("chosen") or {}):
            plan.setdefault("options", {})["syllabus"] = False
            plan["kept_syllabus"] = True
    plan["existing_at"] = record.get("at")


def texts(build: BuildDir, record: dict | None = None, module_id=None) -> list[tuple[str, str]]:
    """(name, words) of what was read from the course: everything, or one
    module's own items."""
    record = record or load(build)
    if not record:
        return []
    out = []
    wanted = None
    if module_id is not None:
        m = next((m for m in record.get("modules") or [] if str(m.get("id")) == str(module_id)), None)
        wanted = [it.get("key") for it in (m or {}).get("items") or [] if it.get("key")]
    keys = wanted if wanted is not None else list(record.get("items") or {})
    for key in keys:
        it = (record.get("items") or {}).get(key)
        path = _text_path(build, key)
        if it and path.is_file():
            out.append((f"In the course already: {it['title']} ({it['kind']})", path.read_text(encoding="utf-8")))
    if module_id is None:
        path = _text_path(build, "syllabus")
        if path.is_file():
            out.append(("In the course already: the syllabus", path.read_text(encoding="utf-8")))
        for f in record.get("files") or []:
            path = _text_path(build, f"file_{f.get('id')}")
            if f.get("read") and path.is_file():
                out.append((f"A file in the course: {f['name']}", path.read_text(encoding="utf-8")))
    return out


def summary(app, cid, plan: dict | None = None) -> dict | None:
    """What the page shows about the course's existing work. This computer only."""
    build = BuildDir(app.course_dir(cid), cid)
    record = load(build)
    if not record:
        return None
    placed = {}
    if plan:
        for w in buildout.slots(plan):
            if w.get("existing"):
                placed[str(w["existing"]["id"])] = w["n"]
    start_id = str(((plan or {}).get("start_existing") or {}).get("id") or "")
    files = record.get("files") or []
    # "week" on each module is the week, or in a course by units the unit, it is laid on.
    return {"at": record.get("at"), "counts": record.get("counts") or {},
            "by": "units" if plan and buildout.by_units(plan) else "weeks",
            "sentence": summary_sentence(record), "syllabus": record.get("syllabus_words", 0) > 20,
            "submitted": record.get("submitted") or 0, "notes": record.get("notes") or [],
            "modules": [{"id": m["id"], "name": m["name"], "items": len(m.get("items") or []),
                         "week": placed.get(str(m["id"])), "start": str(m["id"]) == start_id}
                        for m in record.get("modules") or [] if not m.get("ours")],
            "files_read": [f["name"] for f in files if f.get("read")],
            "files_skipped": [{"name": f["name"], "why": f.get("why") or ""} for f in files if not f.get("read")][:30]}


# ------------------------------------------------------------------- backup
def latest_backup(app, cid) -> dict | None:
    """The newest whole-course export still on this computer, and whether it
    is recent enough to clear the course on the strength of."""
    from ..courseops import export_import
    for row in export_import.export_history(app, cid):
        if row.get("type") == "common_cartridge" and row.get("exists"):
            fresh = False
            try:
                made = datetime.fromisoformat(str(row.get("at")))
                if made.tzinfo is None:
                    made = made.replace(tzinfo=timezone.utc)
                fresh = datetime.now(timezone.utc) - made < timedelta(hours=BACKUP_FRESH_HOURS)
            except ValueError:
                fresh = False
            return {"at": row.get("at"), "name": row.get("name"), "path": row.get("path"),
                    "kb": row.get("kb"), "fresh": fresh}
    return None


# ----------------------------------------------------------------- clearing
def clear_plan(app, cid, client=None) -> dict:
    """What starting fresh would remove, and whether it may. Reads Canvas."""
    client = client or app.content
    build = BuildDir(app.course_dir(cid), cid)
    st = statemod.load(build)
    ours = _ours(st)
    detail = client.course_detail(cid) or {}
    name = detail.get("name") or f"course {cid}"
    mods = [m for m in client.modules(cid) if str(m.get("id")) not in ours["modules"]]
    assignments = list(client.assignments_content(cid))
    handed_in = [a.get("name") or "" for a in assignments if a.get("has_submitted_submissions")]
    plain = [a for a in assignments if not a.get("quiz_id") and not a.get("discussion_topic")
             and str(a.get("id")) not in ours["assignment"]]
    discussions = [d for d in client.discussions(cid) if str(d.get("id")) not in ours["discussion"]]
    quizzes = [q for q in client.quizzes_content(cid) if str(q.get("id")) not in ours["quiz"]]
    pages = [p for p in client.pages(cid) if str(p.get("url")) not in ours["page"]]
    rows = ([{"kind": "module", "id": m.get("id"), "title": m.get("name") or ""} for m in mods]
            + [{"kind": "quiz", "id": q.get("id"), "title": q.get("title") or ""} for q in quizzes]
            + [{"kind": "discussion", "id": d.get("id"), "title": d.get("title") or ""} for d in discussions]
            + [{"kind": "assignment", "id": a.get("id"), "title": a.get("name") or ""} for a in plain]
            + [{"kind": "page", "id": p.get("url"), "title": p.get("title") or p.get("url") or ""} for p in pages])
    counts = {k: sum(1 for r in rows if r["kind"] == k)
              for k in ("module", "page", "assignment", "discussion", "quiz")}
    backup = latest_backup(app, cid)
    refusal = ""
    if handed_in:
        refusal = ("Work has already been handed in to " + (f"'{handed_in[0]}'" if len(handed_in) == 1
                   else f"{len(handed_in)} assignments") + ". Starting fresh would delete it, so it is "
                   "not offered for this course. Build on what is there instead.")
    elif not backup:
        refusal = "Back the course up first. Starting fresh removes what is in it, and the backup is the way back."
    elif not backup["fresh"]:
        refusal = (f"The last backup on this computer is more than {BACKUP_FRESH_HOURS} hours old. "
                   "Back the course up again first, so the backup holds what is there now.")
    bits = [_n(counts[k], k) for k in ("module", "page", "assignment", "discussion", "quiz") if counts[k]]
    sentence = ""
    if rows:
        sentence = (f"Delete what is in {name} now: " + ", ".join(bits) + ". The course's files, its "
                    "settings and anything Build a whole course created are kept. This cannot be undone "
                    f"from Canvas; the way back is the backup made {str((backup or {}).get('at') or '')[:16].replace('T', ' at ')}"
                    f" ({(backup or {}).get('name') or 'none yet'}), which can be imported from Tools.")
    return {"course_name": name, "rows": rows, "counts": counts, "backup": backup, "refusal": refusal,
            "sentence": sentence, "nothing": not rows, "handed_in": handed_in[:10],
            "fingerprint": {"course_id": str(cid), "remove": sorted(f"{r['kind']}:{r['id']}" for r in rows),
                            "backup": (backup or {}).get("name")}}


def clear(app, cid, gate, log=None, client=None) -> dict:
    """Start fresh: delete the instructor's old modules, pages, assignments,
    discussions and quizzes. `gate(payload, sentence, detail)` must raise until
    the person has agreed to exactly this. Files are kept."""
    log = quiet_log(log)
    client = client or app.content
    log("reading the course", 0, 3)
    p = clear_plan(app, cid, client)
    if p["refusal"]:
        raise ValueError(p["refusal"])
    if p["nothing"]:
        return {"plan": p, "applied": False, "nothing": True}
    gate(p["fingerprint"], p["sentence"],
         [{"label": r["title"] or "(untitled)", "from": r["kind"], "to": "deleted"} for r in p["rows"]])

    removers = {"module": lambda r: client.delete_module(cid, r["id"]),
                "quiz": lambda r: client.delete_quiz(cid, r["id"]),
                "discussion": lambda r: client.delete_discussion(cid, r["id"]),
                "assignment": lambda r: client.delete_assignment(cid, r["id"]),
                "page": lambda r: client.delete_page(cid, r["id"])}
    removed = {k: 0 for k in removers}
    failures = []
    total = len(p["rows"])
    for i, r in enumerate(p["rows"], 1):
        log(f"removing the {r['kind']} '{r['title']}'", i, total)
        try:
            removers[r["kind"]](r)
            removed[r["kind"]] += 1
        except Exception as exc:  # noqa: BLE001 -- name it and carry on
            reason = error_text(exc)
            if r["kind"] == "page" and re.search(r"front", reason, re.I):
                reason = ("Canvas does not let the course's home page be deleted while it is the home "
                          "page. It was left; choose another home page in Canvas, then delete it there.")
            failures.append({"title": r["title"], "attempted": f"delete the {r['kind']}", "reason": reason})
    build = BuildDir(app.course_dir(cid), cid)
    with buildout._lock(build):
        plan = buildout.load(build)
        if plan:
            plan["cleared_at"] = buildout.now_iso()
            for w in buildout.teaching_weeks(plan) + [u for u in plan.get("units") or [] if isinstance(u, dict)]:
                w.pop("existing", None)
            plan.pop("start_existing", None)
            buildout.save(build, plan)
    st = statemod.load(build)
    st["buildout_adopted"] = []
    statemod.save(build, st)
    done = sum(removed.values())
    bits = [_n(removed[k], k) for k in ("module", "page", "assignment", "discussion", "quiz") if removed[k]]
    sentence = (f"Started {p['course_name']} fresh: deleted " + (", ".join(bits) or "nothing")
                + (f"; {len(failures)} could not be deleted" if failures else "")
                + f". Backed up first as {p['backup']['name']}.")
    return {"plan": p, "applied": True, "removed": removed, "count": done, "failures": failures,
            "sentence": sentence, "backup": p["backup"]}


__all__ = ["ingest", "load", "summary", "texts", "map_modules", "unit_number", "apply_to_plan", "attach", "topic_from",
           "latest_backup", "clear_plan", "clear", "item_key"]
