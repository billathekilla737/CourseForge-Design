"""Picture descriptions written by Claude are drafts until a person decides.

Why this exists: a designer found about half of an earlier tool's AI-written
picture descriptions wrong. So nothing Claude writes goes into a file that is
uploaded, or reaches Canvas, until a person has looked at the picture and
accepted the words (as they are) or written their own.

Word and PowerPoint keep everything in work/fixes.json, the file Upload and
the Visit area already read:

    alts     {key: text}           every description, draft or final
    sources  {key: who}            "model"    Claude's draft, not accepted
                                   "accepted" a person accepted Claude's words
                                   "human"    a person wrote or edited it
    review   {key: {state, draft, model, drafted_at, at, note}}
             the history: Claude's own words, which model, when, and what a
             person decided (accepted, edited, decoration, skipped, rejected)

Only "accepted" and "human" (and a description with no record of who wrote
it, which has always been treated as a person's) are written into the fixed
copy. `applied()` is that view, and the only one apply, verify and the upload
fingerprint ever see.

PDFs keep the same three things per picture hash in alt.json, alt-sources.json
("claude" for a draft) and alt-review.json; see pdf/course_pdfs.py.

"Report a bad description" saves an example on this computer only, in the
app's data folder: never in the repo and never sent anywhere.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

MAX_ALT = 110
REVIEW_VERSION = 1

# Who wrote a description.
DRAFT = "model"            # Claude's words, waiting for a person
ACCEPTED = "accepted"      # a person accepted Claude's words as they are
HUMAN = "human"            # a person wrote or changed the words
FINAL = (ACCEPTED, HUMAN)

# One lock for every read-modify-write of a fixes.json: a describe run saves
# its drafts batch by batch while a person accepts pictures on the review
# screen, and neither may lose the other's work.
FIXES_LOCK = threading.RLock()

# The filters on the review screen, and which states each one shows.
FILTERS = {
    "todo": ("draft", "missing", "rejected"),
    "accepted": ("accepted", "written"),
    "skipped": ("skipped",),
    "decoration": ("decoration",),
}
REVIEWED = ("accepted", "written", "decoration")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clip(text) -> str:
    text = " ".join(str(text or "").split())
    if len(text) > MAX_ALT:
        text = text[:MAX_ALT - 1].rstrip() + "."
    return text


def _plural(n: int, one: str, many: str | None = None) -> str:
    return "%d %s" % (n, one if n == 1 else (many or one + "s"))


# --------------------------------------------------------------- fixes.json

def is_final(sources: dict, alts: dict, key) -> bool:
    """A description that may be written into the uploaded file."""
    key = str(key)
    if alts.get(key) is None:
        return False
    src = sources.get(key)
    return src in FINAL or src is None


def applied(fixes: dict | None) -> dict:
    """The fixes as they go into the file: drafts left out."""
    fixes = dict(fixes or {})
    alts = fixes.get("alts") or {}
    sources = fixes.get("sources") or {}
    fixes["alts"] = {k: v for k, v in alts.items() if v is not None and is_final(sources, alts, k)}
    for k in ("review", "sources", "saved_at", "described_at", "no_picture", "review_version"):
        fixes.pop(k, None)
    return fixes


def draft_text(fixes: dict | None, key) -> str | None:
    """Claude's own words for this picture, whatever was decided about them."""
    fixes = fixes or {}
    key = str(key)
    rec = (fixes.get("review") or {}).get(key) or {}
    if isinstance(rec.get("draft"), str):
        return rec["draft"]
    if (fixes.get("sources") or {}).get(key) == DRAFT:
        val = (fixes.get("alts") or {}).get(key)
        return val if isinstance(val, str) else None
    return None


def item_state(fixes: dict | None, key) -> str:
    """draft, skipped, accepted, written, decoration, rejected or missing."""
    fixes = fixes or {}
    key = str(key)
    alts = fixes.get("alts") or {}
    sources = fixes.get("sources") or {}
    rec = (fixes.get("review") or {}).get(key) or {}
    val = alts.get(key)
    if val is not None:
        if sources.get(key) == DRAFT:
            return "skipped" if rec.get("state") == "skipped" else "draft"
        if val == "":
            return "decoration"
        return "accepted" if sources.get(key) == ACCEPTED else "written"
    if rec.get("state") == "skipped":
        return "skipped"                  # decided later; a rejection still stands
    if rec.get("state") == "rejected" or rec.get("rejected"):
        return "rejected"
    return "missing"


def is_rejected(fixes: dict | None, key) -> bool:
    """A person turned Claude's draft for this picture down. Remembered apart
    from the screen's state, so skipping it later never offers it to Claude
    again."""
    rec = ((fixes or {}).get("review") or {}).get(str(key)) or {}
    return bool(rec.get("rejected")) or rec.get("state") == "rejected"


def has_live_draft(fixes: dict | None, key) -> bool:
    """Claude's words are waiting for this picture (a draft, maybe skipped)."""
    fixes = fixes or {}
    key = str(key)
    return (fixes.get("alts") or {}).get(key) is not None and \
        (fixes.get("sources") or {}).get(key) == DRAFT


def merge_drafts(fixes: dict | None, drafts: dict, model: str | None = None,
                 at: str | None = None) -> tuple[dict, int]:
    """Add Claude's descriptions as drafts. A person's description, an
    accepted one and a draft a person rejected (the same words again) are
    never replaced. Returns (fixes, how many were added)."""
    out = dict(fixes or {})
    alts = dict(out.get("alts") or {})
    sources = dict(out.get("sources") or {})
    review = {k: dict(v) for k, v in (out.get("review") or {}).items()}
    at = at or now_iso()
    added = 0
    for key, text in (drafts or {}).items():
        key = str(key)
        text = clip(text)
        if is_final(sources, alts, key):
            continue
        rec = review.get(key) or {}
        if rec.get("state") == "rejected" or rec.get("rejected"):
            continue                      # a person said no; it is theirs to write now
        alts[key] = text
        sources[key] = DRAFT
        review[key] = {"state": "draft", "draft": text, "by": "claude",
                       "model": model or "", "drafted_at": at}
        added += 1
    out.update(alts=alts, sources=sources, review=review, review_version=REVIEW_VERSION)
    out.setdefault("table_headers", True)
    return out, added


def migrate_fixes(fixes: dict, uploaded: bool, at: str | None = None) -> dict:
    """fixes.json written before review existed, read once.

    A description Claude wrote then was put straight into the file. If that
    file has not been uploaded since, the description becomes a draft waiting
    for a person. If it was uploaded as it stands, it is already in Canvas:
    it is kept as it is, marked as accepted before review existed, so this
    change does not quietly take descriptions out of a live course. A
    person's own description stays a person's.
    """
    out = dict(fixes or {})
    if out.get("review_version") == REVIEW_VERSION:
        return out                        # already read once
    alts = dict(out.get("alts") or {})
    sources = dict(out.get("sources") or {})
    review = {k: dict(v) for k, v in (out.get("review") or {}).items()}
    at = at or now_iso()
    for key, src in list(sources.items()):
        if src not in ("model", "claude") or alts.get(key) is None:
            continue
        text = alts[key]
        if uploaded:
            sources[key] = ACCEPTED
            review[key] = {"state": "accepted", "draft": text, "by": "claude", "model": "",
                           "drafted_at": out.get("described_at") or "", "at": at,
                           "note": "Already in Canvas from an upload made before review existed"}
        else:
            sources[key] = DRAFT
            review.setdefault(key, {"state": "draft", "draft": text, "by": "claude", "model": "",
                                    "drafted_at": out.get("described_at") or ""})
    out.update(alts=alts, sources=sources, review=review, review_version=REVIEW_VERSION)
    return out


def decide(fixes: dict | None, key, action: str, text: str = "") -> dict:
    """One person's decision about one picture. Returns the new fixes.

    accept      Claude's draft goes in as it is
    edit        the person's words go in (the same words as the draft count
                as accepting it)
    decoration  read as nothing
    skip        decide later; nothing goes in
    reject      the draft is not offered again; a person writes this one
    """
    out = dict(fixes or {})
    key = str(key)
    alts = dict(out.get("alts") or {})
    sources = dict(out.get("sources") or {})
    review = {k: dict(v) for k, v in (out.get("review") or {}).items()}
    rec = review.get(key) or {}
    draft = draft_text(out, key)
    state = item_state(out, key)
    at = now_iso()
    if action == "accept":
        # Claude's draft may be "" (Claude says the picture is decoration):
        # accepting confirms that.
        if draft is None or not has_live_draft(out, key):
            raise ValueError("There is no draft from Claude waiting here to accept. "
                             "Type a description and choose Save my edit.")
        alts[key] = clip(draft)
        sources[key] = ACCEPTED
        rec.update(state="accepted", at=at)
    elif action == "edit":
        words = clip(text)
        if not words:
            raise ValueError("Type what the picture shows, or choose It is only decoration.")
        alts[key] = words
        if draft and words == clip(draft) and has_live_draft(out, key):
            sources[key] = ACCEPTED
            rec.update(state="accepted", at=at)
        else:
            sources[key] = HUMAN
            rec.update(state="edited", at=at)
    elif action == "decoration":
        alts[key] = ""
        sources[key] = HUMAN
        rec.update(state="decoration", at=at)
    elif action == "skip":
        if state in REVIEWED:
            raise ValueError("This picture is already done. Change its words instead.")
        rec.update(state="skipped", at=at)
    elif action == "reject":
        if sources.get(key) == DRAFT:
            alts.pop(key, None)
            sources.pop(key, None)
        if state not in REVIEWED:
            rec.update(state="rejected", at=at)
        rec["rejected"] = True
        rec["rejected_at"] = at
    else:
        raise ValueError("Unknown action %r." % action)
    if rec:
        rec.setdefault("draft", draft)
        review[key] = rec
    out.update(alts=alts, sources=sources, review=review, review_version=REVIEW_VERSION)
    out.setdefault("table_headers", True)
    out["saved_at"] = at
    return out


def counts_for(states: list[str], drafts: list[bool] | None = None) -> dict:
    """Counts for the screen and the hub. `drafts` says, per state, whether
    Claude's words are waiting: a picture skipped with no draft has no
    description, and is never counted as a draft."""
    c = {s: 0 for s in ("draft", "skipped", "accepted", "written", "decoration",
                        "rejected", "missing")}
    empty_skips = 0
    for n, s in enumerate(states):
        c[s] = c.get(s, 0) + 1
        if s == "skipped" and drafts is not None and not drafts[n]:
            empty_skips += 1
    total = len(states)
    reviewed = sum(c[s] for s in REVIEWED)
    return {**c, "total": total, "reviewed": reviewed,
            "to_review": c["draft"] + c["missing"] + c["rejected"],
            "drafts": c["draft"] + c["skipped"] - empty_skips,
            "no_description": c["missing"] + c["rejected"] + empty_skips,
            "described": reviewed}


def progress_sentence(c: dict) -> str:
    return "%s of %s reviewed" % (f"{c['reviewed']:,}", f"{c['total']:,}")


def picture_counts(fixes: dict | None, keys) -> dict:
    """For one file's flagged pictures: drafts, none, described."""
    drafts = none = done = 0
    for key in keys:
        s = item_state(fixes, key)
        if s in ("draft", "skipped") and has_live_draft(fixes, key):
            drafts += 1
        elif s in REVIEWED:
            done += 1
        else:
            none += 1
    return {"drafts": drafts, "none": none, "described": done}


def unreviewed_note(drafts: int, none: int, carries: str) -> str:
    """The sentence Upload says about pictures nobody has decided on."""
    if not drafts and not none:
        return ""
    bits = []
    if drafts:
        bits.append(_plural(drafts, "picture") + " with only a draft from Claude")
    if none:
        bits.append(_plural(none, "picture") + " with no description")
    return " and ".join(bits) + ": " + carries


# --------------------------------------------------------- Word, PowerPoint

def _where(it, im) -> str:
    if im.get("slide"):
        return "slide %s" % im["slide"]
    m = re.match(r"img(\d+)$", str(im.get("key") or ""))
    return "picture %d in the document" % (int(m.group(1)) + 1) if m else "in the document"


def office_items(app, cid, kind) -> list[dict]:
    """Every flagged picture in this kind's files, for the review screen."""
    from urllib.parse import quote
    from . import gateway
    out = []
    for it in gateway.items(app, cid, kind):
        rep = it.report or {}
        if not rep or rep.get("unsupported") or rep.get("unreadable"):
            continue
        fixes = it.fixes or {}
        alts = fixes.get("alts") or {}
        review = fixes.get("review") or {}
        sources = fixes.get("sources") or {}
        name = it.meta.get("display_name") or it.id
        for im in rep.get("images") or []:
            key = str(im.get("key"))
            if not im.get("needs_alt") and key not in review and sources.get(key) != DRAFT:
                continue
            state = item_state(fixes, key)
            rec = review.get(key) or {}
            draft = draft_text(fixes, key)
            has_pic = bool(im.get("path")) and Path(im["path"]).is_file()
            val = alts.get(key)
            out.append({
                "id": "%s:%s" % (it.id, key), "file_id": it.id, "key": key,
                "file": name, "where": _where(it, im),
                "picture": ("/api/a11y/%s/%s/picture?file=%s&key=%s"
                            % (quote(str(cid)), kind.id, quote(it.id), quote(key))) if has_pic else "",
                "context": im.get("slide_context") or "",
                "current": im.get("current_alt") or "",
                "draft": draft or "",
                # Claude's words are waiting (they may be "": Claude says decoration)
                "has_draft": has_live_draft(fixes, key),
                "text": val if (isinstance(val, str) and state in REVIEWED) else "",
                "state": state,
                "model": rec.get("model") or "",
                "drafted_at": rec.get("drafted_at") or "",
                "decided_at": rec.get("at") or "",
                "note": rec.get("note") or "",
                "rejected": bool(rec.get("rejected")),
            })
    return out


def office_review(app, cid, kind, filter_: str | None = None) -> dict:
    items = office_items(app, cid, kind)
    c = counts_for([i["state"] for i in items], [i["has_draft"] for i in items])
    if filter_ in FILTERS:
        shown = [i for i in items if i["state"] in FILTERS[filter_]]
    else:
        shown = items
    return {"items": shown, "counts": c, "progress": progress_sentence(c),
            "filter": filter_ or "all", "limit": MAX_ALT, "bad": bad_summary(app),
            "carries": ("Until a person accepts one, a picture keeps what the file has "
                        "now (often nothing) in the copy that is uploaded.")}


def office_decide(app, cid, kind, file_id, key, action: str, text: str = "",
                  note: str = "") -> dict:
    from . import describe as _describe
    from . import gateway
    key = str(key)
    with FIXES_LOCK:
        it = next(iter(gateway.items(app, cid, kind, [str(file_id)])), None)
        if it is None or not it.report:
            raise FileNotFoundError("That file is not scanned on this computer.")
        image = next((im for im in it.report.get("images") or [] if str(im.get("key")) == key), None)
        if image is None:
            raise FileNotFoundError("That picture is not in the file's scan.")
        before = it.fixes or {}
        draft = draft_text(before, key)
        if action == "report":
            if draft is None:
                raise ValueError("There is no description from Claude here to report.")
            fixes = decide(before, key, "reject")
            words = clip(text)
            if words and words != clip(draft or ""):
                fixes = decide(fixes, key, "edit", words)
        else:
            fixes = decide(before, key, action, text)
        gateway.write_json(it.fixes_path, fixes)
        it.fixes = fixes
    saved = None
    if action == "report":
        rec = (fixes.get("review") or {}).get(key) or {}
        written = (fixes.get("alts") or {}).get(key)
        saved = save_bad(app, {
            "area": kind.label, "course_id": str(cid),
            "file": it.meta.get("display_name") or it.id, "where": _where(it, image),
            "draft": draft or "", "written_instead": written if (fixes.get("sources") or {}).get(key) == HUMAN else "",
            "note": " ".join(str(note or "").split())[:200],
            "context": image.get("slide_context") or "", "current_alt": image.get("current_alt") or "",
            "model": rec.get("model") or "", "drafted_at": rec.get("drafted_at") or "",
        }, _describe.picture_for_browser(it.dir, image))
    item = next((i for i in office_items(app, cid, kind) if i["id"] == "%s:%s" % (it.id, key)), None)
    out = office_review(app, cid, kind)
    return {"item": item, "counts": out["counts"], "progress": out["progress"],
            "bad": out["bad"], "saved": saved}


# ------------------------------------------------------ bad descriptions

def data_root(app) -> Path:
    """The app's data folder. Never the repo: the store's root, or the folder
    the course folders sit in."""
    root = getattr(getattr(app, "store", None), "root", None)
    if root:
        return Path(root)
    probe = Path(app.course_dir("_probe"))
    try:
        probe.rmdir()                     # only made to learn where course folders live
    except OSError:
        pass
    return probe.parent


def bad_dir(app) -> Path:
    return data_root(app) / "bad-descriptions"


def save_bad(app, example: dict, picture: Path | str | None) -> dict:
    """One example, kept on this computer: what Claude wrote, what the person
    wrote instead, the note, the text around it, where it was, which model,
    when, and a copy of the picture. Nothing is sent anywhere."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = bad_dir(app) / ("%s-%s" % (stamp, uuid.uuid4().hex[:6]))
    folder.mkdir(parents=True, exist_ok=True)
    pic_name = ""
    if picture and Path(picture).is_file():
        pic_name = "picture" + (Path(picture).suffix.lower() or ".png")
        try:
            shutil.copyfile(str(picture), str(folder / pic_name))
        except OSError:
            pic_name = ""
    record = {"saved_at": now_iso(), **example, "picture": pic_name,
              "picture_note": "" if pic_name else "no picture could be copied for this one"}
    with open(folder / "example.json", "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=1, ensure_ascii=False)
    return {"id": folder.name, "path": str(folder)}


def bad_list(app) -> list[Path]:
    root = bad_dir(app)
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_dir() and (p / "example.json").is_file())


def bad_summary(app) -> dict:
    try:
        n = len(bad_list(app))
        folder = str(bad_dir(app))
    except Exception:  # noqa: BLE001
        n, folder = 0, ""
    return {"count": n, "folder": folder}


def bad_zip(app) -> Path:
    """Every saved example in one zip, beside the folder (not inside it), for
    the designer to attach to an email. Made here; nothing is sent."""
    examples = bad_list(app)
    if not examples:
        raise FileNotFoundError("No bad descriptions have been saved on this computer yet.")
    out_dir = data_root(app) / "bad-descriptions-export"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / ("bad-descriptions-%s.zip" % datetime.now().strftime("%Y%m%d-%H%M%S"))
    tmp = path.with_suffix(".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("README.txt",
                    "Picture descriptions Claude wrote that a designer marked as bad.\n"
                    "One folder per example: example.json (Claude's words, what the person "
                    "wrote instead, a note, the text around the picture, the file and where in "
                    "it, the model and the date) and a copy of the picture.\n")
        for ex in examples:
            for f in sorted(ex.iterdir()):
                if f.is_file():
                    zf.write(f, "%s/%s" % (ex.name, f.name))
    os.replace(tmp, path)
    # Keep the last few exports only; each one is a copy of the same folder.
    old = sorted(out_dir.glob("bad-descriptions-*.zip"))[:-3]
    for p in old:
        try:
            p.unlink()
        except OSError:
            pass
    return path


def open_bad_folder(app) -> dict:
    folder = bad_dir(app)
    folder.mkdir(parents=True, exist_ok=True)
    opened = False
    try:
        from ..courseops.export_import import open_folder
        opened = bool(open_folder(folder))
    except Exception:  # noqa: BLE001
        opened = False
    return {"opened": opened, "dir": str(folder)}
