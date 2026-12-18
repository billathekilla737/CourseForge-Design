"""Other sections: find them, compare files byte for byte, carry the answers.

Several courses in the fake store: two sections of CPT 1113 this term written
three different ways, the same course next term, and another course. The
carrying tests use real decks and documents, prepared through the visit's own
prep, against a Canvas that fails on any call that could write.
"""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from courseforge.config import Config
from courseforge.docs import gateway
from courseforge.pdf import course_pdfs
from courseforge.visit import core, sections
from tests.test_visit import REPO, make_deck, make_doc

WRITE_WORDS = ("update", "create", "delete", "upload", "write", "add_", "set_", "put",
               "post", "publish", "hide", "move", "replace", "import", "copy")


class NoWritesCanvas:
    """Per-course files; any call whose name sounds like a write fails."""

    def __init__(self, root: Path):
        self.root = root
        self.by_course: dict[str, dict] = {}
        self.paths: dict[str, Path] = {}
        self.calls = []

    def add(self, cid, fid, name, path: Path):
        self.paths[str(fid)] = path
        self.by_course.setdefault(str(cid), {})[str(fid)] = {
            "id": int(fid), "display_name": name, "folder_id": 7, "size": path.stat().st_size,
            "url": f"https://files.test/{fid}", "content-type": "x"}

    def course_files(self, cid):
        return list(self.by_course.get(str(cid), {}).values())

    def course_folders(self, cid):
        return [{"id": 7, "full_name": "course files"}]

    def download_file(self, url, dest, expect_size=None):
        shutil.copyfile(self.paths[url.rsplit("/", 1)[1]], dest)

    def iter_content_bodies(self, cid):
        yield {"kind": "page", "id": "start", "key": "page_start", "title": "Start Here",
               "body": "<p>Welcome.</p>", "url": None, "published": True}

    def course_detail(self, cid, include=None):
        return {"id": cid, "name": "CPT 1113", "syllabus_body": "<p>Hello.</p>"}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if any(w in name.lower() for w in WRITE_WORDS):
            def refuse(*a, **k):
                raise AssertionError(f"wrote to Canvas: {name}")
            return refuse
        self.calls.append(name)
        return lambda *a, **k: []


COURSES = [
    {"id": "101", "name": "CPT 1113 Intro to Programming", "code": "CPT-1113-01",
     "term_label": "Fall 2026", "term_code": "2026FA", "teachers": ["Sam Rivers"]},
    {"id": "102", "name": "Intro to Programming", "code": "CPT1113 02",
     "term_label": "Fall 2026", "term_code": "2026FA", "teachers": ["Sam Rivers"]},
    {"id": "103", "name": "Intro to Programming (cpt 1113) online", "code": "",
     "term_label": "Fall 2026", "term_code": "2026FA", "teachers": []},
    {"id": "104", "name": "CPT 1113 Intro to Programming", "code": "CPT-1113-01",
     "term_label": "Spring 2027", "term_code": "2027SP", "teachers": ["Sam Rivers"]},
    {"id": "105", "name": "CPT 1214 Data Structures", "code": "CPT-1214-01",
     "term_label": "Fall 2026", "term_code": "2026FA", "teachers": []},
    {"id": "106", "name": "CPT 1113 Intro (sandbox)", "code": "CPT 1113",
     "term_label": "Fall 2026", "term_code": "2026FA", "teachers": [], "excluded": True},
]


class Store:
    def __init__(self, courses):
        self._courses = courses

    def courses(self):
        return [dict(c) for c in self._courses]


class App:
    def __init__(self, root, content, courses=COURSES):
        self.root, self.content, self.store = Path(root), content, Store(courses)
        self.cfg = Config.load(REPO / "config.example.json")

    def course_dir(self, cid):
        p = self.root / str(cid)
        p.mkdir(parents=True, exist_ok=True)
        return p

    def courses(self, refresh=False):
        raise AssertionError("app.courses() may call Canvas; the saved list is enough")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-sections-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.canvas = NoWritesCanvas(self.tmp)
        self.app = App(self.tmp / "data", self.canvas)

    # A listed file on this computer, written by hand: enough to compare.
    def put(self, cid, kind_id, fid, name, data: bytes | None, size=None):
        if kind_id == "pdf":
            base = Path(self.app.course_dir(cid)) / course_pdfs.AREA
            orig = base / str(fid) / "original.pdf"
            ext = ".pdf"
        else:
            base = Path(self.app.course_dir(cid)) / gateway.AREA / kind_id
            ext = "." + kind_id
            orig = base / str(fid) / f"original{ext}"
        listed = core._read(base / "files.json") or {"at": "2026-12-01T00:00:00+00:00", "files": [],
                                                      "folders": {}}
        listed["files"].append({"id": int(fid), "display_name": name, "folder_id": 7, "ext": ext,
                                "size": size if size is not None else len(data or b""),
                                "url": f"https://files.test/{fid}"})
        core._write(base / "files.json", listed)
        if data is not None:
            orig.parent.mkdir(parents=True, exist_ok=True)
            orig.write_bytes(data)
        return orig


class FindingTheOtherSections(Base):
    def test_same_code_and_term_however_it_is_written(self):
        got = sorted(c["id"] for c in sections.siblings(self.app, "101"))
        self.assertEqual(got, ["102", "103"])

    def test_never_across_terms_and_never_another_course(self):
        got = {c["id"] for c in sections.siblings(self.app, "101")}
        self.assertNotIn("104", got, "a section from another term")
        self.assertNotIn("105", got, "another course")
        self.assertNotIn("106", got, "a course hidden from the list")
        self.assertEqual(sections.siblings(self.app, "104"), [])

    def test_a_course_with_no_term_is_matched_to_nothing(self):
        courses = [dict(c, term_label="", term_code="", term="") if c["id"] == "101" else c
                   for c in COURSES]
        app = App(self.tmp / "d2", self.canvas, courses)
        self.assertEqual(sections.siblings(app, "101"), [])

    def test_codes_are_read_loosely(self):
        for text in ("CPT 1113", "CPT-1113-01", "cpt1113", "2026FA CPT 1113 01 Online"):
            self.assertEqual(sections.code_key(text), "CPT 1113", text)
        self.assertEqual(sections.code_key("Intro to Programming"), "")

    def test_the_report_card_says_so_and_links_to_the_tab(self):
        extra = sections.card_extra(self.app, "101")
        self.assertEqual(extra["sections"]["count"], 2)
        first = extra["first"][0]
        self.assertIn("2 other sections", first["text"])
        self.assertEqual(first["href"], "#/c/101/visit/sections")
        self.assertEqual(sections.card_extra(self.app, "105"), {})
        card = core.card(self.app, "101")
        self.assertTrue(any("other sections" in f["text"] for f in card["first"]))


class SameFiles(Base):
    def test_identical_bytes_match_and_same_name_different_content_does_not(self):
        deck = b"deck bytes " * 50
        self.put("101", "pptx", 1, "Cells.pptx", deck)
        self.put("102", "pptx", 2, "Cells.pptx", deck)
        self.put("101", "docx", 3, "Syllabus.docx", b"A" * 100)
        self.put("102", "docx", 4, "Syllabus.docx", b"B" * 100)        # same name and size
        st = sections.state(self.app, "101")
        row = next(s for s in st["siblings"] if s["course_id"] == "102")
        self.assertEqual(row["files"]["pptx"]["same"], 1)
        self.assertEqual(row["files"]["docx"]["same"], 0)
        self.assertEqual(row["files"]["docx"]["probably"], 0)
        self.assertEqual(row["same"], 1)

    def test_not_downloaded_there_is_only_probably_the_same(self):
        self.put("101", "pdf", 1, "Lab 1.pdf", b"%PDF lab one")
        self.put("102", "pdf", 2, "Lab 1.pdf", None, size=len(b"%PDF lab one"))
        m = sections.match_files(self.app, "101", "102", "pdf")
        self.assertEqual(m["same"], [])
        self.assertEqual(len(m["probably"]), 1)
        row = next(s for s in sections.state(self.app, "101")["siblings"] if s["course_id"] == "102")
        self.assertIn("probably the same", row["note"])
        self.assertEqual(row["files"]["pdf"]["downloaded"], 0)

    def test_the_hash_is_kept_beside_the_file_and_read_once(self):
        orig = self.put("101", "pptx", 1, "Cells.pptx", b"x" * 10)
        h = sections.file_hash(orig)
        cache = orig.with_name(orig.name + sections.HASH_SUFFIX)
        self.assertTrue(cache.is_file())
        self.assertEqual(json.loads(cache.read_text(encoding="utf-8"))["sha256"], h)
        from unittest import mock
        with mock.patch.object(sections.hashlib, "sha256", side_effect=AssertionError("hashed again")):
            self.assertEqual(sections.file_hash(orig), h)

    def test_no_siblings_no_rows(self):
        self.assertEqual(sections.state(self.app, "105")["siblings"], [])

    def test_the_list_makes_no_canvas_calls(self):
        self.put("101", "pptx", 1, "Cells.pptx", b"x")
        sections.state(self.app, "101")
        self.assertEqual(self.canvas.calls, [])


class CarryingOfficeAnswers(Base):
    """Real decks and documents, prepared through the visit's own prep."""

    def setUp(self):
        super().setUp()
        src = self.tmp / "src"
        src.mkdir()
        make_deck(src / "deck.pptx")
        make_doc(src / "notes.docx")
        # 101 and 102 hold the very same files; 103 holds a different deck of the same name.
        self.canvas.add("101", 301, "Cells lecture.pptx", src / "deck.pptx")
        self.canvas.add("101", 302, "Week 1 notes.docx", src / "notes.docx")
        self.canvas.add("102", 401, "Cells lecture.pptx", src / "deck.pptx")
        self.canvas.add("102", 402, "Week 1 notes.docx", src / "notes.docx")
        other = src / "other.pptx"
        make_deck(other)
        from pptx import Presentation
        prs = Presentation(str(other))
        prs.slides.add_slide(prs.slide_layouts[6])
        prs.save(str(other))
        self.canvas.add("103", 501, "Cells lecture.pptx", other)
        core.prepare(self.app, ["101", "102", "103"], fix_pdfs=False)

    def q(self, cid, kind):
        return [x for x in core.ask_items(self.app, cid) if x["type"] == kind]

    def deck(self, cid, fid):
        return next(iter(gateway.items(self.app, cid, gateway.KINDS["pptx"], [str(fid)])))

    def test_the_same_files_are_found(self):
        row = next(s for s in sections.state(self.app, "101")["siblings"] if s["course_id"] == "102")
        self.assertEqual(row["files"]["pptx"]["same"], 1)
        self.assertEqual(row["files"]["docx"]["same"], 1)
        self.assertTrue(row["looked_at"])
        other = next(s for s in sections.state(self.app, "101")["siblings"] if s["course_id"] == "103")
        self.assertEqual(other["files"]["pptx"]["same"], 0)

    def test_answers_carry_as_a_persons_and_the_questions_close(self):
        img, title, head = self.q("101", "image")[0], self.q("101", "title")[0], self.q("101", "heading")[0]
        core.answer(self.app, "101", img["id"], text="A plant cell with the nucleus labelled")
        core.answer(self.app, "101", title["id"], text="Mitosis in four steps")
        core.answer(self.app, "101", head["id"], heading=True)
        self.assertGreater(core.ask_state(self.app, "102")["open"], 0)

        out = sections.carry(self.app, "101", ["102", "103"])
        by = {c["course_id"]: c for c in out["courses"]}
        self.assertEqual(by["102"]["carried"], {"picture description": 1, "slide title": 1, "heading": 1})
        self.assertEqual(by["103"]["carried_total"], 0, "a different file took answers")
        self.assertFalse(out["uploaded"])
        self.assertIn("nothing has been uploaded", out["sentence"].lower())

        there = self.deck("102", 401)
        key = img["id"].split(":", 3)[3]
        self.assertEqual(there.fixes["alts"][key], "A plant cell with the nucleus labelled")
        self.assertEqual(there.fixes["sources"][key], "human")
        self.assertEqual(there.fixes["titles"]["2"], "Mitosis in four steps")
        self.assertEqual(core.ask_state(self.app, "102")["open"], 0)

    def test_a_no_to_a_heading_carries_too(self):
        head = self.q("101", "heading")[0]
        core.answer(self.app, "101", head["id"], heading=False)
        sections.carry(self.app, "101", ["102"])
        there = self.q("102", "heading")[0]
        self.assertTrue(there["done"])
        self.assertEqual(there["answer"], "no")

    def test_a_persons_answer_there_is_never_overwritten(self):
        img = self.q("101", "image")[0]
        core.answer(self.app, "101", img["id"], text="Ours, from this section")
        theirs = self.q("102", "image")[0]
        core.answer(self.app, "102", theirs["id"], text="Theirs, typed in that section")
        out = sections.carry(self.app, "101", ["102"])
        c = out["courses"][0]
        self.assertNotIn("picture description", c["carried"])
        self.assertTrue(any("a person already answered it there" in l["text"] for l in c["left"]), c["left"])
        key = theirs["id"].split(":", 3)[3]
        self.assertEqual(self.deck("102", 401).fixes["alts"][key], "Theirs, typed in that section")

    def test_claudes_answer_there_gives_way_to_a_persons_and_claudes_stays_claudes(self):
        key = self.q("101", "image")[0]["id"].split(":", 3)[3]
        # Claude described it in 102; a person answered it in 101.
        p102 = sections._office_fixes_path(self.app, "102", "pptx", "401")
        gateway.write_json(p102, {"alts": {key: "Claude's guess"}, "sources": {key: "model"},
                                  "table_headers": True})
        core.answer(self.app, "101", self.q("101", "image")[0]["id"], text="The person's words")
        sections.carry(self.app, "101", ["102"])
        fx = self.deck("102", 401).fixes
        self.assertEqual((fx["alts"][key], fx["sources"][key]), ("The person's words", "human"))

        # The other way round: Claude's answer here does not replace Claude's there,
        # and fills an empty one there marked as Claude's.
        p101 = sections._office_fixes_path(self.app, "101", "pptx", "301")
        gateway.write_json(p101, {"alts": {key: "Claude here"}, "sources": {key: "model"}})
        gateway.write_json(p102, {"alts": {}, "sources": {}})
        sections.carry(self.app, "101", ["102"])
        fx = self.deck("102", 401).fixes
        self.assertEqual((fx["alts"][key], fx["sources"][key]), ("Claude here", "model"))

    def test_nothing_is_written_to_canvas(self):
        core.answer(self.app, "101", self.q("101", "image")[0]["id"], text="A cell")

        class NoCanvasAtAll:
            def __getattr__(self, name):
                raise AssertionError(f"carrying called Canvas: {name}")
        self.app.content = NoCanvasAtAll()
        out = sections.carry(self.app, "101", ["102", "103"])
        self.assertEqual(out["carried"], 1)
        self.assertFalse(out["uploaded"])
        src =(REPO / "courseforge" / "visit" / "sections.py").read_text(encoding="utf-8")
        for call in ("upload_course_file", "write_content_body", "_gate(", "app.content"):
            self.assertNotIn(call, src, call)

    def test_only_other_sections_are_accepted(self):
        out = sections.carry(self.app, "101", ["104", "105"])
        self.assertEqual(out["courses"], [])


class CarryingPdfDescriptions(Base):
    def setUp(self):
        super().setUp()
        self.put("101", "pdf", 11, "Lab 1.pdf", b"%PDF same lab")
        self.put("102", "pdf", 21, "Lab 1.pdf", b"%PDF same lab")
        self.put("102", "pdf", 22, "Lab 2.pdf", b"%PDF something else")
        here = course_pdfs.workdir(self.app, "101")
        there = course_pdfs.workdir(self.app, "102")
        course_pdfs.merge_alt(here, {"aaa": "A bar chart of lab results", "ccc": "Photo of the lab"},
                              source="human")
        course_pdfs.merge_alt(here, {"bbb": "Claude's description"}, source="claude")
        course_pdfs.merge_alt(here, {"ddd": "Only in the other file"}, source="human")
        course_pdfs.merge_alt(there, {"ccc": "Their own words"}, source="human")
        course_pdfs.write_json(there / "alt-todo.json", {
            "aaa": {"used_by": [{"dir": str(there / "21"), "file": "Lab 1.pdf", "page": 0}]},
            "bbb": {"used_by": [{"dir": str(there / "21"), "file": "Lab 1.pdf", "page": 1}]},
            "ccc": {"used_by": [{"dir": str(there / "21"), "file": "Lab 1.pdf", "page": 2}]},
            "ddd": {"used_by": [{"dir": str(there / "22"), "file": "Lab 2.pdf", "page": 0}]},
        })

    def test_descriptions_carry_with_who_wrote_them_and_the_write_in_step_is_offered(self):
        out = sections.carry(self.app, "101", ["102"])
        c = out["courses"][0]
        self.assertEqual(c["carried"].get("PDF picture description"), 1)
        there = course_pdfs.workdir(self.app, "102")
        alt, src = course_pdfs.load_alt(there), course_pdfs.load_alt_sources(there)
        self.assertEqual((alt["aaa"], src["aaa"]), ("A bar chart of lab results", "human"))
        # Claude's draft nobody here accepted is not carried: drafts are
        # reviewed where they are used (docs/review.py).
        self.assertNotIn("bbb", alt)
        self.assertEqual(alt["ccc"], "Their own words", "a person's answer was overwritten")
        self.assertNotIn("ddd", alt, "carried to a file that is not the same")
        self.assertTrue(any("a person already answered" in l["text"] for l in c["left"]))
        self.assertTrue(c["pdf_pending"])
        self.assertTrue(core.ask_state(self.app, "102")["pdf_pending"])

    def test_a_section_whose_pdfs_are_not_repaired_says_so(self):
        (course_pdfs.workdir(self.app, "102") / "alt-todo.json").unlink()
        c = sections.carry(self.app, "101", ["102"])["courses"][0]
        self.assertEqual(c["carried_total"], 0)
        self.assertTrue(any("not been repaired" in l["text"] for l in c["left"]))
        self.assertFalse(core.ask_state(self.app, "102")["pdf_pending"])


class TheTabIsWiredIn(unittest.TestCase):
    def setUp(self):
        web = REPO / "courseforge" / "web"
        self.js = (web / "js" / "visit_sections.js").read_text(encoding="utf-8")
        self.html = (web / "index.html").read_text(encoding="utf-8")

    def test_routes_exist(self):
        from courseforge import routing
        from courseforge.visit import routes  # noqa: F401
        pats = {r.pattern for r in routing.ROUTER.routes}
        self.assertIn("/api/visit/{cid}/sections", pats)
        self.assertIn("/api/visit/{cid}/sections/carry", pats)

    def test_the_tab_and_its_buttons(self):
        self.assertIn("id: 'sections', label: 'Other sections'", self.js)
        self.assertIn("Get the other", self.js)
        self.assertIn("Carry this course's answers to the ticked sections", self.js)
        self.assertIn("api('/visit/prep'", self.js)
        self.assertIn('href="#/files">ADA file compliance', self.js)
        self.assertIn('href="#/batch">Batch Course Restyle', self.js)
        self.assertIn("Nothing has been uploaded to Canvas yet", self.js)
        self.assertNotIn("runJobConfirmed", self.js, "carrying writes nothing to Canvas")
        self.assertIn('src="js/visit_sections.js', self.html)
        self.assertIn('href="css/visit_sections.css', self.html)

    def test_no_new_colours(self):
        import re
        css = (REPO / "courseforge" / "web" / "css" / "visit_sections.css").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b", css))


if __name__ == "__main__":
    unittest.main(verbosity=2)
