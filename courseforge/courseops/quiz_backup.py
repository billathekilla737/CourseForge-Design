"""Back up a Classic Quiz inside its course as a new, unpublished quiz.

Ported from Backup-CanvasQuiz.ps1. Canvas refuses to duplicate quiz-backed
assignments (gotcha 5), so the copy is built by hand: a new quiz carrying the
same settings, then every question re-posted. The READ shape of an answer is
not the WRITE shape (gotcha 6); `question_read_to_write` does that mapping.

The copy is always created unpublished, whatever the source's state. The
result is verified through /questions (count and points), because an
unpublished quiz object reports stale totals on GET (gotcha 3).

Question groups ("pick 5 of 20") are kept: each group the questions name
(`quiz_group_id`) is read, recreated in the copy with the same name, pick
count and points, and its questions are created inside it. The copy is then
checked group by group. A group that cannot be read or recreated is copied as
fixed questions and the result says exactly that; it is never "checked".
Known gap: a group drawn from a question bank has no questions in the quiz,
so nothing names it and it cannot be seen or copied from here.
"""
from __future__ import annotations

from collections import Counter

from .. import ledger
from ..canvas_content import ContentOps
from .common import (AREA, Gate, Log, Refused, append_history, area_dir, course_label,
                     load_json, now_iso, plural, quiet_log)

HISTORY = "quiz-backups.json"
TITLE_PREFIX = "BACKUP"
NOTE = "<p><strong>Unpublished backup</strong> of the original quiz, kept for reference.</p>"
COPIED_SETTINGS = ("quiz_type", "shuffle_answers", "allowed_attempts", "scoring_policy",
                   "one_question_at_a_time", "cant_go_back", "hide_results", "time_limit",
                   "access_code", "ip_filter", "require_lockdown_browser")


def backup_title(title: str | None, prefix: str = TITLE_PREFIX) -> str:
    return f"{prefix} {title or 'quiz'}".strip()


def backup_settings(src: dict, prefix: str = TITLE_PREFIX) -> dict:
    """The fields the new quiz is created with. `published` is always False."""
    out = {"title": backup_title(src.get("title"), prefix), "published": False,
           "description": NOTE + (src.get("description") or "")}
    for key in COPIED_SETTINGS:
        value = src.get(key)
        if value is None:
            continue
        if key in ("access_code", "ip_filter") and not value:
            continue
        out[key] = value
    return out


def questions_to_write(questions: list[dict]) -> list[dict]:
    """READ shape -> WRITE shape for every question; matching answers get the
    full weight the script gave them, since Canvas returns none for those."""
    out = []
    for q in questions:
        w = ContentOps.question_read_to_write(q)
        if q.get("question_type") == "matching_question":
            for a in w.get("answers") or []:
                a.setdefault("answer_weight", 100)
        if q.get("question_type") == "text_only_question":
            w.pop("answers", None)
        out.append(w)
    return out


def _points(questions: list[dict]) -> float:
    total = 0.0
    for q in questions:
        try:
            total += float(q.get("points_possible") or 0)
        except (TypeError, ValueError):
            pass
    return round(total, 2)


def _num(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def group_ids(questions: list[dict]) -> list[str]:
    """The question groups the quiz uses, in the order their questions appear.
    Canvas has no list of a quiz's groups; the questions name them."""
    out: list[str] = []
    for q in questions:
        gid = q.get("quiz_group_id")
        if gid not in (None, "") and str(gid) not in out:
            out.append(str(gid))
    return out


def read_groups(c, course_id, quiz_id, questions: list[dict]) -> dict:
    """{group id: {name, pick_count, question_points, questions, error}}."""
    groups: dict[str, dict] = {}
    for gid in group_ids(questions):
        members = sum(1 for q in questions if str(q.get("quiz_group_id") or "") == gid)
        try:
            g = c.quiz_group(course_id, quiz_id, gid) or {}
            groups[gid] = {"name": g.get("name") or "Question group",
                           "pick_count": int(g.get("pick_count") or 0) or members,
                           "question_points": g.get("question_points"),
                           "questions": members, "error": None}
        except Exception as exc:  # noqa: BLE001
            from ..routing import error_text
            groups[gid] = {"name": "a question group", "pick_count": None, "question_points": None,
                           "questions": members, "error": error_text(exc)}
    return groups


def effective_points(questions: list[dict], groups: dict) -> float:
    """What the quiz is worth to a student: every ungrouped question, plus
    pick_count x points for each group."""
    total = 0.0
    for q in questions:
        if str(q.get("quiz_group_id") or "") not in groups:
            total += _num(q.get("points_possible"))
    for gid, g in groups.items():
        if g.get("pick_count") is None:
            total += sum(_num(q.get("points_possible")) for q in questions
                         if str(q.get("quiz_group_id") or "") == gid)
            continue
        pts = g.get("question_points")
        if pts is None:
            pts = max((_num(q.get("points_possible")) for q in questions
                       if str(q.get("quiz_group_id") or "") == gid), default=0.0)
        total += int(g["pick_count"]) * _num(pts)
    return round(total, 2)


def groups_text(groups: dict) -> str:
    """'2 question groups (pick 5 of 20, pick 2 of 4)'."""
    if not groups:
        return ""
    picks = [f"pick {g['pick_count']} of {g['questions']}" if g.get("pick_count") else
             f"{g['questions']} questions" for g in groups.values()]
    return f"{plural(len(groups), 'question group')} ({', '.join(picks)})"


def quizzes(app, course_id) -> list[dict]:
    rows = []
    for q in app.content.quizzes_content(course_id):
        rows.append({"id": q.get("id"), "title": q.get("title"), "quiz_type": q.get("quiz_type"),
                     "published": q.get("published"), "question_count": q.get("question_count"),
                     "points_possible": q.get("points_possible"), "html_url": q.get("html_url"),
                     "is_backup": str(q.get("title") or "").startswith(TITLE_PREFIX + " ")})
    return rows


def plan(app, course_id, quiz_id) -> dict:
    """What a backup of this quiz would create. Reads only."""
    c = app.content
    src = c.quiz_content(course_id, quiz_id) or {}
    questions = c.quiz_questions(course_id, quiz_id)
    groups = read_groups(c, course_id, quiz_id, questions)
    types = Counter(q.get("question_type") or "?" for q in questions)
    return {"source": {"id": src.get("id"), "title": src.get("title"), "quiz_type": src.get("quiz_type"),
                       "published": src.get("published"), "html_url": src.get("html_url"),
                       "questions": len(questions), "points": effective_points(questions, groups),
                       "types": dict(types), "groups": list(groups.values())},
            "target": backup_settings(src),
            "questions": len(questions),
            "refusal": None if questions else "This quiz has no questions, so there is nothing to back up."}


def backup(app, course_id, quiz_id, gate: Gate, log: Log = quiet_log, prefix: str = TITLE_PREFIX) -> dict:
    """Create the unpublished copy, recreate its question groups, re-post
    every question into its group, verify, ledger."""
    from ..routing import error_text
    c = app.content
    course = c.course_detail(course_id) or {}
    label = course_label(course, course_id)
    src = c.quiz_content(course_id, quiz_id) or {}
    questions = c.quiz_questions(course_id, quiz_id)
    if not questions:
        raise Refused("This quiz has no questions, so there is nothing to back up.")
    settings = backup_settings(src, prefix)
    writes = questions_to_write(questions)
    groups = read_groups(c, course_id, quiz_id, questions)
    src_points = effective_points(questions, groups)

    with_groups = f", including {groups_text(groups)}," if groups else ""
    sentence = (f"Create an unpublished quiz named {settings['title']} in {label}, a copy of "
                f"{src.get('title')} with its {plural(len(questions), 'question')}{with_groups} "
                f"({src_points:g} points) and settings. The original is not changed. "
                "Students cannot see the copy.")
    detail = [{"label": "Questions", "from": str(len(questions)), "to": f"{len(questions)} copied"},
              {"label": "Published", "from": "yes" if src.get("published") else "no", "to": "no (the copy)"}]
    for g in groups.values():
        detail.append({"label": f"Group: {g['name']}",
                       "from": f"pick {g['pick_count']} of {g['questions']}" if g.get("pick_count")
                       else f"{g['questions']} questions",
                       "to": "the same group in the copy" if not g.get("error")
                       else "copied as fixed questions (the group could not be read)"})
    gate("courseops.quiz_backup", {"course_id": str(course_id), "quiz_id": str(quiz_id),
                                   "questions": len(questions), "title": settings["title"],
                                   "groups": len(groups)},
         sentence, detail)

    log(f"creating {settings['title']} (unpublished)")
    new = c.create_quiz(course_id, **settings) or {}
    new_id = new.get("id")
    if not new_id:
        raise RuntimeError(f"Canvas did not return the new quiz: {new}")
    if new.get("published"):
        log("WARNING: Canvas reports the copy as published; it was asked for unpublished")

    failures: list[dict] = []
    flattened: list[dict] = []           # groups whose questions went in as fixed ones
    new_gid: dict[str, str] = {}
    for gid, g in groups.items():
        if g.get("error"):
            flattened.append(g)
            failures.append({"title": f"Question group in {src.get('title')}",
                             "attempted": "read the group so it can be recreated",
                             "reason": g["error"]})
            continue
        log(f"creating the question group {g['name']} (pick {g['pick_count']})")
        try:
            made = c.create_quiz_group(course_id, new_id, g["name"], g["pick_count"],
                                       g.get("question_points")) or {}
            if not made.get("id"):
                raise RuntimeError("Canvas did not return the new question group.")
            new_gid[gid] = str(made["id"])
        except Exception as exc:  # noqa: BLE001
            flattened.append(g)
            failures.append({"title": f"Question group {g['name']}",
                             "attempted": f"recreate it as pick {g['pick_count']} of {g['questions']}",
                             "reason": error_text(exc)})

    ok, failed = 0, 0
    for i, (q, w) in enumerate(zip(questions, writes), 1):
        name = q.get("question_name") or f"Question {i}"
        log(f"question {i}: {name}", i, len(writes))
        gid = str(q.get("quiz_group_id") or "")
        if gid in new_gid:
            w = {**w, "quiz_group_id": int(new_gid[gid]) if new_gid[gid].isdigit() else new_gid[gid]}
        try:
            c.create_quiz_question(course_id, new_id, w)
            ok += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            failures.append({"title": f"Question {i}: {name}",
                             "attempted": "copy it into the backup" +
                             (f" (in the group {groups[gid]['name']})" if gid in groups else ""),
                             "reason": error_text(exc)})

    # verify through /questions; the quiz object lies while unpublished
    check = c.quiz_questions(course_id, new_id)
    warnings = []
    if len(check) != len(questions):
        warnings.append(f"question count differs: the copy has {len(check)}, the original {len(questions)}")
    copy_groups: dict[str, dict] = {}
    for old, new_g in new_gid.items():
        g = groups[old]
        members = sum(1 for q in check if str(q.get("quiz_group_id") or "") == new_g)
        try:
            back = c.quiz_group(course_id, new_id, new_g) or {}
            pick = int(back.get("pick_count") or 0)
        except Exception as exc:  # noqa: BLE001
            pick = None
            warnings.append(f"the group {g['name']} in the copy could not be read back: {error_text(exc)}")
        copy_groups[new_g] = {"name": g["name"], "pick_count": pick, "questions": members,
                              "question_points": g.get("question_points")}
        if members != g["questions"]:
            warnings.append(f"the group {g['name']} holds {members} questions in the copy, "
                            f"{g['questions']} in the original")
        if pick is not None and pick != g["pick_count"]:
            warnings.append(f"the group {g['name']} picks {pick} in the copy, "
                            f"{g['pick_count']} in the original")
    if flattened:
        asks = sum(g["questions"] for g in flattened)
        picks = sum(int(g.get("pick_count") or g["questions"]) for g in flattened)
        warnings.append(f"{plural(len(flattened), 'question group was', 'question groups were')} copied "
                        f"as fixed questions: the copy asks all {asks} where the original picks {picks}")
    copy_points = effective_points(check, {k: v for k, v in copy_groups.items() if v.get("pick_count")})
    if not flattened and abs(copy_points - src_points) > 0.001:
        warnings.append(f"points differ: the copy is worth {copy_points:g}, the original {src_points:g}")
    # A published quiz reports its true worth. When its questions add up to
    # less, part of it comes from somewhere the copy cannot see (a group drawn
    # from a question bank), and the copy must not be called complete.
    if src.get("published") and src.get("points_possible") is not None \
            and abs(_num(src.get("points_possible")) - src_points) > 0.001:
        warnings.append(f"the original is worth {_num(src.get('points_possible')):g} points in Canvas but "
                        f"its questions add up to {src_points:g}; the rest may come from a question "
                        "bank, which this copy does not include")
    published = bool(new.get("published"))
    if published:
        warnings.append("the copy is published; it should not be")
    url = new.get("html_url") or f"{app.cfg.base_url}/courses/{course_id}/quizzes/{new_id}"
    entry = {"at": now_iso(), "source_id": src.get("id"), "source_title": src.get("title"),
             "quiz_id": new_id, "title": settings["title"], "url": url,
             "questions_source": len(questions), "questions_copy": len(check),
             "points_source": src_points, "points_copy": copy_points,
             "groups_source": len(groups), "groups_copy": len(new_gid),
             "groups_flattened": len(flattened),
             "posted_ok": ok, "posted_failed": failed, "failures": failures,
             "errors": failures,
             "published": published, "warnings": warnings, "ok": not warnings and not failures}
    append_history(area_dir(app, course_id) / HISTORY, entry)
    what = (f"Created the unpublished quiz {settings['title']} in {label} as a backup of "
            f"{src.get('title')} ({len(check)} of {len(questions)} questions copied")
    if new_gid:
        what += f", {plural(len(new_gid), 'question group')} kept"
    what += ")"
    if flattened:
        what += ". " + next(w for w in warnings if "copied as fixed" in w)
    elif failures:
        what += f". {plural(len(failures), 'item')} did not copy"
    ledger.record(app.course_dir(course_id), AREA, what, url=url, count=1, kind="quiz_backup")
    log(f"RESULT: posted {ok} ok, {failed} failed; backup holds {len(check)} questions "
        f"({copy_points:g} points) vs source {len(questions)} ({src_points:g}); "
        f"groups {len(new_gid)} of {len(groups)}; published={published}")
    for w in warnings:
        log(f"WARNING: {w}")
    log(f"BACKUP_QUIZ_ID={new_id}")
    return entry


def history(app, course_id) -> list[dict]:
    rows = load_json(area_dir(app, course_id) / HISTORY, []) or []
    rows.reverse()
    return rows


__all__ = ["backup_title", "backup_settings", "questions_to_write", "quizzes", "plan", "backup",
           "history", "TITLE_PREFIX"]
