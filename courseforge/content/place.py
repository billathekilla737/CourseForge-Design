"""Put one draft into the course: create the page, assignment, discussion or
quiz and its module item, then read it back.

Defaults to unpublished. A quiz is created unpublished, its questions posted
in the WRITE shape, and published only if asked. A syllabus draft replaces the
course's syllabus body (backed up locally first) and has no module item.
Module items go as JSON. Nothing here calls the confirm gate or the ledger;
the route does that around this call so the CLI and the tests can use it too.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Callable

from . import check_quiz, generate
from .common import course_url, num, publish_word, quiet_log, same_text


def _key(name) -> str:
    return " ".join(str(name or "").split()).lower()


def uses_group(draft: dict) -> bool:
    """Only graded things go in an assignment group."""
    kind = draft.get("kind") or "page"
    if kind in ("assignment", "quiz"):
        return True
    return kind == "discussion" and num((draft.get("assignment") or {}).get("points")) > 0


def resolve_target(client, course_id, draft: dict, module_id=None, module_name: str = "",
                   group: str | None = None) -> dict:
    """Where a draft will go, read from the course before anything is written.

    A module picked from the list (module_id) is used as it is. A module named
    by hand is matched against the course's modules by name, ignoring case and
    spaces at the ends; with no match, a new module of that name is created when
    placing. If the modules cannot be read when a name was typed, this raises:
    placing outside the modules when one was named is never done quietly.

    An assignment group is matched the same way, and the existing group's exact
    name is used. With no match, a new group is created; if the groups cannot be
    read, `group_checked` is False and the sentence says so."""
    kind = draft.get("kind") or "page"
    out = {"module_id": None, "module_name": "", "new_module": False,
           "group": None, "new_group": False, "group_checked": True}
    if kind != "syllabus":
        typed = " ".join(str(module_name or "").split())
        if module_id:
            out["module_id"] = module_id
            out["module_name"] = typed
            if not typed:
                try:
                    out["module_name"] = next((m.get("name") or "" for m in client.modules(course_id)
                                               if str(m.get("id")) == str(module_id)), "")
                except Exception:  # noqa: BLE001
                    out["module_name"] = ""
        elif typed:
            try:
                mods = list(client.modules(course_id))
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"Could not read the course's modules, so the module '{typed}' could "
                                 "not be checked. Nothing was sent to Canvas. Try again in a moment.") from exc
            hit = next((m for m in mods if _key(m.get("name")) == _key(typed)), None)
            if hit:
                out["module_id"] = hit.get("id")
                out["module_name"] = hit.get("name") or typed
            else:
                out["module_name"] = typed
                out["new_module"] = True
    name = " ".join(str(group or "").split())
    if name and uses_group(draft):
        try:
            groups = list(client.assignment_groups(course_id))
        except Exception:  # noqa: BLE001
            groups = None
        if groups is None:
            out["group"], out["group_checked"] = name, False
        else:
            hit = next((g for g in groups if _key(g.get("name")) == _key(name)), None)
            out["group"] = (hit.get("name") or name) if hit else name
            out["new_group"] = hit is None
    return out


def sentence(draft: dict, module_name: str | None, position, publish: bool, course_name: str,
             target: dict | None = None) -> str:
    """The one sentence the confirmation shows. `target` (from resolve_target)
    adds what else is created: a new module, a new assignment group."""
    kind = draft.get("kind") or "page"
    title = draft.get("title") or "(untitled)"
    pub = publish_word(publish)
    target = target or {}
    where = ""
    if module_name:
        where = f" in module '{module_name}'"
        if position not in (None, ""):
            where += f" at position {position}"
    group = target.get("group")
    in_group = f" in the assignment group '{group}'" if group and not target.get("new_group") else ""
    also = ""
    if target.get("new_module") and module_name:
        also += f", and create a new module called '{module_name}'"
    if group and target.get("new_group") and target.get("group_checked", True):
        also += f", and create a new assignment group called '{group}'"
    tail = ""
    if group and not target.get("group_checked", True):
        tail = (f" The assignment groups could not be checked: if there is no group called '{group}', "
                "a new one is created with that name.")
        in_group = ""
    if kind == "syllabus":
        return (f"Replace the syllabus of {course_name} with the draft '{title}'. The current syllabus "
                "text is saved locally first, so this can be undone.")
    if kind == "quiz":
        n = len((draft.get("quiz") or {}).get("questions") or [])
        pts = num((draft.get("assignment") or {}).get("points"))
        return (f"Create the {pub} quiz '{title}' with {n} questions worth {pts:g} points{where}{in_group} in "
                f"{course_name}{also}. Existing content is not touched.{tail}")
    if kind in ("assignment", "discussion"):
        pts = num((draft.get("assignment") or {}).get("points"))
        what = "assignment" if kind == "assignment" else ("graded discussion" if pts else "discussion")
        return (f"Create the {pub} {what} '{title}' worth {pts:g} points{where}{in_group} in {course_name}"
                f"{also}. Existing content is not touched.{tail}")
    return f"Create the {pub} page '{title}'{where} in {course_name}{also}. Existing content is not touched."


def past_tense(text: str) -> str:
    """The first sentence of `sentence`, as it reads once done."""
    out = text.replace("Create the", "Created the", 1).replace("Replace the", "Replaced the", 1)
    out = out.replace(", and create a new", ", and created a new")
    return out.split(". ")[0].rstrip(".") + "."


def ensure_module(client, course_id, name: str, publish: bool = False, log: Callable | None = None):
    """The id of the module called `name` (any case), created if there is none."""
    log = quiet_log(log)
    for m in client.modules(course_id):
        if _key(m.get("name")) == _key(name):
            return m.get("id"), False
    log(f"creating the module '{name}'")
    mod = client.create_module(course_id, name, published=bool(publish))
    return mod.get("id"), True


def place(client, base_url: str, course_id, draft: dict, module_id=None, position=None,
          publish: bool = False, group: str | None = None, log: Callable | None = None,
          backup_dir: Path | None = None, module_name: str | None = None) -> dict:
    """`module_name` without `module_id`: the module of that name (any case) is
    used, or created first if the course has none."""
    log = quiet_log(log)
    failures = generate.hard_failures(draft)
    if failures:
        raise ValueError("The draft still fails the style check and was not placed: " +
                         "; ".join(failures[:3]))
    kind = draft.get("kind") or "page"
    title = (draft.get("title") or "").strip()
    html = draft.get("html") or ""
    if not title or not html.strip():
        raise ValueError("The draft needs a title and some content before it can be placed.")
    if kind == "quiz":
        rep = check_quiz.check(list((draft.get("quiz") or {}).get("questions") or []))
        if not rep["ok"]:
            raise ValueError("The quiz questions still have problems: " + "; ".join(rep["failed"][:3]))
    module_created = False
    typed = " ".join(str(module_name or "").split())
    if kind != "syllabus" and not module_id and typed:
        module_id, module_created = ensure_module(client, course_id, typed, publish, log)
    out: dict = {"kind": kind, "title": title, "published": bool(publish), "module_id": module_id,
                 "module_created": module_created,
                 "item_id": None, "id": None, "url": None, "html_url": None, "mismatches": []}

    def group_id(name):
        if not name:
            return None
        return client.ensure_assignment_group(course_id, name).get("id")

    item: dict | None = None
    if kind in ("page", "study-guide"):
        log(f"creating the {publish_word(publish)} page '{title}'")
        r = client.create_page(course_id, title, html, published=publish)
        out["id"], out["url"] = r.get("page_id"), r.get("url")
        out["html_url"] = r.get("html_url") or course_url(base_url, course_id, f"/pages/{r.get('url')}")
        back = client.page(course_id, r.get("url"))
        if not same_text(back.get("body") or "", html):
            out["mismatches"].append("the page body read back differs from the draft")
        if bool(back.get("published")) != bool(publish):
            out["mismatches"].append(f"the page read back as {publish_word(bool(back.get('published')))}")
        item = {"type": "Page", "page_url": r.get("url"), "title": title}

    elif kind == "syllabus":
        log("backing up the current syllabus, then replacing it")
        old = client.course_detail(course_id, include=["syllabus_body"]).get("syllabus_body") or ""
        if backup_dir is not None:
            Path(backup_dir).mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            path = Path(backup_dir) / f"syllabus-{stamp}.html"
            path.write_text(old, encoding="utf-8")
            out["backup"] = str(path)
        client.update_course_content(course_id, syllabus_body=html)
        back = client.course_detail(course_id, include=["syllabus_body"]).get("syllabus_body") or ""
        if not same_text(back, html):
            out["mismatches"].append("the syllabus read back differs from the draft")
        out["id"] = str(course_id)
        out["html_url"] = course_url(base_url, course_id, "/assignments/syllabus")

    elif kind == "assignment":
        a = draft.get("assignment") or {}
        fields = {"name": title, "description": html, "points_possible": num(a.get("points")),
                  "published": bool(publish), "grading_type": "points"}
        subs = a.get("submission_types") or ["online_upload"]
        fields["submission_types"] = list(subs)
        gid = group_id(group or draft.get("group"))
        if gid:
            fields["assignment_group_id"] = gid
        log(f"creating the {publish_word(publish)} assignment '{title}' ({fields['points_possible']:g} points)")
        r = client.create_assignment(course_id, **fields)
        out["id"], out["html_url"] = r.get("id"), r.get("html_url")
        if num(r.get("points_possible"), -1) != fields["points_possible"]:
            out["mismatches"].append(f"points read back as {r.get('points_possible')}")
        if not same_text(r.get("description") or "", html):
            out["mismatches"].append("the description read back differs from the draft")
        item = {"type": "Assignment", "content_id": int(r["id"])}

    elif kind == "discussion":
        a = draft.get("assignment") or {}
        pts = num(a.get("points"))
        assignment = None
        if pts > 0:
            assignment = {"points_possible": pts, "grading_type": "points",
                          "submission_types": ["discussion_topic"]}
            gid = group_id(group or draft.get("group"))
            if gid:
                assignment["assignment_group_id"] = gid
        log(f"creating the {publish_word(publish)} discussion '{title}'")
        r = client.create_discussion(course_id, title, html, published=publish, assignment=assignment)
        out["id"], out["html_url"] = r.get("id"), r.get("html_url")
        if assignment and not (r.get("assignment") or {}).get("id"):
            out["mismatches"].append("Canvas returned no grading assignment for the discussion")
        if not same_text(r.get("message") or "", html):
            out["mismatches"].append("the message read back differs from the draft")
        item = {"type": "Discussion", "content_id": int(r["id"])}

    elif kind == "quiz":
        quiz = draft.get("quiz") or {}
        questions = list(quiz.get("questions") or [])
        rep = check_quiz.check(questions)
        if not rep["ok"]:
            raise ValueError("The quiz questions still have problems: " + "; ".join(rep["failed"][:3]))
        meta = {"title": title, "quiz_type": "assignment", "published": False}
        if quiz.get("time_limit"):
            meta["time_limit"] = int(quiz["time_limit"])
        if quiz.get("shuffle_answers"):
            meta["shuffle_answers"] = True
        gid = group_id(group or draft.get("group"))
        if gid:
            meta["assignment_group_id"] = gid
        log(f"creating the quiz '{title}' unpublished, then {len(questions)} questions")
        r = client.create_quiz(course_id, **meta)
        qid = r["id"]
        client.update_quiz_content(course_id, qid, description=html)
        for n, q in enumerate(questions, 1):
            client.create_quiz_question(course_id, qid, check_quiz.to_write_shape(q, n))
        back = list(client.quiz_questions(course_id, qid))
        if len(back) != len(questions):
            out["mismatches"].append(f"{len(back)} questions read back, {len(questions)} sent")
        if publish:
            log("publishing the quiz")
            client.update_quiz_content(course_id, qid, published=True)
        out["id"], out["html_url"] = qid, r.get("html_url")
        out["questions"] = len(questions)
        item = {"type": "Quiz", "content_id": int(qid)}
    else:
        raise ValueError(f"unknown draft kind {kind!r}")

    if item is not None and module_id:
        if position not in (None, ""):
            item["position"] = int(position)
        item["published"] = bool(publish)
        log("adding the module item")
        added = client.add_module_item(course_id, int(module_id), item)
        out["item_id"] = added.get("id")
        if not added.get("id"):
            out["mismatches"].append("Canvas returned no module item id")
    out["placed_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    return out
