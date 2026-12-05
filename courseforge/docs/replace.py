"""Put a converted file in Canvas in place of the old one, everywhere.

A converted deck has a new name (week3.pptx, not week3.ppt), so to Canvas it
is a different file, and every module item and every link to the old file
keeps serving the old one. "Replace everywhere" fixes that in one go:

  1. upload the new file into the old one's folder;
  2. rewrite every page, assignment, discussion, quiz description and the
     syllabus that links to the old file so it links to the new one (and
     shows the new name where it showed the old);
  3. recreate each module item that pointed at the old file, in the same
     module, at the same position and indent, pointing at the new one, then
     delete the old item (Canvas cannot retarget an item in place);
  4. hide the old file. It is not deleted.

Everything it changes is written down first (replace.json beside the item),
so undo() can put it all back: the old file visible, the links and module
items pointing at it again, and the new file hidden. Every write goes through
the content-scoped client; nothing here can reach student data.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

# /courses/1/files/456, /files/456/download, .../api/v1/courses/1/files/456
_LINK = re.compile(r"(/files/)(\d+)(?=[/?#\"'\s<&]|$)")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _name_pattern(name: str) -> re.Pattern:
    # "week3.ppt" must not match inside "week3.pptx".
    return re.compile(re.escape(name) + r"(?![A-Za-z0-9])")


def relink(body: str, old_id, new_id, old_name: str = "", new_name: str = "") -> str:
    """The body with every link to old_id pointed at new_id, and the old file
    name shown as the new one. Bodies that do not link the file come back as
    they were."""
    old_id, new_id = str(old_id), str(new_id)
    if not any(m.group(2) == old_id for m in _LINK.finditer(body or "")):
        return body
    out = _LINK.sub(lambda m: m.group(1) + new_id if m.group(2) == old_id else m.group(0), body)
    if old_name and new_name and old_name != new_name:
        out = _name_pattern(old_name).sub(new_name.replace("\\", "\\\\"), out)
    return out


def find_references(client, cid, file_ids) -> dict:
    """Read-only: who points at these files. {file_id: {bodies, module_items}}."""
    want = {str(f) for f in file_ids}
    refs = {f: {"bodies": [], "module_items": []} for f in want}
    for b in client.iter_content_bodies(cid):
        hit = {m.group(2) for m in _LINK.finditer(b.get("body") or "")} & want
        for fid in hit:
            refs[fid]["bodies"].append({"kind": b["kind"], "id": b["id"], "title": b.get("title") or ""})
    for mod in client.modules(cid, include_items=True):
        for item in mod.get("items") or []:
            fid = str(item.get("content_id") or "")
            if item.get("type") == "File" and fid in want:
                refs[fid]["module_items"].append({
                    "module_id": mod.get("id"), "module": mod.get("name") or "",
                    "id": item.get("id"), "title": item.get("title") or "",
                    "position": item.get("position"), "indent": item.get("indent") or 0,
                    "published": item.get("published"),
                    "completion_requirement": item.get("completion_requirement")})
    return refs


def _item_body(ref: dict, content_id, title: str) -> dict:
    body = {"type": "File", "content_id": int(content_id) if str(content_id).isdigit() else content_id,
            "title": title, "indent": ref.get("indent") or 0}
    if ref.get("position"):
        body["position"] = ref["position"]
    if ref.get("published") is not None:
        body["published"] = bool(ref["published"])
    req = ref.get("completion_requirement") or {}
    if req.get("type"):
        body["completion_requirement"] = {k: v for k, v in req.items()
                                          if k in ("type", "min_score") and v is not None}
    return body


def _retitle(title: str, old_name: str, new_name: str) -> str:
    return _name_pattern(old_name).sub(new_name, title) if old_name and title else title


def replace(client, cid, *, old_id, old_name: str, folder_id, new_path: Path,
            new_name: str, content_type: str, record_path: Path, log=lambda *a, **k: None) -> dict:
    """Do it. Writes record_path as it goes, so a run that stops halfway can
    still be undone for the parts that happened."""
    rec = {"at": now_iso(), "old_id": str(old_id), "old_name": old_name,
           "new_name": new_name, "folder_id": folder_id, "new_id": None,
           "bodies": [], "module_items": [], "old_hidden": False, "errors": []}

    def save():
        import json
        Path(record_path).write_text(json.dumps(rec, indent=1), encoding="utf-8")

    log(f"{old_name}: uploading {new_name}")
    resp = client.upload_course_file(cid, new_name, Path(new_path), folder_id=folder_id,
                                     content_type=content_type, on_duplicate="rename")
    rec["new_id"] = str((resp or {}).get("id") or "")
    rec["new_name"] = (resp or {}).get("display_name") or new_name
    save()
    if not rec["new_id"]:
        raise RuntimeError("Canvas did not say what id the uploaded file got")

    refs = find_references(client, cid, [old_id])[str(old_id)]
    for b in refs["bodies"]:
        try:
            before = client.read_content_body(cid, b["kind"], b["id"])
            after = relink(before, old_id, rec["new_id"], old_name, rec["new_name"])
            if after != before:
                client.write_content_body(cid, b["kind"], b["id"], after)
                rec["bodies"].append({**b, "written": True})
                log(f"{old_name}: relinked {b['kind']} \"{b['title']}\"")
        except Exception as exc:  # noqa: BLE001
            rec["errors"].append(f"{b['kind']} {b['title']}: {type(exc).__name__}: {exc}")
        save()

    for ref in refs["module_items"]:
        try:
            made = client.add_module_item(cid, ref["module_id"], _item_body(
                ref, rec["new_id"], _retitle(ref["title"], old_name, rec["new_name"])))
            client.delete_module_item(cid, ref["module_id"], ref["id"])
            rec["module_items"].append({**ref, "new_item_id": (made or {}).get("id")})
            log(f"{old_name}: module \"{ref['module']}\" now opens {rec['new_name']}")
        except Exception as exc:  # noqa: BLE001
            rec["errors"].append(f"module {ref['module']}: {type(exc).__name__}: {exc}")
        save()

    try:
        client.set_file_hidden(old_id, True)
        rec["old_hidden"] = True
        log(f"{old_name}: hidden in Files (not deleted)")
    except Exception as exc:  # noqa: BLE001
        rec["errors"].append(f"hiding {old_name}: {type(exc).__name__}: {exc}")
    save()
    return rec


def undo(client, cid, rec: dict, log=lambda *a, **k: None) -> dict:
    """Put back what replace() changed. Links are rewritten from what each
    body says now, so an edit someone made since is kept."""
    errors = []
    old_id, new_id = rec["old_id"], rec.get("new_id")
    if rec.get("old_hidden"):
        try:
            client.set_file_hidden(old_id, False)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"showing {rec['old_name']}: {exc}")
    if new_id:
        for b in rec.get("bodies") or []:
            try:
                now = client.read_content_body(cid, b["kind"], b["id"])
                back = relink(now, new_id, old_id, rec.get("new_name") or "", rec["old_name"])
                if back != now:
                    client.write_content_body(cid, b["kind"], b["id"], back)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{b['kind']} {b.get('title')}: {exc}")
        for ref in rec.get("module_items") or []:
            try:
                client.add_module_item(cid, ref["module_id"], _item_body(ref, old_id, ref["title"]))
                if ref.get("new_item_id"):
                    client.delete_module_item(cid, ref["module_id"], ref["new_item_id"])
            except Exception as exc:  # noqa: BLE001
                errors.append(f"module {ref.get('module')}: {exc}")
        try:
            client.set_file_hidden(new_id, True)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"hiding {rec.get('new_name')}: {exc}")
    log(f"{rec['old_name']}: put back" + (f" with {len(errors)} problem(s)" if errors else ""))
    return {"errors": errors, "at": now_iso()}
