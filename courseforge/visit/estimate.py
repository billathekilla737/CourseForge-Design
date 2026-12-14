"""Time estimates: say "about 12 minutes" before a long job starts.

    POST /api/visit/estimate   {course_ids, fix_pdfs}  ->  {seconds, text, basis}

Getting a course ready (core.prepare) writes one line per course to a history
file beside the course folders: how long it took, step by step, and how many
pages and files it found. This reads that file; it never writes it and never
calls Canvas, so it is quick enough to run next to a button.

Per course, from what is known:
  - its file lists are already on this computer: its counts times the time per
    file learned from the history (medians, failed runs and outliers left out,
    PDFs with and without repair kept apart);
  - its lists are not here yet: the typical time per course in the history;
  - no history at all: an honest first guess, said to be one.
"""
from __future__ import annotations

import json
import statistics
from pathlib import Path

from ..a11y.workdir import load_manifest, workdir as a11y_workdir
from ..docs import gateway
from ..pdf import course_pdfs
from ..routing import HTTPError, route
from . import core

MAX_RUNS = 40            # the most recent successful runs learned from
MAX_LINES = 2000         # read no further back than this

# Step names exactly as core.prepare writes them, and what each one counts.
STEPS = {
    "reading the pages": "pages",
    "PowerPoint files": "pptx",
    "Word files": "docx",
    "PDFs": "pdf",
    "the syllabus statements": "syllabus",
}
# A first guess, in seconds, before this computer has done any: per page or
# file, and per course when nothing is known about it.
GUESS_RATE = {"pages": 1.0, "pptx": 6.0, "docx": 4.0, "pdf": 2.0, "pdf_fix": 20.0}
GUESS_FIXED = {"syllabus": 5.0}
GUESS_COURSE = (300.0, 900.0)        # 5 to 15 minutes
# Below this many seconds per page, the pages step did not read anything: the
# pages had been read before and were left as they were.
MIN_PAGE_RATE = 0.05


# ------------------------------------------------------------ the history
def read_history(app, cid) -> list[dict]:
    path = core.history_path(app, cid)
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()[-MAX_LINES:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def good_runs(history: list[dict]) -> list[dict]:
    """Successful runs that took some time, most recent last."""
    runs = []
    for r in history:
        try:
            secs = float(r.get("seconds") or 0)
        except (TypeError, ValueError):
            continue
        if r.get("ok") and secs > 0:
            runs.append(r)
    return runs[-MAX_RUNS:]


def robust_median(values) -> float | None:
    """The median, after leaving out values far from the rest (a laptop that
    slept through a run, a course that was already on this computer)."""
    vals = sorted(float(v) for v in values if v is not None and float(v) >= 0)
    if not vals:
        return None
    if len(vals) >= 3:
        med = statistics.median(vals)
        mad = statistics.median(abs(v - med) for v in vals)
        keep = [v for v in vals
                if (mad == 0 or abs(v - med) <= 3 * 1.4826 * mad)
                and (med == 0 or med / 4 <= v <= med * 4)]
        vals = keep or vals
    return statistics.median(vals)


def _rate_key(step_key: str, fix_pdfs: bool) -> str:
    return "pdf_fix" if step_key == "pdf" and fix_pdfs else step_key


def learn(runs: list[dict]) -> dict:
    """What the history says: seconds per page or file for each step, the time
    a step takes when there is nothing to do in it, the time a whole step
    takes, and the time a whole course takes (with and without PDF repair)."""
    rates: dict[str, list] = {}
    empty: dict[str, list] = {}
    whole: dict[str, list] = {}
    course = {True: [], False: []}
    for r in runs:
        fix = bool(r.get("fix_pdfs"))
        course[fix].append(float(r.get("seconds") or 0))
        counts = r.get("counts") or {}
        for s in r.get("steps") or []:
            key = STEPS.get(s.get("what"))
            if not key or not s.get("ok"):
                continue
            secs = float(s.get("seconds") or 0)
            rk = _rate_key(key, fix)
            whole.setdefault(rk, []).append(secs)
            if key == "syllabus":
                continue
            n = counts.get(key)
            if not isinstance(n, (int, float)):
                continue
            if n <= 0:
                empty.setdefault(rk, []).append(secs)
                continue
            if key == "pages" and secs / n < MIN_PAGE_RATE:
                continue
            rates.setdefault(rk, []).append(secs / n)
    return {"rate": {k: robust_median(v) for k, v in rates.items()},
            "empty": {k: robust_median(v) for k, v in empty.items()},
            "whole": {k: robust_median(v) for k, v in whole.items()},
            "course": {k: robust_median(v) for k, v in course.items() if v},
            "runs": len(runs)}


# ------------------------------------------------------- what is known here
def known_counts(app, cid) -> dict:
    """The counts the prep will meet, where they are already on this computer;
    None where they are not. Pages already read are left as they are by prep,
    so they count as nothing to do."""
    root = Path(app.course_dir(cid))
    out: dict = {}
    for kind_id in core.OFFICE:
        listed = core._read(root / gateway.AREA / kind_id / "files.json") or {}
        out[kind_id] = len(listed.get("files") or []) if listed.get("at") else None
    listed = core._read(root / course_pdfs.AREA / "files.json") or {}
    out["pdf"] = len(listed.get("files") or []) if listed.get("at") else None
    try:
        read = bool(load_manifest(a11y_workdir(root)))
    except Exception:  # noqa: BLE001
        read = False
    out["pages"] = 0 if read else None
    return out


def course_seconds(app, cid, fix_pdfs: bool, model: dict | None) -> tuple[float, str, float, float]:
    """(seconds, how, low, high) for one course. how is 'files', 'typical' or
    'guess'."""
    counts = known_counts(app, cid)
    have_lists = any(counts.get(k) is not None for k in ("pptx", "docx", "pdf"))
    if not model or not model["runs"]:
        if not have_lists:
            return sum(GUESS_COURSE) / 2, "guess", GUESS_COURSE[0], GUESS_COURSE[1]
        total = GUESS_FIXED["syllabus"]
        for key in ("pages", "pptx", "docx", "pdf"):
            n = counts.get(key)
            rk = _rate_key(key, fix_pdfs)
            total += GUESS_RATE[rk] * (n if n is not None else {"pages": 40, "pptx": 5,
                                                                  "docx": 5, "pdf": 5}[key])
        return total, "guess", total * 0.5, total * 2
    if not have_lists:
        typical = model["course"].get(fix_pdfs)
        if typical is None:
            typical = model["course"].get(not fix_pdfs)
            if typical is not None and fix_pdfs:
                typical *= 2                     # repair is the slow part; be generous
        return typical, "typical", typical, typical
    total = model["whole"].get("syllabus") or GUESS_FIXED["syllabus"]
    for key in ("pages", "pptx", "docx", "pdf"):
        n = counts.get(key)
        rk = _rate_key(key, fix_pdfs)
        if n is None:
            step = model["whole"].get(rk)
            if step is None:
                step = GUESS_RATE[rk] * 10
        elif n == 0:
            step = model["empty"].get(rk) or 0.0
        else:
            rate = model["rate"].get(rk)
            step = (rate if rate is not None else GUESS_RATE[rk]) * n
        total += step
    return total, "files", total, total


# ----------------------------------------------------------------- words
def _round(seconds: float) -> tuple[int, str]:
    """A number and its unit, rounded as far as the estimate deserves."""
    s = max(0.0, float(seconds))
    if s < 120:
        return max(10, int(round(s / 10.0)) * 10), "seconds"
    m = s / 60.0
    if m < 10:
        return int(round(m)), "minutes"
    if m < 60:
        return int(round(m / 5.0)) * 5, "minutes"
    return int(round(m / 10.0)) * 10, "minutes"


def say(seconds: float) -> str:
    """'40 seconds', '7 minutes', '25 minutes', '1 hour 20 minutes'."""
    if seconds < 10:
        return "a few seconds"
    n, unit = _round(seconds)
    if unit == "seconds":
        return f"{n} seconds"
    if n < 60:
        return f"{n} minute{'' if n == 1 else 's'}"
    h, m = divmod(n, 60)
    out = f"{h} hour{'' if h == 1 else 's'}"
    return out + (f" {m} minutes" if m else "")


def say_range(low: float, high: float) -> str:
    """'5 to 15 minutes', or one figure when the two round to the same."""
    lo, hi = say(low), say(high)
    if lo == hi:
        return lo
    n_lo, u_lo = _round(low)
    n_hi, u_hi = _round(high)
    if u_lo == u_hi == "minutes" and n_hi < 60:
        return f"{n_lo} to {n_hi} minutes"
    return f"{lo} to {hi}"


def _times(n: int) -> str:
    if n == 1:
        return "the one time"
    if n == 2:
        return "the 2 times"
    return f"the last {n} times"


def estimate(app, course_ids, fix_pdfs: bool = True) -> dict:
    ids = [str(c) for c in course_ids if str(c).strip()]
    if not ids:
        raise ValueError("Pick at least one course.")
    runs = good_runs(read_history(app, ids[0]))
    model = learn(runs) if runs else None
    per, total, low, high = [], 0.0, 0.0, 0.0
    for cid in ids:
        secs, how, lo, hi = course_seconds(app, cid, bool(fix_pdfs), model)
        per.append({"course_id": cid, "seconds": round(secs, 1), "how": how})
        total += secs
        low += lo
        high += hi
    hows = {p["how"] for p in per}
    many = f" for the {len(ids)} courses" if len(ids) > 1 else ""
    if hows == {"guess"}:
        text = (f"Probably {say_range(low, high)}{many}; this computer has not done one yet, "
                "so that is a first guess.")
        method = "first_guess"
    else:
        lead = "About" if len(runs) >= 3 else "Roughly"
        text = f"{lead} {say(total)}{many}, going by {_times(len(runs))} on this computer."
        if "guess" in hows:
            text += " Part of it is a first guess."
        method = "history"
    return {"seconds": round(total, 1), "text": text,
            "basis": {"method": method, "runs": len(runs), "fix_pdfs": bool(fix_pdfs),
                      "courses": per}}


# ------------------------------------------------------------------ route
@route("POST", "/api/visit/estimate", "visit")
def estimate_route(req):
    body = req.body or {}
    ids = body.get("course_ids") or []
    if not isinstance(ids, list):
        ids = [ids]
    try:
        return estimate(req.app, ids, fix_pdfs=body.get("fix_pdfs", True) is not False)
    except ValueError as exc:
        raise HTTPError(400, str(exc)) from None
