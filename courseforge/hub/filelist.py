"""The course's file list, read when a course is opened.

Word, PowerPoint, PDFs and the two find-and-replace tabs each kept their own
list of the course's files and each had to be told to read it: a designer
opened a course and every tab said "nothing listed yet". Opening a course now
reads the course's Files once, in the background, and fills every list from
that one read. Names, sizes and folders only: nothing is downloaded and
nothing is written to Canvas.

It never gets in the way of work. It does not run while any job is running,
it leaves the PDF list alone while a PDF job holds that folder, and when
Canvas cannot be read it says nothing on the tabs (their own Refresh file
list still says why when pressed).
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

FRESH_S = 15 * 60            # a list this young is not read again on its own
RETRY_S = 60                 # after a failed read, not again for this long

_LOCK = threading.Lock()
_RUNS: dict = {}             # (Canvas address, course id) -> the latest run


def _key(app, cid) -> tuple:
    return (str(getattr(getattr(app, "cfg", None), "base_url", "") or ""), str(cid))


def _age_s(stamp) -> float | None:
    """Seconds since an ISO time, or None when it is not one."""
    if not stamp:
        return None
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.astimezone()
    return max(0.0, (datetime.now(timezone.utc) - when).total_seconds())


def listed_at(app, cid) -> dict:
    """When each list was last read: {"pptx": iso|None, ..., "pdf": iso|None}."""
    from ..docs import gateway
    from ..pdf import course_pdfs
    out = {}
    for kind in gateway.KINDS.values():
        out[kind.id] = (gateway.listed_files(app, cid, kind) or {}).get("at")
    out["pdf"] = (course_pdfs.listed(app, cid) or {}).get("at")
    return out


def fresh(app, cid) -> bool:
    """Every list has been read, and none is older than FRESH_S."""
    ages = [_age_s(at) for at in listed_at(app, cid).values()]
    return all(a is not None and a < FRESH_S for a in ages)


def _course_files(client, cid, tick) -> list:
    """The course's files, telling `tick` how many have arrived when the
    client can say (the real one can; a stand-in may not)."""
    import inspect
    try:
        counts = "on_progress" in inspect.signature(client.course_files).parameters
    except (TypeError, ValueError):
        counts = False
    return client.course_files(cid, on_progress=tick) if counts else client.course_files(cid)


def read_all(app, cid, progress: dict | None = None) -> dict:
    """One read of the course's Files; every list is filled from it.
    `progress` is kept up to date as it goes: {"stage", "seen"}."""
    from ..docs import gateway
    from ..pdf import course_pdfs
    from ..pdf import routes as pdf_routes
    progress = progress if progress is not None else {}
    progress.update(stage="files", seen=0)
    raw = _course_files(app.content, cid, lambda n: progress.update(seen=int(n)))
    progress.update(stage="folders", seen=len(raw))
    folders = gateway.folder_names(app, cid)
    progress.update(stage="saving")
    kinds = {}
    for kind in gateway.KINDS.values():
        kinds[kind.id] = gateway.store_listing(app, cid, kind, raw, folders)["listed"]
    # A PDF job reads its list as it goes: leave that list alone until it is done.
    if not pdf_routes._busy(str(cid)):
        kinds["pdf"] = course_pdfs.store_listing(app, cid, raw, folders)["listed"]
    return {"total": len(raw), "kinds": kinds}


def _jobs_running(app) -> int:
    try:
        return int(app.jobs.count_running())
    except Exception:  # noqa: BLE001
        return 0


def status(app, cid) -> dict:
    with _LOCK:
        run = dict(_RUNS.get(_key(app, cid)) or {})
    thread = run.get("thread")
    return {"course_id": str(cid), "running": bool(thread is not None and thread.is_alive()),
            "listed_at": listed_at(app, cid), "fresh": fresh(app, cid),
            "error": run.get("error") or "", "result": run.get("result"),
            "progress": dict(run.get("progress") or {})}


def start(app, cid, force: bool = False) -> dict:
    """Read the lists in the background if they are missing or old. Answers at
    once: {"started", "running", "fresh", "busy", ...}."""
    key = _key(app, cid)
    with _LOCK:
        run = _RUNS.get(key) or {}
        thread = run.get("thread")
        if thread is not None and thread.is_alive():
            return {**_quiet_status(app, cid, run), "started": False, "running": True}
        if not force:
            if fresh(app, cid):
                return {**_quiet_status(app, cid, run), "started": False, "running": False}
            if run.get("error") and time.monotonic() - run.get("ended", 0.0) < RETRY_S:
                return {**_quiet_status(app, cid, run), "started": False, "running": False}
        if _jobs_running(app):
            return {**_quiet_status(app, cid, run), "started": False, "running": False, "busy": True}
        run = {"error": "", "result": None, "ended": 0.0, "progress": {"stage": "files", "seen": 0}}

        def work():
            try:
                run["result"] = read_all(app, cid, run["progress"])
            except Exception as exc:  # noqa: BLE001 -- a background read never breaks a page
                from .. import canvas_files
                try:
                    run["error"] = canvas_files.classify_failure(exc, "list")["sentence"]
                except Exception:  # noqa: BLE001
                    run["error"] = "The course's file list could not be read from Canvas."
            finally:
                run["ended"] = time.monotonic()
        run["thread"] = threading.Thread(target=work, daemon=True, name="course-file-list")
        _RUNS[key] = run
        run["thread"].start()
    return {**_quiet_status(app, cid, run), "started": True, "running": True}


def _quiet_status(app, cid, run: dict) -> dict:
    return {"course_id": str(cid), "listed_at": listed_at(app, cid), "fresh": fresh(app, cid),
            "error": run.get("error") or "", "result": run.get("result"),
            "progress": dict(run.get("progress") or {})}


def wait(app, cid, timeout: float = 30.0) -> None:
    """For tests: until the background read has finished."""
    with _LOCK:
        thread = (_RUNS.get(_key(app, cid)) or {}).get("thread")
    if thread is not None:
        thread.join(timeout)
