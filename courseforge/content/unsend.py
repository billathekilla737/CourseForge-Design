"""Take one build-out back out of Canvas.

"Build a whole course" writes down exactly what each send created
(buildout.record_send, in build/buildout/sends.json). This takes one of those
sends back out, piece by piece, and only what is safe:

    an item the send CREATED     deleted, if it is still unpublished and nothing
                                 has been handed in to it (Canvas's own
                                 has_submitted_submissions flag on the assignment
                                 behind it; no submission is ever read). An item
                                 that is published, has work or replies, or was
                                 changed in Canvas since it went in is left and
                                 named with the reason.
    an item the send REPLACED    left as it is and named: it was already this
                                 tool's from an earlier send, the earlier content
                                 was not kept, and it must not be deleted.
    a module the send created    deleted only when nothing is left in it that
                                 this send did not put there; otherwise only this
                                 send's own module items come out and the module
                                 is left and named.
    a module the send renamed    gets its old name back, unless it was renamed
                                 again since.
    the instructor's module      never deleted; only this send's items come out.
    the syllabus                 restored from the copy saved before the send, or
                                 emptied when the send wrote it into a course that
                                 had none; left when it was changed since.

Module items and modules go before the content they point at, so nothing is
left dangling. Afterwards this computer agrees with Canvas: the plan's sent
record and each piece's "placed" mark are cleared for what was removed, the
state file forgets ids that no longer exist, and the send is marked undone.

Only a send that no later send built on can be taken back: a later send that
replaced its items or worked in its modules has to be taken back first.

    POST /api/build/{cid}/course/unsend  {send, apply, confirm}
        without apply: a job that reads Canvas and says what would happen.
        with apply: behind req.app._gate, recorded with ledger.record.

Only app.content is used. Nothing on this computer is deleted: the written
pieces stay, ready to go in again.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import ledger
from ..routing import HTTPError, error_text, route
from . import buildout, state as statemod
from .common import course_url, quiet_log, same_text
from .paths import BuildDir

AREA = "build"
ROUTE = "/api/build/{cid}/course/unsend"
EDIT_SLACK = timedelta(minutes=5)            # Canvas's clock and this one's may differ a little
BACKUP_WINDOW = timedelta(hours=6)           # how long before the send its syllabus copy may be
SECTION_KIND = {"pages": "page", "assignments": "assignment", "discussions": "discussion",
                "quizzes": "quiz"}
ITEM_TYPE = {"Page": "page", "Assignment": "assignment", "Quiz": "quiz", "Discussion": "discussion"}
WORDS = {"page": ("page", "pages"), "assignment": ("assignment", "assignments"),
         "discussion": ("discussion", "discussions"), "quiz": ("quiz", "quizzes"),
         "module": ("module", "modules"), "item": ("item", "items"), "thing": ("thing", "things")}
DELETE_ORDER = ("quiz", "discussion", "assignment", "page")
_UNKNOWN = object()


def _n(n: int, kind: str) -> str:
    one, many = WORDS[kind]
    return f"{n} {one if n == 1 else many}"


def _and(parts: list[str]) -> str:
    parts = [p for p in parts if p]
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _parse(iso) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(iso or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def when(iso) -> str:
    """"December 14 at 3:05 PM", in this computer's time."""
    d = _parse(iso)
    if d is None:
        return "an earlier date"
    d = d.astimezone()
    return f"{d.strftime('%B')} {d.day} at {d.strftime('%I:%M %p').lstrip('0')}"


# ------------------------------------------------------------- the record
def sends(build: BuildDir) -> list[dict]:
    """Every recorded send, oldest first."""
    rows = build.read_json(buildout.sends_path(build), []) or []
    return [r for r in rows if isinstance(r, dict) and r.get("id")]


def _touches(entry: dict) -> set:
    """What one send changed in Canvas, for telling whether a later one built on it."""
    out: set = set()
    for it in entry.get("items") or []:
        out.add(("key", str(it.get("key"))))
        if it.get("section") == "syllabus":
            out.add(("syllabus",))
        elif it.get("id") not in (None, ""):
            out.add(("item", str(it.get("section")), str(it.get("id"))))
    for m in entry.get("modules") or []:
        if m.get("action") in ("created", "renamed") or m.get("added_ids"):
            out.add(("module", str(m.get("id"))))
    return out


def which(build: BuildDir, send_id=None) -> tuple[dict | None, str]:
    """(the send's entry, why it cannot be taken back, or ""). Reads this
    computer only. With no id, the newest send not yet taken back."""
    rows = sends(build)
    if not send_id:
        live = [r for r in rows if not r.get("undone_at")]
        if not live:
            return None, "There is no build-out on record for this course that is still in Canvas."
        send_id = live[-1]["id"]
    idx = next((i for i, r in enumerate(rows) if str(r["id"]) == str(send_id)), None)
    if idx is None:
        return None, ("CourseForge has no record on this computer of what that build-out put in the "
                      "course, so it cannot take it back out. Nothing was changed.")
    entry = rows[idx]
    if entry.get("undone_at"):
        return entry, (f"This build-out was already taken back out of the course on "
                       f"{when(entry['undone_at'])}. Nothing was changed.")
    mine = _touches(entry)
    later = [r for r in rows[idx + 1:] if not r.get("undone_at") and _touches(r) & mine]
    if later:
        return entry, (f"A later build-out ({when(later[-1].get('at'))}) changed some of the same pieces "
                       "or modules, so this one cannot be taken back on its own. Take the later one "
                       "back first, then this one.")
    return entry, ""


# ------------------------------------------------------------ the check
def _assignment_behind(kind: str, obj: dict, by_id: dict, by_quiz: dict, by_topic: dict):
    """The assignment that holds a quiz's or graded discussion's work: a dict,
    None when it is not graded, or _UNKNOWN when Canvas names one it did not list."""
    if kind == "assignment":
        return obj
    if kind == "quiz":
        aid = obj.get("assignment_id")
        found = by_id.get(str(aid)) if aid else None
        found = found or by_quiz.get(str(obj.get("id")))
        return found if found or not aid else _UNKNOWN
    if kind == "discussion":
        aid = obj.get("assignment_id") or (obj.get("assignment") or {}).get("id")
        found = by_id.get(str(aid)) if aid else None
        found = found or by_topic.get(str(obj.get("id")))
        return found if found or not aid else _UNKNOWN
    return None


NO_TIME = "Canvas did not say when it was last changed, so it cannot be shown that nobody has worked on it"
NOT_SAID = "Canvas did not say whether it is published"
NOT_SHOWN = "Canvas did not show the assignment behind it, so whether work was handed in could not be checked"
# Reasons that may be different on another try (Canvas left something out of
# its answer). A send with rows left for one of these stays open, so it can be
# taken back again later; every other reason is settled and closes it.
RETRY = (NOT_SAID, NOT_SHOWN)


def _why_kept(kind: str, obj: dict, assignment, sent_at: datetime | None) -> str:
    """Why a created item must stay, or "" when it is safe to delete."""
    if "published" not in obj:
        return NOT_SAID
    if obj.get("published"):
        return "it is published, so people in the course may have seen it"
    if kind == "page" and obj.get("front_page"):
        return "it is the course's home page"
    if assignment is _UNKNOWN:
        return NOT_SHOWN
    if isinstance(assignment, dict):
        if assignment.get("has_submitted_submissions"):
            return "work has been handed in to it"
        if assignment.get("unpublishable") is False:
            return "Canvas says work has been handed in to it"
    if obj.get("unpublishable") is False or obj.get("can_unpublish") is False:
        return "Canvas says work has been handed in to it"
    if kind == "discussion" and int(obj.get("discussion_subentry_count") or 0) > 0:
        return "people have already replied to it"
    # When it was last changed. Canvas's lists of quizzes and discussions carry
    # no such time of their own, so the assignment behind a marked one answers
    # for it; the later of the two counts. With no time at all there is no way
    # to show the instructor has not worked on it, and then it stays.
    times = [t for t in (_parse(obj.get("updated_at")),
                         _parse(assignment.get("updated_at")) if isinstance(assignment, dict) else None)
             if t is not None]
    if not times:
        return NO_TIME
    if sent_at is not None and max(times) > sent_at + EDIT_SLACK:
        return "it was changed in Canvas after it went in, so someone may be working on it"
    return ""


def _ident(module_item: dict) -> tuple[str, str] | None:
    kind = ITEM_TYPE.get(str(module_item.get("type") or ""))
    if kind == "page":
        return ("page", str(module_item.get("page_url") or ""))
    if kind and module_item.get("content_id") is not None:
        return (kind, str(module_item["content_id"]))
    return None


def _backup_body(build: BuildDir, entry: dict) -> tuple[str | None, str]:
    """(the syllabus saved before the send, or None; why it cannot be used)."""
    raw = str((entry.get("syllabus") or {}).get("backup") or "")
    if not raw:
        return None, "no copy of the old syllabus was saved before it went in"
    try:
        path = Path(raw).resolve()
        home = build.backups_dir.resolve()
    except OSError:
        return None, "the copy saved before it went in cannot be found"
    if home not in path.parents or not path.is_file():
        return None, "the copy saved before it went in is no longer on this computer"
    m = re.fullmatch(r"syllabus-(\d{8}-\d{6})\.html", path.name)
    sent_at = _parse(entry.get("at"))
    if not m or sent_at is None:
        return None, "the copy on this computer cannot be matched to this build-out"
    try:
        saved = datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").astimezone()   # written in local time
    except ValueError:
        return None, "the copy on this computer cannot be matched to this build-out"
    if not (sent_at - BACKUP_WINDOW <= saved <= sent_at + timedelta(minutes=1)):
        return None, "the copy on this computer was not made for this build-out"
    try:
        return path.read_text(encoding="utf-8"), ""
    except OSError as exc:
        return None, "the copy saved before it went in could not be read: " + error_text(exc)


def unsend_plan(app, cid, send_id=None, client=None) -> dict:
    """What taking one build-out back out would do. Reads Canvas; writes nothing."""
    client = client or app.content
    build = BuildDir(app.course_dir(cid), cid)
    entry, refusal = which(build, send_id)
    if refusal:
        raise ValueError(refusal)
    idx = next(i for i, r in enumerate(sends(build)) if r["id"] == entry["id"])
    plan = buildout.load(build) or {}
    st = statemod.load(build)
    sent_at = _parse(entry.get("at"))

    detail = client.course_detail(cid, include=["syllabus_body"]) or {}
    name = detail.get("name") or f"course {cid}"
    pages = {str(p.get("url")): p for p in client.pages(cid)}
    page_ids = {str(p.get("page_id")): p for p in pages.values() if p.get("page_id") is not None}
    assignments = list(client.assignments_content(cid))
    by_id = {str(a.get("id")): a for a in assignments}
    by_quiz = {str(a["quiz_id"]): a for a in assignments if a.get("quiz_id")}
    by_topic = {str((a.get("discussion_topic") or {}).get("id")): a for a in assignments
                if isinstance(a.get("discussion_topic"), dict) and a["discussion_topic"].get("id")}
    live = {"page": pages,
            "assignment": by_id,
            "discussion": {str(d.get("id")): d for d in client.discussions(cid)},
            "quiz": {str(q.get("id")): q for q in client.quizzes_content(cid)}}
    mods = {}
    for m in client.modules(cid, include_items=True):
        if m.get("items") is None:
            m = dict(m, items=list(client.module_items(cid, m["id"])))
        mods[str(m.get("id"))] = m

    # ---- items
    rows = []
    syllabus_item = None
    for it in entry.get("items") or []:
        section = it.get("section")
        if section == "syllabus":
            syllabus_item = it
            continue
        kind = SECTION_KIND.get(str(section))
        row = {"key": it.get("key"), "title": it.get("title") or "Untitled", "kind": kind or "item",
               "id": it.get("id"), "action": "leave", "reason": ""}
        if kind is None:
            row["reason"] = "CourseForge cannot tell what kind of thing it was"
        elif it.get("action") == "replace":
            row["reason"] = ("an earlier build-out put it there and this one replaced it; the earlier "
                             "version was not kept, so it cannot be put back, and it is not deleted")
        elif it.get("action") != "create":
            row["reason"] = "this build-out did not create it"
        elif it.get("id") in (None, ""):
            row["reason"] = "CourseForge has no record of where it went in the course"
        else:
            obj = live[kind].get(str(it["id"]))
            if obj is None and kind == "page":
                pid = next((v.get("page_id") for v in (st.get("pages") or {}).values()
                            if isinstance(v, dict) and str(v.get("url")) == str(it["id"])), None)
                if pid is not None and str(pid) in page_ids:
                    row["reason"] = "it was renamed in Canvas since it went in, so it was left"
                    rows.append(row)
                    continue
            if obj is None:
                row["action"], row["reason"] = "gone", "it is not in the course any more"
            else:
                why = _why_kept(kind, obj, _assignment_behind(kind, obj, by_id, by_quiz, by_topic), sent_at)
                row["action"], row["reason"] = ("leave", why) if why else ("delete", "")
        rows.append(row)
    deleting = {(r["kind"], str(r["id"])) for r in rows if r["action"] == "delete"}

    # ---- modules
    mod_rows = []
    for m in entry.get("modules") or []:
        mrow = {"key": m.get("key"), "id": m.get("id"), "name": m.get("name") or "Module",
                "action": m.get("action"), "theirs": bool(m.get("theirs")), "delete": False,
                "remove": [], "rename_to": "", "reason": "", "gone": False, "holds": []}
        mod = mods.get(str(m.get("id")))
        if mod is None:
            mrow["gone"] = True
            mrow["reason"] = "it is not in the course any more"
            mod_rows.append(mrow)
            continue
        items = mod.get("items") or []
        added = {str(x) for x in m.get("added_ids") or []}
        removable, kept_ours = [], []
        for i in items:
            if str(i.get("id")) not in added:
                continue
            ident = _ident(i)
            (removable if ident in deleting else kept_ours).append(
                {"id": i.get("id"), "title": i.get("title") or "", "ident": ident})
        others = [i for i in items if str(i.get("id")) not in added]
        if m.get("action") == "created" and not m.get("theirs") and not others and not kept_ours:
            mrow["delete"] = True
            mrow["holds"] = [r["ident"] for r in removable]
        else:
            mrow["remove"] = removable
            if m.get("action") == "created" and not m.get("theirs"):
                mrow["reason"] = (f"it holds {_n(len(others), 'thing')} this build-out did not put there"
                                  if others else
                                  f"it still holds {_n(len(kept_ours), 'item')} of this build-out's that "
                                  f"{'is' if len(kept_ours) == 1 else 'are'} left in the course")
            if m.get("action") == "renamed":
                was = str(m.get("was") or "").strip()
                if not was:
                    mrow["reason"] = "its old name was not recorded, so it keeps its new one"
                elif (mod.get("name") or "").strip() != (m.get("name") or "").strip():
                    mrow["reason"] = "it was renamed again since, so it keeps the name it has now"
                else:
                    mrow["rename_to"] = was
        mod_rows.append(mrow)

    # ---- syllabus
    syl = None
    if syllabus_item is not None:
        syl = {"title": "Syllabus", "action": "leave", "reason": "", "body": None}
        current = detail.get("syllabus_body") or ""
        did = ((plan.get("items") or {}).get("syllabus") or {}).get("draft_id")
        draft = build.draft(did) if did else None
        mark = (plan.get("sent") or {}).get("syllabus") or {}
        # A later send that also wrote the syllabus, since taken back, put this
        # send's syllabus back in Canvas from the copy it saved first. That copy
        # is then the proof of what this send wrote: the draft has moved on.
        later = [r for r in sends(build)[idx + 1:] if r.get("undone_at")
                 and any(it.get("section") == "syllabus" for it in r.get("items") or [])]
        put_back = _backup_body(build, later[0])[0] if later else None
        if put_back is not None and put_back.strip():
            ours = same_text(current, put_back)
            why_not = "the syllabus was changed in Canvas after it went in"
        elif not draft or not mark.get("hash"):
            ours, why_not = False, "CourseForge cannot tell which syllabus it put there, so it was left"
        elif mark["hash"] != buildout.content_hash(draft):
            ours, why_not = False, ("the syllabus on this computer was edited after it went in, so CourseForge "
                                    "cannot check that the course still has the one it put there")
        else:
            ours = same_text(current, draft.get("html") or "")
            why_not = "the syllabus was changed in Canvas after it went in"
        if not ours:
            syl["reason"] = why_not
        else:
            body, why = _backup_body(build, entry)
            replaced = bool((entry.get("syllabus") or {}).get("replaced"))
            if body is not None and (replaced or body.strip()):
                syl["action"], syl["body"] = "restore", body
            elif replaced:
                syl["reason"] = why
            elif body is None and (entry.get("syllabus") or {}).get("backup"):
                # A copy was saved first, so there was something there, and it
                # cannot be read now. Emptying would lose it; leave it.
                syl["reason"] = why
            else:                                      # it wrote the syllabus into an empty course
                syl["action"], syl["body"] = "clear", ""

    # ---- the sentence
    gone = [r for r in rows if r["action"] == "gone"]
    left = [r for r in rows if r["action"] == "leave"]
    dels = [r for r in rows if r["action"] == "delete"]
    del_mods = [m for m in mod_rows if m["delete"]]
    pulls = [m for m in mod_rows if m["remove"]]
    renames = [m for m in mod_rows if m["rename_to"]]
    left_mods = [m for m in mod_rows if m["reason"] and not m["gone"] and not m["rename_to"]]
    bits = []
    if dels:
        by_kind = [_n(sum(1 for r in dels if r["kind"] == k), k) for k in ("page", "assignment", "discussion", "quiz")
                   if any(r["kind"] == k for r in dels)]
        bits.append(f"delete {_and(by_kind)} it created, each still unpublished with nothing handed in")
    if del_mods:
        bits.append(f"delete {_n(len(del_mods), 'module')} it created")
    if pulls:
        n_items = sum(len(m["remove"]) for m in pulls)
        bits.append(f"take {_n(n_items, 'item')} it added out of {_n(len(pulls), 'module')} that "
                    f"{'stays' if len(pulls) == 1 else 'stay'}")
    if renames:
        bits.append(f"give {_n(len(renames), 'module')} back {'its' if len(renames) == 1 else 'their'} old name")
    if syl and syl["action"] == "restore":
        bits.append("put back the syllabus that was there before, from the copy saved first")
    elif syl and syl["action"] == "clear":
        bits.append("empty the syllabus it wrote into a course that had none")
    kept = [f"'{r['title']}' ({r['reason']})" for r in left]
    kept += [f"the module '{m['name']}' ({m['reason']})" for m in left_mods]
    if syl and syl["action"] == "leave":
        kept.append(f"the syllabus ({syl['reason']})")
    left_text = ""
    if kept:
        shown = kept[:6] + ([f"{len(kept) - 6} more"] if len(kept) > 6 else [])
        left_text = " Left as they are: " + "; ".join(shown) + "."
    # A send can also have moved items of the tool's own from one module to
    # another (the final exam following finals week). Taking it back moves
    # nothing, and says so, so nobody expects to find them where they were.
    moved = [m for m in entry.get("moved") or [] if isinstance(m, dict)]
    if moved:
        shown = [f"'{m.get('title')}' (was in '{m.get('from')}', now in '{m.get('to')}')" for m in moved[:6]]
        if len(moved) > 6:
            shown.append(f"{len(moved) - 6} more")
        left_text += (f" {_n(len(moved), 'item')} it moved to another module "
                      f"{'stays where it is' if len(moved) == 1 else 'stay where they are'} now: "
                      + "; ".join(shown) + ". Move "
                      + ("it" if len(moved) == 1 else "them") + " back in Canvas if you want the old place.")
    theirs_back = [m for m in renames if m["theirs"]]
    if theirs_back or (syl and syl["action"] == "restore"):
        what = _and(["their own modules get back the names they had" if theirs_back else "",
                     "the syllabus is put back as it was" if syl and syl["action"] == "restore" else ""])
        safe = f" Nothing the instructor made is deleted or otherwise touched; {what}."
    else:
        safe = " Nothing the instructor made is touched."
    nothing = not bits
    if nothing:
        sentence = (f"There is nothing of the build-out of {when(entry.get('at'))} left to take out of {name}."
                    + left_text)
    else:
        sentence = (f"Take the build-out of {when(entry.get('at'))} back out of {name}: " + "; ".join(bits)
                    + "." + left_text + safe + " The pieces stay written on this computer, ready to go "
                    "in again; nothing else puts back what is deleted.")
    earlier_syllabus = any(any(it.get("section") == "syllabus" for it in r.get("items") or [])
                           for r in sends(build)[:idx] if not r.get("undone_at"))
    return {"course_name": name, "send": entry["id"], "at": entry.get("at"), "rows": rows,
            "modules": [dict(m, holds=[list(h) for h in m["holds"]],
                             remove=[dict(i, ident=list(i["ident"]) if i["ident"] else None) for i in m["remove"]])
                        for m in mod_rows],
            "syllabus": ({k: v for k, v in syl.items() if k != "body"} if syl else None),
            "_syllabus_body": syl["body"] if syl else None,
            "earlier_syllabus": earlier_syllabus,
            "counts": {"delete": len(dels), "leave": len(left), "gone": len(gone),
                       "modules_delete": len(del_mods), "modules_rename": len(renames),
                       "module_items": sum(len(m["remove"]) for m in pulls)},
            "nothing": nothing, "sentence": sentence,
            "fingerprint": {"course_id": str(cid), "send": entry["id"],
                            "delete": sorted(f"{r['kind']}:{r['id']}" for r in dels),
                            "modules_delete": sorted(str(m["id"]) for m in del_mods),
                            "module_items": sorted(f"{m['id']}:{i['id']}" for m in pulls for i in m["remove"]),
                            "rename": sorted(f"{m['id']}:{m['rename_to']}" for m in renames),
                            "syllabus": (syl or {}).get("action") or ""}}


def public(p: dict) -> dict:
    """The check as the page sees it: no syllabus body, no internal keys."""
    return {k: v for k, v in p.items() if not k.startswith("_")}


# ------------------------------------------------------------- the apply
def unsend(app, cid, send_id, gate, log=None, client=None) -> dict:
    """Take one build-out back out. `gate(payload, sentence, detail)` must
    raise until the person has agreed to exactly this."""
    log = quiet_log(log)
    client = client or app.content
    build = BuildDir(app.course_dir(cid), cid)
    log("reading the course", 0, 4)
    p = unsend_plan(app, cid, send_id, client)
    rows = p["rows"]
    gone_rows = [r for r in rows if r["action"] == "gone"]
    gone_mods = [m for m in p["modules"] if m["gone"]]
    if p["nothing"]:
        left = [{"kind": r["kind"], "title": r["title"], "reason": r["reason"]}
                for r in rows if r["action"] == "leave"]
        # Nothing in Canvas to change: what is gone is forgotten, what stays is
        # named, and the send is closed so the one before it can be taken back
        # (unless something was left only because Canvas did not answer fully).
        undone = not any(r["action"] == "leave" and r["reason"] in RETRY for r in rows)
        if p["syllabus"] and p["syllabus"]["action"] == "leave":
            left.append({"kind": "syllabus", "title": "Syllabus", "reason": p["syllabus"]["reason"]})
        left += [{"kind": "module", "title": m["name"], "reason": m["reason"]}
                 for m in p["modules"] if m["reason"] and not m["gone"] and not m["rename_to"]]
        _settle(build, p, removed=gone_rows, removed_mods=gone_mods, syllabus_done=False,
                mark=undone, summary={"removed": 0, "left": len(left)})
        out = {"plan": public(p), "applied": False, "nothing": True, "undone": undone,
               "removed": [], "left": left, "failures": [], "count": 0, "sentence": p["sentence"]}
        if left:
            out["problems"] = [p["sentence"]]
        return out

    detail = [{"label": r["title"], "from": r["kind"], "to": "deleted"} for r in rows if r["action"] == "delete"]
    detail += [{"label": m["name"], "from": "module", "to": "deleted"} for m in p["modules"] if m["delete"]]
    detail += [{"label": i["title"] or "(untitled)", "from": f"in the module '{m['name']}'", "to": "taken out"}
               for m in p["modules"] for i in m["remove"]]
    detail += [{"label": m["name"], "from": "module", "to": f"renamed back to '{m['rename_to']}'"}
               for m in p["modules"] if m["rename_to"]]
    if p["syllabus"] and p["syllabus"]["action"] in ("restore", "clear"):
        detail.append({"label": "Syllabus", "from": "syllabus",
                       "to": "put back as it was" if p["syllabus"]["action"] == "restore" else "emptied"})
    detail += [{"label": r["title"], "from": r["kind"], "to": "left: " + r["reason"]}
               for r in rows if r["action"] == "leave"]
    gate(p["fingerprint"], p["sentence"], detail)

    removed: list[dict] = []          # what this run took out of Canvas
    left: list[dict] = [{"kind": r["kind"], "title": r["title"], "reason": r["reason"]}
                        for r in rows if r["action"] == "leave"]
    failures: list[dict] = []
    blocked: dict[tuple, str] = {}    # content that must stay because its module place is still there
    changes = 0
    deleted_mods: list[dict] = []

    with buildout._lock(build):
        # 1) Module items and modules first, so nothing points at deleted content.
        log("taking it out of the modules", 1, 4)
        for m in p["modules"]:
            if m["delete"]:
                try:
                    client.delete_module(cid, m["id"])
                    changes += 1
                    deleted_mods.append(m)
                    removed.append({"kind": "module", "title": m["name"], "did": "deleted"})
                except Exception as exc:  # noqa: BLE001 -- name it and carry on
                    failures.append({"title": m["name"], "attempted": "delete the module",
                                     "reason": error_text(exc)})
                    for h in m["holds"]:
                        blocked[tuple(h)] = f"its module '{m['name']}' could not be deleted"
                continue
            for i in m["remove"]:
                try:
                    client.delete_module_item(cid, m["id"], i["id"])
                    changes += 1
                except Exception as exc:  # noqa: BLE001
                    failures.append({"title": i["title"] or m["name"],
                                     "attempted": f"take it out of the module '{m['name']}'",
                                     "reason": error_text(exc)})
                    if i.get("ident"):
                        blocked[tuple(i["ident"])] = f"it could not be taken out of the module '{m['name']}'"
            if m["rename_to"]:
                try:
                    client.update_module(cid, m["id"], name=m["rename_to"])
                    changes += 1
                    removed.append({"kind": "module", "title": m["rename_to"],
                                    "did": f"renamed back from '{m['name']}'"})
                except Exception as exc:  # noqa: BLE001
                    failures.append({"title": m["name"], "attempted": f"rename it back to '{m['rename_to']}'",
                                     "reason": error_text(exc)})
            if m["reason"] and not m["rename_to"]:
                left.append({"kind": "module", "title": m["name"], "reason": m["reason"]})

        # 2) The content, quizzes and discussions before plain assignments and pages.
        log("deleting what it created", 2, 4)
        removers = {"page": client.delete_page, "assignment": client.delete_assignment,
                    "discussion": client.delete_discussion, "quiz": client.delete_quiz}
        deleted_rows: list[dict] = []
        for kind in DELETE_ORDER:
            for r in rows:
                if r["action"] != "delete" or r["kind"] != kind:
                    continue
                why = blocked.get((kind, str(r["id"])))
                if why:
                    left.append({"kind": kind, "title": r["title"], "reason": why})
                    continue
                try:
                    removers[kind](cid, r["id"])
                    changes += 1
                    deleted_rows.append(r)
                    removed.append({"kind": kind, "title": r["title"], "did": "deleted"})
                except Exception as exc:  # noqa: BLE001
                    reason = error_text(exc)
                    if kind == "page" and re.search(r"front", reason, re.I):
                        reason = ("Canvas does not let the course's home page be deleted. It was left; "
                                  "choose another home page in Canvas, then delete it there.")
                    failures.append({"title": r["title"], "attempted": f"delete the {kind}", "reason": reason})

        # 3) The syllabus.
        log("the syllabus", 3, 4)
        syllabus_done = False
        syl = p["syllabus"]
        if syl and syl["action"] in ("restore", "clear"):
            try:
                client.update_course_content(cid, syllabus_body=p["_syllabus_body"] or "")
                changes += 1
                syllabus_done = True
                removed.append({"kind": "syllabus", "title": "Syllabus",
                                "did": "put back as it was" if syl["action"] == "restore" else "emptied"})
            except Exception as exc:  # noqa: BLE001
                failures.append({"title": "Syllabus",
                                 "attempted": "put the old syllabus back" if syl["action"] == "restore"
                                 else "empty the syllabus", "reason": error_text(exc)})
        elif syl:
            left.append({"kind": "syllabus", "title": "Syllabus", "reason": syl["reason"]})

        # 4) This computer agrees with Canvas.
        undone = not failures and not any(r["action"] == "leave" and r["reason"] in RETRY for r in rows)
        _settle(build, p, removed=deleted_rows + gone_rows, removed_mods=deleted_mods + gone_mods,
                syllabus_done=syllabus_done, mark=undone,
                summary={"removed": changes, "left": len(left), "failures": len(failures)})
    log("done", 4, 4)

    did = []
    n_del = sum(1 for x in removed if x["did"] == "deleted" and x["kind"] != "module")
    n_mod = sum(1 for x in removed if x["did"] == "deleted" and x["kind"] == "module")
    if n_del:
        did.append(f"deleted {_n(n_del, 'item')}")
    if n_mod:
        did.append(f"deleted {_n(n_mod, 'module')}")
    n_out = p["counts"]["module_items"] - sum(1 for f in failures if f["attempted"].startswith("take it out"))
    if n_out > 0:
        did.append(f"took {_n(n_out, 'item')} out of modules that stay")
    n_ren = sum(1 for x in removed if x["did"].startswith("renamed back"))
    if n_ren:
        did.append(f"gave {_n(n_ren, 'module')} back {'its' if n_ren == 1 else 'their'} old name")
    if syllabus_done:
        did.append("put the old syllabus back" if syl["action"] == "restore" else "emptied the syllabus")
    sentence = (f"Took the build-out of {when(p['at'])} back out of {p['course_name']}: "
                + (_and(did) or "nothing was changed")
                + (f"; {_n(len(left), 'thing')} left as {'it was' if len(left) == 1 else 'they were'}" if left else "")
                + (f"; {len(failures)} could not be done" if failures else "") + ".")
    out = {"plan": public(p), "applied": True, "undone": undone, "removed": removed, "left": left,
           "failures": failures, "count": changes, "sentence": sentence,
           "review_url": course_url(app.cfg.base_url, cid, "/modules")}
    if left:
        # Not a clean success: some of it is still in Canvas, each one named with its reason.
        out["problems"] = [f"'{x['title']}': {x['reason']}" for x in left]
    return out


def _settle(build: BuildDir, p: dict, removed: list[dict], removed_mods: list[dict],
            syllabus_done: bool, mark: bool, summary: dict) -> None:
    """Make this computer agree with Canvas after a take-back."""
    at = buildout.now_iso()
    with buildout._lock(build):
        keys = [r["key"] for r in removed if r.get("key")]
        if syllabus_done:
            keys.append("syllabus")
        plan = buildout.load(build)
        if plan and keys:
            for k in keys:
                (plan.get("sent") or {}).pop(k, None)
                did = ((plan.get("items") or {}).get(k) or {}).get("draft_id")
                d = build.draft(did) if did else None
                if d and d.get("placed"):
                    d["placed"] = None
                    d["updated_at"] = at
                    build.save_draft(d)
            buildout.save(build, plan)
        st = statemod.load(build)
        changed = False
        for r in removed:
            section = {v: k for k, v in SECTION_KIND.items()}.get(r["kind"])
            bucket = st.get(section) if section else None
            if not isinstance(bucket, dict):
                continue
            for k, v in list(bucket.items()):
                ident = v.get("url") if isinstance(v, dict) else v
                if str(ident) == str(r["id"]):
                    bucket.pop(k)
                    changed = True
        for m in removed_mods:
            mine = st.get("buildout_modules") or {}
            for k, v in list(mine.items()):
                if str(v) == str(m["id"]):
                    mine.pop(k)
                    changed = True
        if syllabus_done:
            st["buildout_syllabus"] = bool(p.get("earlier_syllabus"))
            changed = True
        if changed:
            statemod.save(build, st)
        if mark:
            rows = build.read_json(buildout.sends_path(build), []) or []
            for r in rows:
                if isinstance(r, dict) and r.get("id") == p["send"]:
                    r["undone_at"] = at
                    r["undone"] = summary
            build.write_json(buildout.sends_path(build), rows)


# ------------------------------------------------------------------ route
@route("POST", ROUTE, AREA)
def unsend_route(req):
    cid = req.params["cid"]
    app = req.app
    body = req.body or {}
    send_id = str(body.get("send") or "").strip() or None
    do_apply = bool(body.get("apply"))
    token = req.confirm
    _, refusal = which(BuildDir(app.course_dir(cid), cid), send_id)
    if refusal:
        raise HTTPError(400, refusal)

    def job(log):
        from ..courseops.common import Refused
        if not do_apply:
            log("reading the course")
            try:
                return {"plan": public(unsend_plan(app, cid, send_id)), "applied": False}
            except ValueError as exc:
                raise Refused(str(exc)) from None

        def gate(payload, sentence, detail):
            app._gate("build.course.unsend", payload, sentence, token, detail=json.dumps(detail[:60]),
                      what="taking a build-out back out of the course")
        try:
            out = unsend(app, cid, send_id, gate, log)
        except ValueError as exc:
            raise Refused(str(exc)) from None
        if out.get("count"):
            # Sending again is the way forward, so there is no undo for this one.
            ledger.record(app.course_dir(cid), AREA, out["sentence"],
                          url=course_url(app.cfg.base_url, cid, "/modules"), count=out["count"],
                          kind="buildout.unsend")
        try:
            out["state"] = buildout.status(app, cid)
        except Exception:  # noqa: BLE001 -- the page reads it again
            pass
        return out
    return req.job("build.course.unsend", job)


__all__ = ["sends", "which", "unsend_plan", "unsend", "public", "when"]
