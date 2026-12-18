"""The visit: prep ahead, the report card, the questions, the summary.

A fake Canvas with real files built here (a deck with an undescribed picture
and an untitled slide, a document with a bold line standing in for a heading),
so the questions come from what the real scans report.
"""
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from courseforge import ledger
from courseforge.config import Config
from courseforge.docs import gateway
from courseforge.visit import core

REPO = Path(__file__).resolve().parent.parent


def _png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), (30, 90, 160)).save(buf, "PNG")
    return buf.getvalue()


def make_deck(path):
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "Parts of a cell"
    s.shapes.add_picture(io.BytesIO(_png()), Inches(1), Inches(2))
    prs.slides.add_slide(prs.slide_layouts[6])          # no title
    prs.save(str(path))


def make_doc(path):
    import docx
    d = docx.Document()
    d.add_heading("Week 1", level=1)
    d.add_paragraph("Read chapter one before class.")
    d.add_paragraph().add_run("Late work").bold = True
    d.add_paragraph("Late work loses ten percent a day.")
    d.save(str(path))


class FakeCanvas:
    def __init__(self, root: Path):
        self.root = root
        self.files = {}
        self.writes = []
        self.syllabus = "<p>Students with disabilities may request accommodations (ADA).</p>"

    def add(self, fid, name, maker):
        p = self.root / f"canvas-{fid}{Path(name).suffix}"
        maker(p)
        self.files[str(fid)] = {"id": int(fid), "display_name": name, "folder_id": 7,
                                "size": p.stat().st_size, "url": f"https://files.test/{fid}",
                                "content-type": "x", "path": p}

    def course_files(self, cid):
        return [{k: v for k, v in f.items() if k != "path"} for f in self.files.values()]

    def course_folders(self, cid):
        return [{"id": 7, "full_name": "course files"}]

    def download_file(self, url, dest, expect_size=None):
        shutil.copyfile(self.files[url.rsplit("/", 1)[1]]["path"], dest)

    def iter_content_bodies(self, cid):
        yield {"kind": "page", "id": "start", "key": "page_start", "title": "Start Here",
               "body": "<p>Welcome to the course. Read the syllabus first.</p>", "url": None,
               "published": True}

    def course_detail(self, cid, include=None):
        return {"id": cid, "name": "CPT 1113 Intro to Programming", "syllabus_body": self.syllabus}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if name.startswith(("update", "create", "delete", "upload", "write", "add_", "set_")):
            def write(*a, **k):
                self.writes.append(name)
                return {}
            return write
        return lambda *a, **k: []


class FakeStore:
    def courses(self):
        return [{"id": "101", "name": "CPT 1113 Intro to Programming"}]


class FakeApp:
    def __init__(self, root, content):
        self.root, self.content, self.store = Path(root), content, FakeStore()
        self.cfg = Config.load(REPO / "config.example.json")

    def course_dir(self, cid):
        p = self.root / str(cid)
        p.mkdir(parents=True, exist_ok=True)
        return p


class VisitBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-visit-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.canvas = FakeCanvas(self.tmp)
        self.canvas.add(301, "Cells lecture.pptx", make_deck)
        self.canvas.add(302, "Week 1 notes.docx", make_doc)
        self.app = FakeApp(self.tmp / "data", self.canvas)

    def prep(self):
        return core.prepare(self.app, ["101"], fix_pdfs=False)


class PrepAhead(VisitBase):
    def test_it_reads_everything_and_writes_nothing_to_canvas(self):
        out = self.prep()
        c = out["courses"][0]
        self.assertEqual(c["errors"], [], c)
        self.assertEqual([s["what"] for s in c["steps"]],
                         ["reading the pages", "PowerPoint files", "Word files", "PDFs",
                          "the syllabus statements"])
        self.assertEqual(self.canvas.writes, [], "prep wrote to Canvas")
        self.assertTrue(core.prep_status(self.app, ["101"])[0]["prepared_at"])

    def test_one_step_failing_does_not_stop_the_rest(self):
        with mock.patch.object(core.policies, "check_course", side_effect=RuntimeError("Canvas HTTP 500")):
            c = self.prep()["courses"][0]
        self.assertEqual(len(c["errors"]), 1)
        self.assertIn("Canvas HTTP 500", c["errors"][0])
        self.assertTrue(all(s["ok"] for s in c["steps"][:3]))

    def test_pages_already_read_are_left_alone(self):
        """A fresh fetch of the pages clears a restyle that is in progress."""
        self.prep()
        c = self.prep()["courses"][0]
        self.assertIn("left as it is", c["steps"][0]["note"])


class ReportCard(VisitBase):
    def test_before_prep_it_says_so(self):
        c = core.card(self.app, "101")
        self.assertTrue(c["needs_prep"])
        self.assertEqual(c["questions"]["open"], 0)

    def test_it_names_what_was_found_in_plain_words(self):
        self.prep()
        c = core.card(self.app, "101")
        self.assertFalse(c["needs_prep"])
        by = {s["id"]: s for s in c["sections"]}
        self.assertEqual(by["pptx"]["looked_at"], 1)
        texts = " | ".join(f["text"] for f in by["pptx"]["findings"])
        self.assertIn("1 picture with no description", texts)
        self.assertIn("1 slide with no title", texts)
        self.assertTrue(any("picture with no description" in f["text"] for f in c["first"]))
        self.assertTrue(c["policies"]["missing"], "the syllabus check was not kept")
        self.assertGreater(c["questions"]["open"], 0)


class QuestionsForTheInstructor(VisitBase):
    def setUp(self):
        super().setUp()
        self.prep()

    def _q(self, kind):
        return next(q for q in core.ask_items(self.app, "101") if q["type"] == kind)

    def test_the_queue_holds_pictures_titles_and_headings(self):
        kinds = sorted({q["type"] for q in core.ask_items(self.app, "101")})
        self.assertEqual(kinds, ["heading", "image", "title"])
        img = self._q("image")
        self.assertTrue(img["open"])
        self.assertIn("/picture?file=301", img["picture"])
        self.assertEqual(img["where"], "slide 1")

    def test_an_answer_lands_where_upload_looks(self):
        img = self._q("image")
        core.answer(self.app, "101", img["id"], text="  A plant cell with the nucleus labelled  ")
        it = next(iter(gateway.items(self.app, "101", gateway.KINDS["pptx"], ["301"])))
        key = img["id"].split(":", 3)[3]
        self.assertEqual(it.fixes["alts"][key], "A plant cell with the nucleus labelled")
        self.assertEqual(it.fixes["sources"][key], "human")
        self.assertTrue(it.has_changes())
        again = next(q for q in core.ask_items(self.app, "101") if q["id"] == img["id"])
        self.assertTrue(again["done"])
        self.assertFalse(again["open"])

    # ---- Claude's words are a draft until a person accepts them
    def _draft(self, words="A diagram of a plant cell"):
        from courseforge.docs import review
        img = self._q("image")
        key = img["id"].split(":", 3)[3]
        kind = gateway.KINDS["pptx"]
        it = next(iter(gateway.items(self.app, "101", kind, ["301"])))
        fixes, added = review.merge_drafts(it.fixes or {}, {key: words}, model="test")
        self.assertEqual(added, 1)
        gateway.write_json(it.fixes_path, fixes)
        return img["id"], key

    def _item(self):
        return next(iter(gateway.items(self.app, "101", gateway.KINDS["pptx"], ["301"])))

    def test_a_draft_from_claude_is_an_open_question_with_the_draft_to_correct(self):
        iid, key = self._draft()
        q = next(x for x in core.ask_items(self.app, "101") if x["id"] == iid)
        self.assertTrue(q["draft"])
        self.assertTrue(q["open"])
        self.assertFalse(q["done"])                                   # not an answer yet
        self.assertEqual(q["answer"], "A diagram of a plant cell")    # shown, to be checked
        c = core.card(self.app, "101")
        texts = [f["text"] for sec in c["sections"] for f in sec["findings"]]
        self.assertTrue(any("drafted by Claude, waiting for a person to check" in t for t in texts), texts)

    def test_saving_the_draft_unchanged_accepts_it(self):
        iid, key = self._draft()
        core.answer(self.app, "101", iid, text="A diagram of a plant cell")
        it = self._item()
        self.assertEqual(it.fixes["sources"][key], "accepted")
        q = next(x for x in core.ask_items(self.app, "101") if x["id"] == iid)
        self.assertTrue(q["done"])
        self.assertFalse(q["draft"])

    def test_correcting_the_draft_makes_the_words_the_persons(self):
        iid, key = self._draft()
        core.answer(self.app, "101", iid, text="A plant cell; the point is where the nucleus sits")
        it = self._item()
        self.assertEqual(it.fixes["alts"][key], "A plant cell; the point is where the nucleus sits")
        self.assertEqual(it.fixes["sources"][key], "human")

    def test_words_that_match_a_turned_down_draft_are_saved_as_the_persons(self):
        from courseforge.docs import review
        iid, key = self._draft()
        it = self._item()
        fixes = review.decide(review.decide(it.fixes, key, "reject"), key, "skip")
        gateway.write_json(it.fixes_path, fixes)
        core.answer(self.app, "101", iid, text="A diagram of a plant cell")     # was refused with an error
        it = self._item()
        self.assertEqual(it.fixes["alts"][key], "A diagram of a plant cell")
        self.assertEqual(it.fixes["sources"][key], "human")

    def test_a_draft_marked_decoration_is_decided(self):
        iid, key = self._draft()
        core.answer(self.app, "101", iid, decorative=True)
        q = next(x for x in core.ask_items(self.app, "101") if x["id"] == iid)
        self.assertTrue(q["done"] and q["decorative"])

    def test_decorative_title_and_heading_answers(self):
        img, title, head = self._q("image"), self._q("title"), self._q("heading")
        core.answer(self.app, "101", img["id"], decorative=True)
        core.answer(self.app, "101", title["id"], text="Mitosis in four steps")
        core.answer(self.app, "101", head["id"], heading=True)
        deck = next(iter(gateway.items(self.app, "101", gateway.KINDS["pptx"], ["301"])))
        self.assertEqual(deck.fixes["alts"][img["id"].split(":", 3)[3]], "")
        self.assertEqual(deck.fixes["titles"]["2"], "Mitosis in four steps")
        doc = next(iter(gateway.items(self.app, "101", gateway.KINDS["docx"], ["302"])))
        self.assertEqual(list(doc.fixes["headings"].values()), [3])
        self.assertEqual(core.ask_state(self.app, "101")["open"], 0)

    def test_no_to_a_heading_is_an_answer_too(self):
        head = self._q("heading")
        core.answer(self.app, "101", head["id"], heading=False)
        again = next(q for q in core.ask_items(self.app, "101") if q["id"] == head["id"])
        self.assertTrue(again["done"])
        self.assertEqual(again["answer"], "no")

    def test_skip_takes_it_off_the_open_list_without_answering(self):
        img = self._q("image")
        st = core.answer(self.app, "101", img["id"], skip=True)
        again = next(q for q in st["items"] if q["id"] == img["id"])
        self.assertTrue(again["skipped"])
        self.assertFalse(again["done"])

    def test_an_empty_answer_is_refused(self):
        with self.assertRaises(ValueError):
            core.answer(self.app, "101", self._q("image")["id"], text="   ")
        with self.assertRaises(ValueError):
            core.answer(self.app, "101", "pptx:301:img:nope", text="x")

    def test_polish_keeps_to_the_limit_and_sends_only_what_was_said(self):
        seen = {}

        class R:
            text = '"' + "A diagram of a plant cell showing the nucleus, the cell wall and " * 4 + '"'

        def fake(prompt, **kw):
            seen.update(prompt=prompt, **kw)
            return R()
        with mock.patch.object(core.llm, "run", fake):
            out = core.polish(self.app, "its a plant cell, the big thing is the nucleus",
                              context="Parts of a cell")
        self.assertLessEqual(len(out["text"]), core.MAX_ALT)
        self.assertFalse(out["text"].startswith('"'))
        self.assertIn("plant cell", seen["prompt"])
        self.assertFalse(seen["expect_json"])
        with self.assertRaises(ValueError):
            core.polish(self.app, " ")


class SummaryToHandOver(VisitBase):
    def test_it_covers_the_visit_and_says_what_is_left(self):
        self.prep()
        core.start_session(self.app, "101", instructor="  Sam   Rivers ")
        ledger.record(self.app.course_dir("101"), "docs",
                      "Uploaded 1 fixed PowerPoint file over the original", kind="pptx", count=1)
        s = core.summary(self.app, "101")
        self.assertEqual(s["covers"], "this visit")
        self.assertEqual(s["session"]["instructor"], "Sam Rivers")
        self.assertEqual([c["sentence"] for c in s["changes"]],
                         ["Uploaded 1 fixed PowerPoint file over the original"])
        self.assertTrue(any("question" in t for t in s["instructor_todo"]))
        self.assertTrue(any("syllabus" in t.lower() for t in s["instructor_todo"]))
        self.assertIn("Instructor: Sam Rivers", s["text"])
        self.assertIn("- Uploaded 1 fixed PowerPoint file", s["text"])
        self.assertIn("Still with you (the instructor):", s["text"])

    def test_changes_from_before_the_visit_are_left_out(self):
        ledger.record(self.app.course_dir("101"), "a11y", "An old change", kind="x")
        import time
        time.sleep(1.1)
        core.start_session(self.app, "101")
        s = core.summary(self.app, "101")
        self.assertEqual(s["changes"], [])
        self.assertIn("Nothing was changed in Canvas", s["text"])
        self.assertEqual(len(core.summary(self.app, "101", since="all")["changes"]), 1)

    def test_a_second_visit_keeps_the_first_on_file(self):
        core.start_session(self.app, "101", "A")
        core.end_session(self.app, "101")
        core.start_session(self.app, "101", "B")
        past = core._read(core.vdir(self.app, "101") / "sessions.json")
        self.assertEqual([p["instructor"] for p in past], ["A"])
        self.assertEqual(core.session(self.app, "101")["instructor"], "B")


class TheScreensAreWiredIn(unittest.TestCase):
    """Read off the source: there is no JavaScript runner here."""

    def setUp(self):
        web = REPO / "courseforge" / "web"
        self.html = (web / "index.html").read_text(encoding="utf-8")
        self.core = (web / "js" / "core.js").read_text(encoding="utf-8")
        self.visit = (web / "js" / "visit.js").read_text(encoding="utf-8")

    def test_the_page_loads_the_script_and_styles(self):
        self.assertIn('src="js/visit.js', self.html)
        self.assertIn('href="css/visit.css', self.html)

    def test_visit_is_the_first_tab_and_prep_has_a_route(self):
        tabs = self.core[self.core.index("const AREA_TABS"):]
        self.assertLess(tabs.index("'visit'"), tabs.index("'a11y'"))
        self.assertIn("parts[0] === 'prep'", self.core)
        self.assertIn("registerArea({ id: 'visit'", self.visit)

    def test_every_route_the_page_calls_exists(self):
        import re
        from courseforge import routing
        from courseforge.visit import routes  # noqa: F401  (registers them)
        have = {r.pattern for r in routing.ROUTER.routes}
        for tail in re.findall(r"base\(cid\) \+ '(/[a-z/]+)", self.visit):
            self.assertIn("/api/visit/{cid}" + tail, have, tail)
        for path in ("/api/visit/prep", "/api/visit/prep/status"):
            self.assertIn(path, have)

    def test_nothing_in_the_module_writes_to_canvas(self):
        src = (REPO / "courseforge" / "visit" / "core.py").read_text(encoding="utf-8")
        for call in ("upload_course_file", "write_content_body", "update_page", "_gate(",
                     "add_module_item", "set_file_hidden", "push("):
            self.assertNotIn(call, src, call)


if __name__ == "__main__":
    unittest.main(verbosity=2)
