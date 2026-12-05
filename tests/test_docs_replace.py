"""Old .ppt files: converted here, then put in Canvas in place of the old one.

Against a fake Canvas that keeps files, page bodies and module items, so the
test can look at the course before, after the replacement, and after undo.
The converter is stood in for (it needs Office); convert.py itself was run
against the real PowerPoint and Word on a development machine.
"""
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from courseforge.docs import convert, gateway, replace


def make_pptx(path, title="Week 3: Loops"):
    from pptx import Presentation
    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[5]).shapes.title.text = title
    prs.save(str(path))
    return path


class FakeCanvas:
    def __init__(self, root: Path):
        self.root = root
        self.next_id = 900
        self.files = {}              # id -> {display_name, folder_id, size, hidden, path}
        self.bodies = {}             # (kind, id) -> {title, body}
        self.mods = {}               # module_id -> {name, items: [...]}
        self.writes = []

    # -- files
    def add_file(self, fid, name, data=b"old ppt bytes", folder_id=7):
        p = self.root / f"canvas-{fid}"
        p.write_bytes(data)
        self.files[str(fid)] = {"id": int(fid), "display_name": name, "folder_id": folder_id,
                                "size": len(data), "hidden": False, "path": p,
                                "url": f"https://files.test/{fid}", "content-type": "x"}

    def course_files(self, cid):
        return [{k: v for k, v in f.items() if k != "path"} for f in self.files.values()]

    def course_folders(self, cid):
        return [{"id": 7, "full_name": "course files"}]

    def download_file(self, url, dest, expect_size=None):
        shutil.copyfile(self.files[url.rsplit("/", 1)[1]]["path"], dest)

    def upload_course_file(self, cid, name, path, folder_id=None, content_type="", on_duplicate="overwrite"):
        self.next_id += 1
        fid = str(self.next_id)
        dst = self.root / f"canvas-{fid}"
        shutil.copyfile(path, dst)
        self.files[fid] = {"id": int(fid), "display_name": name, "folder_id": folder_id,
                           "size": dst.stat().st_size, "hidden": False, "path": dst,
                           "url": f"https://files.test/{fid}", "content-type": content_type}
        self.writes.append(("upload", name))
        return {"id": int(fid), "display_name": name}

    def set_file_hidden(self, fid, hidden=True):
        self.files[str(fid)]["hidden"] = bool(hidden)
        self.writes.append(("hidden", str(fid), bool(hidden)))
        return {}

    # -- bodies
    def iter_content_bodies(self, cid):
        for (kind, ident), b in self.bodies.items():
            yield {"kind": kind, "id": ident, "title": b["title"], "body": b["body"]}

    def read_content_body(self, cid, kind, ident):
        return self.bodies[(kind, ident)]["body"]

    def write_content_body(self, cid, kind, ident, body):
        self.bodies[(kind, ident)]["body"] = body
        self.writes.append(("body", kind, ident))
        return {}

    # -- modules
    def modules(self, cid, include_items=False):
        return [{"id": mid, "name": m["name"], "items": [dict(i) for i in m["items"]]}
                for mid, m in self.mods.items()]

    def add_module_item(self, cid, mid, item):
        self.next_id += 1
        made = {**item, "id": self.next_id, "content_id": item["content_id"]}
        items = self.mods[mid]["items"]
        pos = item.get("position") or len(items) + 1
        items.insert(pos - 1, made)
        for i, it in enumerate(items, 1):
            it["position"] = i
        self.writes.append(("add_item", mid))
        return made

    def delete_module_item(self, cid, mid, item_id):
        items = self.mods[mid]["items"]
        self.mods[mid]["items"] = [i for i in items if i["id"] != item_id]
        for i, it in enumerate(self.mods[mid]["items"], 1):
            it["position"] = i
        self.writes.append(("delete_item", mid))
        return {}


class FakeStore:
    def courses(self):
        return [{"id": "101", "name": "CPT 1113 Intro to Programming"}]


class FakeApp:
    def __init__(self, root, content):
        self.root, self.content, self.store = Path(root), content, FakeStore()

    def course_dir(self, cid):
        p = self.root / str(cid)
        p.mkdir(parents=True, exist_ok=True)
        return p


class Relink(unittest.TestCase):
    def test_links_and_the_shown_name_move_to_the_new_file(self):
        body = ('<p><a href="/courses/101/files/456?wrap=1" data-api-endpoint="https://x/api/v1/courses/101/files/456">'
                'week3.ppt</a> and <a href="/courses/101/files/4567">another</a> and week3.pptx stays</p>')
        out = replace.relink(body, 456, 901, "week3.ppt", "week3.pptx")
        self.assertIn("/files/901?wrap=1", out)
        self.assertIn("/courses/101/files/901\"", out)
        self.assertIn("/files/4567", out, "a different file whose id starts the same was touched")
        self.assertIn(">week3.pptx</a>", out)
        self.assertNotIn("week3.pptxx", out, "the new name was put inside a name that already had it")

    def test_a_body_without_the_file_comes_back_untouched(self):
        body = "<p>see week3.ppt on paper</p>"
        self.assertEqual(replace.relink(body, 456, 901, "week3.ppt", "week3.pptx"), body)


class ConvertTells(unittest.TestCase):
    def test_nothing_to_convert_with_is_said_plainly(self):
        with mock.patch.object(convert, "engine_for", lambda ext: ""):
            out = convert.convert(Path("x.ppt"), Path(tempfile.gettempdir()) / "nope.pptx")
        self.assertFalse(out["ok"])
        self.assertIn("PowerPoint or LibreOffice", out["error"])

    def test_only_the_old_office_formats(self):
        self.assertEqual(convert.engine_for(".pdf"), "")


class ReplaceEverywhere(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-replace-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.canvas = FakeCanvas(self.tmp)
        self.canvas.add_file(456, "Week 3 lecture.ppt")
        self.canvas.add_file(457, "Week 4 lecture.pptx", data=make_pptx(self.tmp / "w4.pptx").read_bytes())
        self.canvas.bodies[("page", "week-3")] = {
            "title": "Week 3", "body": '<p>Slides: <a href="/courses/101/files/456/download">Week 3 lecture.ppt</a></p>'}
        self.canvas.bodies[("assignment", 31)] = {
            "title": "Lab 3", "body": '<p><a href="/courses/101/files/456?wrap=1">the slides</a></p>'}
        self.canvas.bodies[("page", "week-4")] = {"title": "Week 4", "body": "<p>No files here.</p>"}
        self.canvas.mods[11] = {"name": "Week 3", "items": [
            {"id": 501, "type": "Page", "title": "Week 3 overview", "position": 1, "indent": 0},
            {"id": 502, "type": "File", "content_id": 456, "title": "Week 3 lecture.ppt", "position": 2,
             "indent": 1, "published": True, "completion_requirement": {"type": "must_view"}},
            {"id": 503, "type": "Assignment", "title": "Lab 3", "position": 3, "indent": 0}]}
        self.app = FakeApp(self.tmp / "data", self.canvas)
        self.kind = gateway.KINDS["pptx"]

        def fake_convert(src, dst, timeout=0):
            make_pptx(dst)
            return {"ok": True, "engine": "office", "error": ""}
        p = mock.patch.object(convert, "convert", fake_convert)
        p.start()
        self.addCleanup(p.stop)

    def _row(self, fid):
        return next(r for r in gateway.state(self.app, "101", self.kind)["items"] if r["id"] == str(fid))

    def test_fetch_converts_and_scans_the_old_file(self):
        out = gateway.fetch(self.app, "101", self.kind)
        self.assertEqual(out["converted"], 1)
        row = self._row(456)
        self.assertTrue(row["converted"])
        self.assertTrue(row["scanned"])
        self.assertTrue(row["has_fixes"], "the conversion itself is something to upload")
        self.assertEqual(row["new_name"], "Week 3 lecture.pptx")
        self.assertEqual(row["problem"]["label"], "Old format")
        self.assertIn("Upload puts it in Canvas in place of", row["problem"]["why"])

    def test_the_plan_names_every_link_and_module_item(self):
        gateway.fetch(self.app, "101", self.kind)
        p = gateway.plan(self.app, "101", self.kind, ["456"])
        r = p["uploads"][0]
        self.assertTrue(r["replaces"])
        self.assertEqual((r["links"], r["module_items"]), (2, 1))
        self.assertIn("Replace 1 old-format PowerPoint file", p["sentence"])
        self.assertIn("2 link(s)", p["sentence"])
        self.assertEqual(self.canvas.writes, [], "a plan must not write")

    def test_replace_then_undo(self):
        gateway.fetch(self.app, "101", self.kind)
        seen = {}
        out = gateway.push(self.app, "101", self.kind, ["456"], apply=True,
                           gate=lambda payload, sentence, detail: seen.update(detail=json.loads(detail)))
        self.assertIn("2 link(s) and 1 module item(s) repointed", seen["detail"][0]["note"])
        new_id = out["uploaded"][0]["new_id"]
        c = self.canvas
        self.assertEqual(c.files[new_id]["display_name"], "Week 3 lecture.pptx")
        self.assertTrue(c.files["456"]["hidden"], "the old file was not hidden")
        self.assertIn("456", c.files, "the old file was deleted")
        self.assertIn(f"/files/{new_id}/download", c.bodies[("page", "week-3")]["body"])
        self.assertIn(">Week 3 lecture.pptx<", c.bodies[("page", "week-3")]["body"])
        self.assertIn(f"/files/{new_id}?wrap=1", c.bodies[("assignment", 31)]["body"])
        self.assertEqual(c.bodies[("page", "week-4")]["body"], "<p>No files here.</p>")
        items = c.mods[11]["items"]
        self.assertEqual([i["type"] for i in items], ["Page", "File", "Assignment"], "the order moved")
        f = items[1]
        self.assertEqual((str(f["content_id"]), f["title"], f["indent"]), (new_id, "Week 3 lecture.pptx", 1))
        self.assertEqual(f["completion_requirement"], {"type": "must_view"})
        self.assertEqual(self._row(456)["state"], "replaced")

        rp = gateway.restore_plan(self.app, "101", self.kind, ["456"])
        self.assertIn("Undo 1 replacement", rp["sentence"])
        back = gateway.restore(self.app, "101", self.kind, ["456"], gate=lambda *a: None)
        self.assertEqual(back["restored"][0]["file_id"], "456")
        self.assertFalse(c.files["456"]["hidden"])
        self.assertTrue(c.files[new_id]["hidden"])
        self.assertIn("/files/456/download", c.bodies[("page", "week-3")]["body"])
        self.assertIn(">Week 3 lecture.ppt<", c.bodies[("page", "week-3")]["body"])
        items = c.mods[11]["items"]
        self.assertEqual([i["type"] for i in items], ["Page", "File", "Assignment"])
        self.assertEqual(str(items[1]["content_id"]), "456")

    def test_a_converted_file_goes_up_with_what_is_left_named(self):
        """The .ppt in Canvas has every issue the converted copy has, plus the
        old format. Remaining issues are named; they do not hold it back."""
        def untitled(src, dst, timeout=0):
            from pptx import Presentation
            prs = Presentation()
            prs.slides.add_slide(prs.slide_layouts[6])      # no title
            prs.save(str(dst))
            return {"ok": True, "engine": "office", "error": ""}
        with mock.patch.object(convert, "convert", untitled):
            gateway.fetch(self.app, "101", self.kind)
        p = gateway.plan(self.app, "101", self.kind, ["456"])
        self.assertEqual(len(p["uploads"]), 1, p["blocked"])
        self.assertGreater(p["uploads"][0]["still_to_fix"], 0)
        seen = {}
        gateway.push(self.app, "101", self.kind, ["456"], apply=True,
                     gate=lambda payload, sentence, detail: seen.update(detail=json.loads(detail)))
        self.assertIn("still to fix after", seen["detail"][0]["note"])

    def test_a_modern_file_is_still_uploaded_over_its_original(self):
        """Only old formats take the replace path; .pptx keeps overwriting."""
        gateway.fetch(self.app, "101", self.kind)
        p = gateway.plan(self.app, "101", self.kind, ["457"])
        self.assertTrue(all(not r.get("replaces") for r in p["rows"]))

    def test_no_converter_leaves_it_alone_and_says_why(self):
        with mock.patch.object(convert, "convert",
                               lambda s, d, timeout=0: {"ok": False, "engine": "", "error": convert.what_is_needed(".ppt")}):
            out = gateway.fetch(self.app, "101", self.kind)
        self.assertEqual(out["unsupported"], ["Week 3 lecture.ppt"])
        row = self._row(456)
        self.assertEqual(row["state"], "unsupported")
        self.assertIn("PowerPoint or LibreOffice", row["convert_error"])
        self.assertFalse(row["has_fixes"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
