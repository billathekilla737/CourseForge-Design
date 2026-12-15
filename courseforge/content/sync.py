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

_APPLYING = threading.local()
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


def _trim_drafts(drafts: list[dict], budget: int = DRAFT_BUDGET) -> dict:
    """Keep unpublished drafts first; drop oldest placed copies if the blob is big."""
    unpublished = [d for d in drafts if d.get("id") and not d.get("placed")]
    placed = [d for d in drafts if d.get("id") and d.get("placed")]
    keep = unpublished + placed
    out = {str(d["id"]): d for d in keep}
    while keep:
        blob = json.dumps(out, sort_keys=True, separators=(",", ":"), default=str)
        if len(blob.encode("utf-8")) <= budget:
            break
        if len(keep) <= len(unpublished) and len(unpublished) <= 1:
            break
        keep.pop()
        out = {str(d["id"]): d for d in keep}
    return out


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
    tmp.replace(path)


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
        listed = {_safe_stem(m.get("id")) for m in plan.get("material") or []
                  if isinstance(m, dict) and m.get("id")}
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


def left_out(build: BuildDir) -> dict:
    """What the plan and the existing record name but this computer does not
    have the words of: on a second PC, what the replica could not carry."""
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
    return {"material": names, "existing": items, "sentence": " ".join(bits)}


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
    files["drafts"] = _trim_drafts(build.drafts())
    files[BUILDOUT] = _pack_buildout(build)
    return {"format": FORMAT, "course_id": str(build.course_id), "files": files}


def apply(build: BuildDir, payload) -> None:
    files = (payload or {}).get("files") if isinstance(payload, dict) else None
    if not isinstance(files, dict):
        return
    _APPLYING.busy = True
    try:
        for name in JSON_FILES:
            if name not in files:
                continue                       # an older sender: it does not speak for this file
            data = files.get(name)
            if data is None:
                if name in DELETABLE:
                    _unlink(build.root / name)
                continue
            build.write_json(build.root / name, data)
        drafts = files.get("drafts") or {}
        if not isinstance(drafts, dict):
            drafts = {}
        seen = set()
        build.drafts_dir.mkdir(parents=True, exist_ok=True)
        for rec in drafts.values():
            if isinstance(rec, dict) and rec.get("id"):
                build.write_json(build.draft_path(rec["id"]), rec)
                seen.add(str(rec["id"]))
        if build.drafts_dir.is_dir():
            for path in list(build.drafts_dir.glob("*.json")):
                rec = build.read_json(path)
                did = str((rec or {}).get("id") or path.stem)
                if did not in seen:
                    try:
                        path.unlink()
                    except OSError:
                        pass
        if BUILDOUT in files:
            _apply_buildout(build, files.get(BUILDOUT))
    finally:
        _APPLYING.busy = False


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


def _public(out: dict, build: BuildDir) -> dict:
    """What the page is told: the result without the payload (it can be
    megabytes and the page does not read it), plus what was not carried."""
    res = {k: v for k, v in (out or {}).items() if k not in ("payload", "remote")}
    note = left_out(build)
    if note["material"] or note["existing"]:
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
    """One look at the build-out's files. A change asks for a (coalesced) push."""
    cid = str(course_id)
    fp = _fingerprint(_build(app, cid))
    with _GUARD:
        info = _WATCHED.setdefault(cid, {"app": app, "fp": fp, "seen": time.monotonic()})
        changed = info["fp"] != fp
        info["fp"] = fp
        if changed:
            info["seen"] = time.monotonic()
    if changed and not getattr(_APPLYING, "busy", False):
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
        p = _PENDING.pop(cid, None)
    if not p:
        return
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
    return push_now(p["app"], cid)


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
    if getattr(_APPLYING, "busy", False):
        return {"did": "skipped", "reason": "applying a replica"}
    sync = _syncer(app)
    if sync is None or not getattr(sync, "enabled", False):
        return {"did": "skipped"}
    cid = str(course_id)
    k = key(cid)
    payload = pack(_build(app, cid), _machine_id(app))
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
    happens QUIET_S after the last save (at most MAX_WAIT_S after the first)."""
    if getattr(_APPLYING, "busy", False):
        return {"did": "skipped", "reason": "applying a replica"}
    if force:
        _cancel(course_id)
        return push_now(app, course_id, force=True)
    sync = _syncer(app)
    if sync is None or not getattr(sync, "enabled", False):
        return {"did": "skipped"}
    watch(app, course_id)
    request(app, course_id)
    return {"did": "scheduled"}


def hydrate(app, course_id) -> dict:
    sync = _syncer(app)
    if sync is None:
        return {"did": "skipped", "reason": "no state syncer"}
    cid = str(course_id)
    build = _build(app, cid)
    watch(app, cid)
    payload = _settled(sync, cid, pack(build, _machine_id(app)))
    last = _last(sync, cid)
    if _empty(payload) and last is not None and not _empty(last) and \
            _side(sync, cid).get("rev") and getattr(sync, "enabled", False):
        # This PC removed everything since it last synced ("Start over" with
        # its drafts): send that first, or the hydrate below would read the
        # empty folder as a new computer and bring the old copy back. If
        # Canvas moved on elsewhere meanwhile, nothing is sent and the newer
        # copy is picked up below.
        push_now(app, cid)
    _mark_unsynced(sync, cid, payload)

    def _apply(body):
        apply(build, body)

    out = sync.hydrate(key(cid), payload, apply=_apply)
    _baseline(app, cid)
    if (out or {}).get("did") in ("in_sync", "sent", "seeded", "picked_up", "diverged"):
        _cancel(cid)                              # the hydrate settled what was waiting
    return _public(out, build)


def resolve(app, course_id, take: str) -> dict:
    """Settle a diverged replica: drafts and the build-out together, one choice."""
    sync = _syncer(app)
    if sync is None:
        raise RuntimeError("no state syncer")
    cid = str(course_id)
    build = _build(app, cid)
    payload = pack(build, _machine_id(app))

    def _apply(body):
        apply(build, body)

    out = sync.resolve(key(cid), take, local_payload=payload, apply=_apply)
    _cancel(cid)
    _baseline(app, cid)
    return _public(out, build)
