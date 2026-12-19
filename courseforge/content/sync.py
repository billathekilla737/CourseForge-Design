"""Pack unpublished Build work into Canvas user files, and hydrate it.

The replica is `courseforge-design/courses/<cid>/build-<cid>.json`, one per
course. It carries:

    drafts/*.json        Claude drafts and the edits on top of them
    state.json           what this tool created in the course
    manifest.json        the saved course plan file
    rubrics.json         the saved rubric definitions
    buildout/plan.json   "Build a whole course": the plan that ties the drafts together
    buildout/sends.json  what each send to Canvas created, so it can be taken back out
    buildout/existing.json      what was already in the course when it was read
    buildout/material/<id>.txt  the words of what the instructor brought
    buildout/existing/<key>.txt the words of what was already in the course

It does not carry `backups/` (the previous syllabus body), `last_push.json` (a
local job result), or a material/existing text that would not fit the budget
below. Nothing here is student data: no roster, no submissions, no grades.

Size. Canvas user files are the designer's own quota (the app's storage bar).
Drafts keep to DRAFT_BUDGET as before. The plan, sends and existing.json are
small and always go. The material and existing texts share TEXT_BUDGET: the
instructor's material first (it cannot be fetched again; the course can be
read again), newest then smallest first, then the existing texts smallest
first. Whatever is not carried is named in the replica under
files.buildout.left_out, and the other PC says which files to add again.

Deletions. A file the sender speaks for but no longer has is sent as null:
manifest.json, rubrics.json, and buildout's plan, sends and existing record
(`buildout: null` when the whole folder is empty). The receiver removes its
copy. A key that is absent (an older CourseForge sent it) is left alone.
state.json is never removed by the replica. Material texts follow the plan: a
text is removed when the incoming plan no longer lists it. Existing texts are
replaced as a set when the incoming record is from a different read.

When it is sent. A draft save calls paths.notify, and the build-out's files are
watched by their modification times (no hook in buildout.py or existing.py).
Either one asks for a push; pushes are coalesced: one upload QUIET_S after the
last change, and at least one every MAX_WAIT_S during a long burst (writing a
whole course). Opening the Build area hydrates, which sends anything waiting.

The payload holds only content (no timestamps, no machine id), so the same
work packs to the same hash on any PC and an unchanged PC is never "dirty".

Drafts. Drafts that do not fit DRAFT_BUDGET are named in `drafts_left_out`
([{id, title}], only present when something was left out). A receiver never
deletes a draft on that list, and never deletes a local draft that no replica
it exchanged has carried (work only this computer has seen): a draft is
removed only when the replica it last sent or took had it and the incoming one
does not. A payload with no "drafts" key has no opinion about drafts.
"""
from __future__ import annotations

import atexit
import json
import re
import threading
import time
from pathlib import Path

from .. import statesync
from .paths import BuildDir
from .. import fsutil

FORMAT = 2
JSON_FILES = ("state.json", "manifest.json", "rubrics.json")
# A missing one of these is sent as null so the other PC removes its copy.
# state.json is the module-wipe safety record: never removed by a replica.
DELETABLE = ("manifest.json", "rubrics.json")
DRAFT_BUDGET = 2_000_000
TEXT_BUDGET = 1_500_000           # bytes of material + existing text in one replica

# The build-out's layout. Mirrors buildout.folder / plan_path / SENDS and
# existing.RECORD / _text_path; tests/test_buildout_sync.py checks they agree.
BUILDOUT = "buildout"
BUILDOUT_JSON = ("plan.json", "sends.json", "existing.json")
MATERIAL = "material"
EXISTING = "existing"

QUIET_S = 10.0                    # upload this long after the last change
MAX_WAIT_S = 60.0                 # but no later than this after the first one
WATCH_S = 5.0                     # how often the build-out's files are looked at
WATCH_IDLE_S = 4 * 3600           # stop watching a course nobody has touched in this long
BACKGROUND = True                 # tests turn the timer and the watcher off
APPLY_RETRY_S = 1.0               # a push that comes due during an apply waits this long
HYDRATE_RETRY_S = 60.0            # after a failed hydrate, do not try Canvas again this soon
HYDRATE_REPEAT_S = 3.0            # a repeat open this soon with nothing changed is not re-read

# Applies in progress, per course folder (str(build.root)), for every thread:
# the watcher and the timers must not pack a half-applied folder.
_APPLY_LOCK = threading.Lock()
_APPLYING: dict[str, int] = {}
_COURSE_LOCKS: dict[str, threading.RLock] = {}
_RECENT: dict[tuple, dict] = {}   # (id(syncer), cid) -> {at, ok, out, content}
_GUARD = threading.RLock()
_PENDING: dict[str, dict] = {}    # cid -> {app, first, timer}
_WATCHED: dict[str, dict] = {}    # cid -> {app, fp, seen}
_WATCHER: dict = {"thread": None}


def key(course_id) -> str:
    return statesync.build_key(course_id)


def _read_json(path: Path):
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, (dict, list)) else None
    except (OSError, ValueError):
        return None


def _unreadable(path: Path) -> bool:
    """There, but not JSON we can read: do not speak for it either way."""
    return path.is_file() and _read_json(path) is None


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _safe_stem(name) -> str:
    """A text file's name as existing._text_path makes it: no path in it."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(name or ""))[:80]


def _cost(text: str) -> int:
    return len(json.dumps(text, ensure_ascii=False).encode("utf-8"))


def _split_drafts(drafts: list[dict], budget: int | None = None) -> tuple[dict, list[dict]]:
    """(drafts that go, [{id, title}] of those left out). Unpublished drafts
    first; the oldest placed copies are dropped first when the blob is big."""
    budget = DRAFT_BUDGET if budget is None else budget
    unpublished = [d for d in drafts if d.get("id") and not d.get("placed")]
    placed = [d for d in drafts if d.get("id") and d.get("placed")]
    keep = unpublished + placed
    dropped: list[dict] = []
    out = {str(d["id"]): d for d in keep}
    while keep:
        blob = json.dumps(out, sort_keys=True, separators=(",", ":"), default=str)
        if len(blob.encode("utf-8")) <= budget:
            break
        if len(keep) <= len(unpublished) and len(unpublished) <= 1:
            break
        dropped.append(keep.pop())
        out = {str(d["id"]): d for d in keep}
    left = sorted(({"id": str(d["id"]), "title": str(d.get("title") or "")} for d in dropped),
                  key=lambda r: r["id"])
    return out, left


def _trim_drafts(drafts: list[dict], budget: int | None = None) -> dict:
    """Keep unpublished drafts first; drop oldest placed copies if the blob is big."""
    return _split_drafts(drafts, budget)[0]


def _left_rows(files) -> list[dict]:
    """A replica's drafts_left_out as [{id, title}] (ids alone are accepted)."""
    rows = (files or {}).get("drafts_left_out") if isinstance(files, dict) else None
    out = []
    for r in rows if isinstance(rows, list) else []:
        did = r.get("id") if isinstance(r, dict) else r
        if isinstance(did, (str, int)) and str(did):
            out.append({"id": str(did), "title": str((r.get("title") if isinstance(r, dict) else "") or "")})
    return out


# ------------------------------------------------------------- applying
def _slot(build: BuildDir) -> str:
    return str(build.root)


def _course_lock(build: BuildDir) -> threading.RLock:
    with _APPLY_LOCK:
        return _COURSE_LOCKS.setdefault(_slot(build), threading.RLock())


def _applying_build(build: BuildDir) -> bool:
    with _APPLY_LOCK:
        return _APPLYING.get(_slot(build), 0) > 0


def _applying(app, course_id) -> bool:
    """Is a replica being written into this course's folder, on any thread?"""
    try:
        return _applying_build(_build(app, course_id))
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------- build-out
def _bo(build: BuildDir) -> Path:
    return build.root / BUILDOUT


def _texts(folder: Path) -> dict[str, Path]:
    if not folder.is_dir():
        return {}
    return {p.stem: p for p in sorted(folder.glob("*.txt")) if p.is_file()}


def _expected_existing(record: dict | None, state: dict | None) -> dict[str, str]:
    """{file stem: what it is} for every existing text the record says was
    read, as existing.ingest writes them."""
    if not isinstance(record, dict):
        return {}
    out: dict[str, str] = {}
    for k, it in (record.get("items") or {}).items():
        if isinstance(it, dict) and it.get("words"):
            out[_safe_stem(k)] = f"{it.get('title') or 'Untitled'} ({it.get('kind') or 'item'})"
    for f in record.get("files") or []:
        if isinstance(f, dict) and f.get("read"):
            out[_safe_stem(f"file_{f.get('id')}")] = f"the file {f.get('name') or f.get('id')}"
    if int(record.get("syllabus_words") or 0) > 20 and not (state or {}).get("buildout_syllabus"):
        out["syllabus"] = "the syllabus"
    return out


def _pack_buildout(build: BuildDir, budget: int | None = None):
    """The build-out section of the replica, or None when there is no build-out."""
    budget = TEXT_BUDGET if budget is None else budget
    base = _bo(build)
    if not base.is_dir():
        return None
    section: dict = {}
    for name in BUILDOUT_JSON:
        path = base / name
        if _unreadable(path):
            continue
        section[name] = _read_json(path)
    material_files = _texts(base / MATERIAL)
    existing_files = _texts(base / EXISTING)
    if all(section.get(n) is None for n in BUILDOUT_JSON) and not material_files \
            and not existing_files and len(section) == len(BUILDOUT_JSON):
        return None

    plan = section.get("plan.json") if isinstance(section.get("plan.json"), dict) else {}
    record = section.get("existing.json") if isinstance(section.get("existing.json"), dict) else None
    left_material: list[dict] = []
    left_existing: list[dict] = []
    # (group, id, label, text): the instructor's material first, newest then smallest.
    rows = [m for m in plan.get("material") or [] if isinstance(m, dict) and m.get("id")]
    cands_m = []
    for m in rows:
        stem = _safe_stem(m["id"])
        text = _read_text(material_files[stem]) if stem in material_files else None
        if text is None:
            left_material.append({"id": str(m["id"]), "name": m.get("name") or "",
                                  "chars": m.get("chars") or 0, "why": "not on this computer"})
            continue
        cands_m.append((m, stem, text))
    cands_m.sort(key=lambda c: len(c[2]))
    cands_m.sort(key=lambda c: str(c[0].get("added_at") or ""), reverse=True)

    expected = _expected_existing(record, _read_json(build.state_path))
    cands_e = []
    for stem, path in existing_files.items():
        text = _read_text(path)
        if text is not None:
            cands_e.append((stem, text))
    cands_e.sort(key=lambda c: (len(c[1]), c[0]))
    for stem, label in sorted(expected.items()):
        if stem not in existing_files:
            left_existing.append({"file": stem, "title": label, "chars": 0,
                                  "why": "not on this computer"})

    used = 0
    material: dict[str, str] = {}
    for m, stem, text in cands_m:
        cost = _cost(text)
        if used + cost <= budget:
            material[stem] = text
            used += cost
        else:
            left_material.append({"id": str(m["id"]), "name": m.get("name") or "",
                                  "chars": len(text), "why": "too large for the Canvas copy"})
    existing: dict[str, str] = {}
    for stem, text in cands_e:
        cost = _cost(text)
        if used + cost <= budget:
            existing[stem] = text
            used += cost
        else:
            left_existing.append({"file": stem, "title": expected.get(stem) or stem,
                                  "chars": len(text), "why": "too large for the Canvas copy"})
    section["material"] = material
    section["existing"] = existing
    left_material.sort(key=lambda r: r["id"])
    left_existing.sort(key=lambda r: r["file"])
    section["left_out"] = {"material": left_material, "existing": left_existing}
    return section


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _write_text(path: Path, text: str) -> None:
    if _read_text(path) == text:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    fsutil.replace(tmp, path)


def _apply_buildout(build: BuildDir, section) -> None:
    base = _bo(build)
    if section is None:                       # the sender has no build-out at all
        for name in BUILDOUT_JSON:
            _unlink(base / name)
        for sub in (MATERIAL, EXISTING):
            for p in _texts(base / sub).values():
                _unlink(p)
        return
    if not isinstance(section, dict):
        return
    local_record = _read_json(base / "existing.json")
    for name in BUILDOUT_JSON:
        if name not in section:
            continue
        data = section[name]
        if data is None:
            _unlink(base / name)
        elif isinstance(data, (dict, list)):
            build.write_json(base / name, data)

    carried = section.get("material") if isinstance(section.get("material"), dict) else {}
    for mid, text in carried.items():
        stem = _safe_stem(mid)
        if stem and isinstance(text, str):
            _write_text(base / MATERIAL / f"{stem}.txt", text)
    if "plan.json" in section:
        plan = section.get("plan.json") if isinstance(section.get("plan.json"), dict) else {}
        rows = plan.get("material") if isinstance(plan.get("material"), list) else []
        listed = {_safe_stem(m.get("id")) for m in rows if isinstance(m, dict) and m.get("id")}
        for stem, p in _texts(base / MATERIAL).items():
            if stem not in listed and stem not in carried:
                _unlink(p)

    carried_e = section.get("existing") if isinstance(section.get("existing"), dict) else {}
    for name, text in carried_e.items():
        stem = _safe_stem(name)
        if stem and isinstance(text, str):
            _write_text(base / EXISTING / f"{stem}.txt", text)
    if "existing.json" in section:
        record = section.get("existing.json")
        if record is None:
            stale = True
        else:
            stale = not isinstance(local_record, dict) or \
                str(local_record.get("at") or "") != str((record or {}).get("at") or "")
        if stale:                              # a different read: its texts are the set
            for stem, p in _texts(base / EXISTING).items():
                if stem not in carried_e:
                    _unlink(p)


def left_out(build: BuildDir, replica=None) -> dict:
    """What the plan and the existing record name but this computer does not
    have the words of: on a second PC, what the replica could not carry.

    Also the drafts: `drafts` are drafts here too large for the Canvas copy
    (another PC will not get them); `drafts_elsewhere` are drafts the last
    replica this PC sent or took (`replica`) says it left out and that this
    computer does not have."""
    base = _bo(build)
    plan = _read_json(base / "plan.json")
    material_files = _texts(base / MATERIAL)
    names = []
    if isinstance(plan, dict):
        for m in plan.get("material") or []:
            if isinstance(m, dict) and m.get("id") and _safe_stem(m["id"]) not in material_files:
                names.append(m.get("name") or str(m["id"]))
    record = _read_json(base / "existing.json")
    existing_files = _texts(base / EXISTING)
    items = [label for stem, label in sorted(_expected_existing(record, _read_json(build.state_path)).items())
             if stem not in existing_files]
    bits = []
    if names:
        n = len(names)
        total = len([m for m in (plan or {}).get("material") or [] if isinstance(m, dict)])
        bits.append(f"{n} of the instructor's {total} files {'was' if n == 1 else 'were'} not carried "
                    f"over to this computer ({', '.join(names[:6])}{', ...' if n > 6 else ''}): "
                    "add them again here.")
    if items:
        n = len(items)
        bits.append(f"The words of {n} {'item' if n == 1 else 'items'} already in the course "
                    f"{'was' if n == 1 else 'were'} not carried over: read the course again here to get "
                    f"{'it' if n == 1 else 'them'} back.")

    local = build.drafts()
    _, left = _split_drafts(local)
    here = [r["title"] or r["id"] for r in left]
    have = {str(d.get("id")) for d in local}
    elsewhere = [r["title"] or r["id"] for r in _left_rows((replica or {}).get("files")
                                                           if isinstance(replica, dict) else None)
                 if r["id"] not in have]
    if here:
        n = len(here)
        bits.append(f"{n} {'draft is' if n == 1 else 'drafts are'} too large for the Canvas copy and "
                    f"{'stays' if n == 1 else 'stay'} only on this computer "
                    f"({', '.join(here[:6])}{', ...' if n > 6 else ''}): another computer will not "
                    f"see {'it' if n == 1 else 'them'} until {'it is' if n == 1 else 'they are'} sent "
                    "to the course or other drafts are deleted.")
    if elsewhere:
        n = len(elsewhere)
        bits.append(f"{n} {'draft' if n == 1 else 'drafts'} from another computer "
                    f"{'was' if n == 1 else 'were'} too large to carry over "
                    f"({', '.join(elsewhere[:6])}{', ...' if n > 6 else ''}): "
                    f"{'it is' if n == 1 else 'they are'} still on that computer.")
    return {"material": names, "existing": items, "drafts": here,
            "drafts_elsewhere": elsewhere, "sentence": " ".join(bits)}


# ----------------------------------------------------------------- the blob
def pack(build: BuildDir, machine_id: str = "") -> dict:
    """The replica's payload. Content only: `machine_id` is accepted for older
    callers and not stored, so the same work hashes the same on every PC."""
    files: dict = {}
    for name in JSON_FILES:
        path = build.root / name
        data = _read_json(path)
        if data is not None:
            files[name] = data
        elif name in DELETABLE and not _unreadable(path):
            files[name] = None
    kept, left = _split_drafts(build.drafts())
    files["drafts"] = kept
    if left:                                   # absent when nothing was left out: same hash as before
        files["drafts_left_out"] = left
    files[BUILDOUT] = _pack_buildout(build)
    return {"format": FORMAT, "course_id": str(build.course_id), "files": files}


def _draft_ids(payload) -> set[str]:
    files = (payload or {}).get("files") if isinstance(payload, dict) else None
    drafts = (files or {}).get("drafts") if isinstance(files, dict) else None
    return {str(k) for k in drafts} if isinstance(drafts, dict) else set()


def apply(build: BuildDir, payload, known: set | None = None) -> None:
    """Write a replica into this course's folder.

    The whole payload is checked first and bad entries skipped, so a malformed
    replica never leaves the folder half-written. `known` is the set of draft
    ids the replica this PC last sent or took carried: a local draft outside it
    is work no replica has seen and is kept. None (resolve, take the Canvas
    copy) means the replica is the whole set. A draft the replica names in
    drafts_left_out is never removed."""
    files = (payload or {}).get("files") if isinstance(payload, dict) else None
    if not isinstance(files, dict):
        return
    # ---- decide everything before writing anything
    json_ops: list[tuple[str, object]] = []
    for name in JSON_FILES:
        if name not in files:
            continue                           # an older sender: it does not speak for this file
        data = files.get(name)
        if data is None:
            if name in DELETABLE:
                json_ops.append((name, None))
        elif isinstance(data, (dict, list)):
            json_ops.append((name, data))
    incoming = files.get("drafts")
    speaks = isinstance(incoming, dict)        # no "drafts" key: no opinion about drafts
    writes: dict[str, tuple[Path, dict]] = {}
    removes: list[Path] = []
    if speaks:
        for rec in incoming.values():
            if not isinstance(rec, dict) or not isinstance(rec.get("id"), (str, int)) or not str(rec["id"]):
                continue
            try:
                path = build.draft_path(rec["id"])
            except (ValueError, TypeError):
                continue                       # an id that cleans to nothing
            writes[path.name] = (path, rec)
        protect = set()
        for r in _left_rows(files):
            protect.add(r["id"])
            try:
                protect.add(build.draft_path(r["id"]).name)
            except (ValueError, TypeError):
                pass
        if build.drafts_dir.is_dir():
            for path in sorted(build.drafts_dir.glob("*.json")):
                if path.name in writes or path.name in protect:
                    continue
                rec = build.read_json(path)
                did = str((rec or {}).get("id") or path.stem) if isinstance(rec, dict) else path.stem
                if did in protect:
                    continue
                if known is not None and did not in known:
                    continue                   # never carried by a replica: local work
                removes.append(path)
    section = files.get(BUILDOUT, False)
    do_buildout = BUILDOUT in files and (section is None or isinstance(section, dict))

    # ---- then write
    slot = _slot(build)
    with _APPLY_LOCK:
        _APPLYING[slot] = _APPLYING.get(slot, 0) + 1
    try:
        with _course_lock(build):
            for name, data in json_ops:
                if data is None:
                    _unlink(build.root / name)
                else:
                    build.write_json(build.root / name, data)
            if writes:
                build.drafts_dir.mkdir(parents=True, exist_ok=True)
            for path, rec in writes.values():
                build.write_json(path, rec)
            for path in removes:
                _unlink(path)
            if do_buildout:
                _apply_buildout(build, section)
    finally:
        with _APPLY_LOCK:
            n = _APPLYING.get(slot, 0) - 1
            if n > 0:
                _APPLYING[slot] = n
            else:
                _APPLYING.pop(slot, None)


def _empty(payload) -> bool:
    files = (payload or {}).get("files") if isinstance(payload, dict) else None
    if not isinstance(files, dict):
        return True
    return all(v in (None, "", {}, []) for v in files.values())


def _content(payload) -> dict:
    """What a payload says, without the keys older ones carried that changed by
    themselves (a timestamp, a machine id) and without null placeholders."""
    files = (payload or {}).get("files") if isinstance(payload, dict) else None
    return {k: v for k, v in (files or {}).items() if v is not None}


# ---------------------------------------------------------------- the app
def _syncer(app):
    return getattr(app, "state_sync", None)


def _machine_id(app) -> str:
    return str((getattr(app, "machine", None) or {}).get("id") or "")


def _build(app, course_id) -> BuildDir:
    return BuildDir(app.course_dir(course_id), course_id)


def _last(sync, course_id):
    """The payload this PC last sent or took (statesync keeps it locally)."""
    blob = getattr(sync, "_local_blob", None)
    if not callable(blob):
        return None
    try:
        last = json.loads(blob(key(course_id)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return last if isinstance(last, dict) else None


def _settled(sync, course_id, payload) -> dict:
    """The last payload this PC sent or took, when the work has not changed
    since: its hash is the one on record, so an unchanged PC is not dirty even
    after the payload's shape changed (an upgrade)."""
    last = _last(sync, course_id)
    if last is not None and _content(last) == _content(payload):
        return last
    return payload


def _side(sync, course_id) -> dict:
    try:
        return statesync.load_sidecar(sync.root, key(course_id)) or {}
    except Exception:  # noqa: BLE001
        return {}


def _mark_unsynced(sync, course_id, payload) -> None:
    """Work here that has never been to Canvas is local work: if Canvas holds a
    different copy, that is a choice for the designer, not a silent pull."""
    if _empty(payload) or _side(sync, course_id):
        return
    try:
        statesync.save_sidecar(sync.root, key(course_id),
                               {"rev": 0, "sha256": "unsynced", "sent_at": "", "machine": ""})
    except OSError:
        pass


def _public(out: dict, build: BuildDir, replica=None) -> dict:
    """What the page is told: the result without the payload (it can be
    megabytes and the page does not read it), plus what was not carried
    (build-out texts and drafts, under buildout_left_out)."""
    res = {k: v for k, v in (out or {}).items() if k not in ("payload", "remote")}
    note = left_out(build, replica)
    if note["material"] or note["existing"] or note["drafts"] or note["drafts_elsewhere"]:
        res["buildout_left_out"] = note
    return res


def _fingerprint(build: BuildDir) -> tuple:
    base = _bo(build)
    rows = []
    for name in BUILDOUT_JSON:
        try:
            st = (base / name).stat()
            rows.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    for sub in (MATERIAL, EXISTING):
        for stem, p in _texts(base / sub).items():
            try:
                st = p.stat()
                rows.append((f"{sub}/{stem}", st.st_mtime_ns, st.st_size))
            except OSError:
                pass
    return tuple(rows)


def _baseline(app, course_id) -> None:
    cid = str(course_id)
    with _GUARD:
        info = _WATCHED.get(cid)
        if info is not None:
            info["fp"] = _fingerprint(_build(app, cid))


def watch(app, course_id) -> None:
    """Notice the build-out's files changing for this course from now on."""
    cid = str(course_id)
    with _GUARD:
        info = _WATCHED.get(cid)
        if info is None:
            _WATCHED[cid] = {"app": app, "fp": _fingerprint(_build(app, cid)),
                             "seen": time.monotonic()}
        else:
            info["app"] = app
            info["seen"] = time.monotonic()
        if BACKGROUND and not (_WATCHER["thread"] and _WATCHER["thread"].is_alive()):
            t = threading.Thread(target=_watch_loop, daemon=True, name="build-sync-watch")
            _WATCHER["thread"] = t
            t.start()


def check(app, course_id) -> bool:
    """One look at the build-out's files. A change asks for a (coalesced) push.
    Not while a replica is being applied: the next look after it (hydrate and
    resolve reset the baseline) sees only real changes."""
    cid = str(course_id)
    if _applying(app, cid):
        return False
    fp = _fingerprint(_build(app, cid))
    with _GUARD:
        info = _WATCHED.setdefault(cid, {"app": app, "fp": fp, "seen": time.monotonic()})
        changed = info["fp"] != fp
        info["fp"] = fp
        if changed:
            info["seen"] = time.monotonic()
    if changed:
        request(app, cid)
    return changed


def _watch_loop() -> None:
    while True:
        time.sleep(WATCH_S)
        if not BACKGROUND:
            return
        now = time.monotonic()
        for cid, info in list(_WATCHED.items()):
            if now - info.get("seen", now) > WATCH_IDLE_S and cid not in _PENDING:
                with _GUARD:
                    _WATCHED.pop(cid, None)
                continue
            try:
                check(info["app"], cid)
            except Exception:  # noqa: BLE001 -- a watcher must not die
                pass


def request(app, course_id) -> None:
    """Ask for a push. Many asks in a burst become one upload."""
    cid = str(course_id)
    with _GUARD:
        now = time.monotonic()
        p = _PENDING.get(cid)
        if p is None:
            p = _PENDING[cid] = {"app": app, "first": now, "timer": None}
        p["app"] = app
        if p.get("timer") is not None:
            p["timer"].cancel()
            p["timer"] = None
        if BACKGROUND:
            wait = max(0.0, min(QUIET_S, p["first"] + MAX_WAIT_S - now))
            if _applying(app, cid):
                wait = max(wait, APPLY_RETRY_S)    # _fire waits for the apply to finish
            t = threading.Timer(wait, _fire, args=(cid,))
            t.daemon = True
            p["timer"] = t
            t.start()


def pending(course_id) -> bool:
    return str(course_id) in _PENDING


def _cancel(course_id) -> None:
    with _GUARD:
        p = _PENDING.pop(str(course_id), None)
        if p and p.get("timer") is not None:
            p["timer"].cancel()


def _fire(cid: str) -> None:
    with _GUARD:
        p = _PENDING.get(cid)
        if not p:
            return
        if _applying(p["app"], cid):
            # A replica is being written: packing now would send half of it.
            # Keep the request and look again shortly.
            if BACKGROUND:
                t = threading.Timer(APPLY_RETRY_S, _fire, args=(cid,))
                t.daemon = True
                p["timer"] = t
                t.start()
            return
        _PENDING.pop(cid, None)
    try:
        out = push_now(p["app"], cid)
    except Exception:  # noqa: BLE001
        out = {"did": "error"}
    if out.get("did") == "error":
        sync = _syncer(p["app"])
        if sync is not None:
            try:
                sync.mark(key(cid))
            except Exception:  # noqa: BLE001
                pass


def flush(course_id) -> dict | None:
    """Send what is waiting for this course now (tests; shutdown)."""
    cid = str(course_id)
    with _GUARD:
        p = _PENDING.pop(cid, None)
        if p and p.get("timer") is not None:
            p["timer"].cancel()
    if not p:
        return None
    out = push_now(p["app"], cid)
    if out.get("reason") == "applying a replica":
        request(p["app"], cid)                 # not sent: keep it waiting
    return out


def _flush_all(budget: float = 8.0) -> None:
    """On the way out: send what is still waiting, so a change made in the last
    few seconds before the window is closed reaches the other PC. Bounded, so a
    slow network cannot hold the program open; what does not make it is sent
    the next time Build is opened here (hydrate sees it was never sent)."""
    if not BACKGROUND:
        return
    with _GUARD:
        cids = list(_PENDING)
    if not cids:
        return

    def one(cid):
        try:
            flush(cid)
        except Exception:  # noqa: BLE001 -- leaving must not fail
            pass

    threads = [threading.Thread(target=one, args=(c,), daemon=True, name="build-sync-flush") for c in cids]
    for t in threads:
        t.start()
    deadline = time.monotonic() + budget
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))


atexit.register(_flush_all)


def push_now(app, course_id, force: bool = False) -> dict:
    """Upload this course's replica now, unless it already holds this work."""
    cid = str(course_id)
    build = _build(app, cid)
    if _applying_build(build):
        return {"did": "skipped", "reason": "applying a replica"}
    sync = _syncer(app)
    if sync is None or not getattr(sync, "enabled", False):
        return {"did": "skipped"}
    k = key(cid)
    with _course_lock(build):                  # never pack a half-applied folder
        payload = pack(build, _machine_id(app))
    payload = _settled(sync, cid, payload)
    side = _side(sync, cid)
    if not force and side.get("sha256") and statesync._digest(payload) == side.get("sha256"):
        return {"did": "in_sync"}
    _mark_unsynced(sync, cid, payload)
    try:
        if _empty(payload) and not force:
            # Everything here was removed. Only send that if Canvas has not
            # moved on elsewhere since this PC last sent or took a copy.
            remote = statesync.pull(app.client, k, statesync.folder_for(k))
            if remote is not None and int(remote.get("rev") or 0) > int(side.get("rev") or 0) \
                    and (remote.get("sha256") or "") != (side.get("sha256") or ""):
                return {"did": "diverged", "reason": "Canvas has newer work from another computer",
                        "remote_machine": (remote.get("machine") or {}).get("name") or ""}
        out = sync.put(k, payload, force=force)
        return {kk: v for kk, v in (out or {}).items() if kk != "payload"}
    except statesync.Conflict as exc:
        return {"did": "diverged", "reason": str(exc),
                "remote_machine": ((exc.remote or {}).get("machine") or {}).get("name") or ""}
    except Exception as exc:  # noqa: BLE001
        sync.mark(k)
        return {"did": "error", "reason": f"{type(exc).__name__}: {exc}"}


def push(app, course_id, force: bool = False) -> dict:
    """paths.on_change lands here after a draft save. Coalesced: the upload
    happens QUIET_S after the last save (at most MAX_WAIT_S after the first).
    A save while a replica is being applied is scheduled, not dropped: the
    timer waits until the apply is over."""
    if force:
        if _applying(app, course_id):
            return {"did": "skipped", "reason": "applying a replica"}
        _cancel(course_id)
        return push_now(app, course_id, force=True)
    sync = _syncer(app)
    if sync is None or not getattr(sync, "enabled", False):
        return {"did": "skipped"}
    watch(app, course_id)
    request(app, course_id)
    return {"did": "scheduled"}


class _ChangedMeanwhile(Exception):
    """Local work changed between packing it and applying Canvas's copy."""


def _content_hash(payload) -> str:
    return statesync._digest(_content(payload))


def _hydrate_once(app, sync, cid: str, build: BuildDir, payload) -> dict:
    side = _side(sync, cid)
    if _empty(payload) and side.get("rev") and getattr(sync, "enabled", False) and \
            (side.get("sha256") or "") not in ("", "unsynced", statesync._digest(payload)):
        # This PC removed everything since it last synced ("Start over" with
        # its drafts): send that first, or the hydrate below would read the
        # empty folder as a new computer and bring the old copy back. If
        # Canvas moved on elsewhere meanwhile, nothing is sent and the newer
        # copy is picked up below. If the send fails (no network, Canvas
        # writes locked), nothing is pulled this time either. (The sidecar,
        # not the local blob, says what was last synced: a failed put still
        # writes the blob.)
        sent = push_now(app, cid)
        if (sent or {}).get("did") not in ("sent", "in_sync", "diverged"):
            request(app, cid)
            why = (sent or {}).get("reason") or (sent or {}).get("did") or "not sent"
            return {"did": "error", "key": key(cid),
                    "reason": f"the emptied Build area could not be sent to Canvas ({why}); "
                              "nothing was taken from Canvas"}
    _mark_unsynced(sync, cid, payload)
    known = _draft_ids(_last(sync, cid))

    def _apply(body):
        with _course_lock(build):
            # A draft or plan saved (another tab) after `payload` was packed is
            # unsent work: do not overwrite it with Canvas's copy.
            if _content(pack(build, _machine_id(app))) != _content(payload):
                raise _ChangedMeanwhile()
            apply(build, body, known=known)

    return sync.hydrate(key(cid), payload, apply=_apply)


def hydrate(app, course_id, force: bool = False) -> dict:
    """Send or take this course's replica. Throttled: after a failed attempt
    Canvas is not tried again for HYDRATE_RETRY_S (the error is returned at
    once), and a repeat within HYDRATE_REPEAT_S with no local change returns
    the last result. `force` (and resolve) bypass that."""
    sync = _syncer(app)
    if sync is None:
        return {"did": "skipped", "reason": "no state syncer"}
    cid = str(course_id)
    build = _build(app, cid)
    watch(app, cid)
    slot = (id(sync), cid)
    seen = None if force else _RECENT.get(slot)
    if seen and not seen["ok"] and time.monotonic() - seen["at"] < HYDRATE_RETRY_S:
        return dict(seen["out"])

    out = None
    payload = None
    for attempt in range(3):
        with _course_lock(build):
            payload = _settled(sync, cid, pack(build, _machine_id(app)))
        if attempt == 0 and seen and seen["ok"] and \
                time.monotonic() - seen["at"] < HYDRATE_REPEAT_S and \
                seen["content"] == _content_hash(payload):
            return dict(seen["out"])
        try:
            out = _hydrate_once(app, sync, cid, build, payload)
            break
        except _ChangedMeanwhile:
            continue                              # read again with what is here now
    if out is None:
        # Saves kept landing while Canvas was read: keep them, send them later.
        request(app, cid)
        out = {"did": "skipped", "key": key(cid),
               "reason": "work was being saved here while Canvas was read; it is kept and will be sent"}
    _baseline(app, cid)
    if (out or {}).get("did") in ("in_sync", "sent", "seeded", "picked_up", "diverged"):
        _cancel(cid)                              # the hydrate settled what was waiting
    res = _public(out, build, _last(sync, cid))
    after = out.get("payload") if isinstance(out.get("payload"), dict) else payload
    _RECENT[slot] = {"at": time.monotonic(), "ok": res.get("did") != "error",
                     "out": dict(res), "content": _content_hash(after)}
    return res


def resolve(app, course_id, take: str) -> dict:
    """Settle a diverged replica: drafts and the build-out together, one choice."""
    sync = _syncer(app)
    if sync is None:
        raise RuntimeError("no state syncer")
    cid = str(course_id)
    build = _build(app, cid)
    _RECENT.pop((id(sync), cid), None)        # the next open reads Canvas again
    with _course_lock(build):
        payload = pack(build, _machine_id(app))

    def _apply(body):
        apply(build, body)                    # the designer chose Canvas's copy as the set

    out = sync.resolve(key(cid), take, local_payload=payload, apply=_apply)
    _cancel(cid)
    _baseline(app, cid)
    return _public(out, build, _last(sync, cid))
