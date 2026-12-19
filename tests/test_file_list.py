"""Opening a course reads the names of its files, once, in the background.

Word, PowerPoint, PDFs and the find-and-replace tabs each kept a list of
their own, and each had to be told to read it: a designer opened a course
and every tab said nothing was listed. One read of the course's Files now
fills every list (hub/filelist.py).
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from courseforge.config import Config  # noqa: E402
from courseforge.docs import gateway  # noqa: E402
from courseforge.hub import filelist  # noqa: E402
from courseforge.pdf import course_pdfs  # noqa: E402


class Canvas:
    """A course's Files area. Counts how often it is read; never written to."""

    def __init__(self):
        self.reads = 0
        self.fail = None
        self.hold = None                     # an Event: the read waits on it
        self.files = [
            {"id": 1, "display_name": "Week 1.pptx", "folder_id": 7, "size": 10, "url": "https://x/1"},
            {"id": 2, "display_name": "Old deck.ppt", "folder_id": 7, "size": 10, "url": "https://x/2"},
            {"id": 3, "display_name": "Syllabus.docx", "folder_id": 7, "size": 10, "url": "https://x/3"},
            {"id": 4, "display_name": "Agenda.pdf", "folder_id": 8, "size": 10, "url": "https://x/4"},
            {"id": 5, "display_name": "Reading.PDF", "folder_id": 8, "size": 10, "url": "https://x/5"},
            {"id": 6, "display_name": "photo.png", "folder_id": 7, "size": 10, "url": "https://x/6"},
        ]

    def course_files(self, cid):
        self.reads += 1
        if self.hold is not None:
            self.hold.wait(10)
        if self.fail is not None:
            raise self.fail
        return [dict(f) for f in self.files]

    def course_folders(self, cid):
        return [{"id": 7, "full_name": "course files"}, {"id": 8, "full_name": "course files/handouts"}]

    def __getattr__(self, name):             # anything that would write is a test failure
        raise AssertionError("the file list touched Canvas with %s" % name)


class Jobs:
    def __init__(self):
        self.running = 0

    def count_running(self):
        return self.running


class App:
    def __init__(self, root):
        self.root = Path(root)
        self.content = self.client = Canvas()
        self.cfg = Config.load(REPO / "config.example.json")
        self.jobs = Jobs()

    def course_dir(self, cid):
        p = self.root / str(cid)
        p.mkdir(parents=True, exist_ok=True)
        return p


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-filelist-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = App(self.tmp)
        filelist._RUNS.clear()

    def go(self, **kw):
        out = filelist.start(self.app, "101", **kw)
        filelist.wait(self.app, "101")
        return out

    def names(self, kind_id):
        return sorted(f["display_name"] for f in
                      gateway.listed_files(self.app, "101", gateway.KINDS[kind_id])["files"])


class OpeningACourse(Base):
    def test_one_read_fills_every_list(self):
        out = self.go()
        self.assertTrue(out["started"] and out["running"])
        self.assertEqual(self.app.content.reads, 1, "the course's Files were read once, not once per tab")
        self.assertEqual(self.names("pptx"), ["Old deck.ppt", "Week 1.pptx"])
        self.assertEqual(self.names("docx"), ["Syllabus.docx"])
        self.assertEqual(self.names("pdf-text"), ["Agenda.pdf", "Reading.PDF"])
        pdfs = course_pdfs.listed(self.app, "101")
        self.assertEqual(sorted(f["display_name"] for f in pdfs["files"]), ["Agenda.pdf", "Reading.PDF"])
        self.assertEqual(pdfs["files"][0]["folder"], "course files/handouts")
        st = filelist.status(self.app, "101")
        self.assertEqual((st["running"], st["error"], st["fresh"]), (False, "", True))
        self.assertEqual(st["result"]["total"], 6)
        self.assertEqual(st["result"]["kinds"]["pdf"], 2)

    def test_the_tabs_show_the_names_without_anything_being_downloaded(self):
        self.go()
        rows = gateway.state(self.app, "101", gateway.KINDS["pptx"])["items"]
        self.assertEqual(sorted((r["name"], r["state"]) for r in rows),
                         [("Old deck.ppt", "not fetched"), ("Week 1.pptx", "not fetched")])
        st = course_pdfs.state(self.app, "101")
        self.assertEqual(sorted((r["name"], r["state"]) for r in st["files"]),
                         [("Agenda.pdf", "not fetched"), ("Reading.PDF", "not fetched")])

    def test_fresh_lists_are_not_read_again_until_asked_or_old(self):
        self.go()
        again = self.go()
        self.assertEqual((again["started"], again["fresh"]), (False, True))
        self.assertEqual(self.app.content.reads, 1)
        forced = self.go(force=True)
        self.assertTrue(forced["started"])
        self.assertEqual(self.app.content.reads, 2)
        with mock.patch.object(filelist, "FRESH_S", 0):                 # as if a quarter of an hour had gone
            self.assertTrue(self.go()["started"])
        self.assertEqual(self.app.content.reads, 3)

    def test_a_file_added_in_canvas_appears_on_the_next_read(self):
        self.go()
        self.app.content.files.append({"id": 9, "display_name": "Week 2.pptx", "folder_id": 7,
                                       "size": 10, "url": "https://x/9"})
        self.go(force=True)
        self.assertIn("Week 2.pptx", self.names("pptx"))


class ItNeverGetsInTheWay(Base):
    def test_it_does_not_start_twice_at_once(self):
        self.app.content.hold = threading.Event()
        first = filelist.start(self.app, "101")
        second = filelist.start(self.app, "101")
        self.assertEqual((first["started"], second["started"], second["running"]), (True, False, True))
        self.app.content.hold.set()
        filelist.wait(self.app, "101")
        self.assertEqual(self.app.content.reads, 1)

    def test_it_waits_while_a_job_is_running(self):
        self.app.jobs.running = 1
        out = self.go()
        self.assertEqual((out["started"], out.get("busy")), (False, True))
        self.assertEqual(self.app.content.reads, 0)
        self.app.jobs.running = 0
        self.assertTrue(self.go()["started"])

    def test_the_pdf_list_is_left_alone_while_a_pdf_job_holds_it(self):
        from courseforge.pdf import routes as pdf_routes
        with mock.patch.object(pdf_routes, "_busy", lambda cid: True):
            self.go()
        self.assertEqual(self.names("pptx"), ["Old deck.ppt", "Week 1.pptx"])
        self.assertFalse((course_pdfs.listed(self.app, "101") or {}).get("files"))
        self.assertNotIn("pdf", filelist.status(self.app, "101")["result"]["kinds"])

    def test_a_canvas_that_cannot_be_read_says_so_quietly_and_is_not_asked_again_at_once(self):
        self.app.content.fail = TimeoutError("timed out")
        self.go()
        st = filelist.status(self.app, "101")
        self.assertIn("could not reach Canvas", st["error"])
        self.assertFalse(st["fresh"])
        # No note is left on the tabs: their own Refresh file list says why when pressed.
        self.assertIsNone(gateway.last_fetch(self.app, "101", gateway.KINDS["pptx"]))
        self.assertIsNone(course_pdfs.last_fetch(self.app, "101"))
        self.assertFalse(self.go()["started"], "not again within the minute")
        self.assertEqual(self.app.content.reads, 1)
        self.app.content.fail = None
        self.assertTrue(self.go(force=True)["started"])
        self.assertEqual(filelist.status(self.app, "101")["error"], "")

    def test_reading_a_list_by_hand_still_works_the_same(self):
        out = gateway.list_files(self.app, "101", gateway.KINDS["docx"])
        self.assertEqual((out["listed"], out["total"]), (1, 6))
        out = course_pdfs.list_files(self.app, "101")
        self.assertEqual((out["listed"], out["total"]), (2, 6))


class Progress(Base):
    """A big course takes several seconds to list. The page shows how far the
    read has got, in the status line, with nothing to click."""

    def test_the_count_climbs_while_the_read_runs_and_ends_on_the_total(self):
        seen = []

        class Counting(Canvas):
            def course_files(inner, cid, on_progress=None):         # noqa: N805 -- the real client's shape
                files = Canvas.course_files(inner, cid)
                for n in (2, 4, len(files)):
                    on_progress(n)
                    seen.append(dict(filelist._RUNS[filelist._key(self.app, "101")]["progress"]))
                return files
        self.app.content = self.app.client = Counting()
        self.go()
        self.assertEqual([p["seen"] for p in seen], [2, 4, 6])
        self.assertTrue(all(p["stage"] == "files" for p in seen))
        st = filelist.status(self.app, "101")
        self.assertEqual((st["running"], st["progress"]["seen"], st["progress"]["stage"]), (False, 6, "saving"))

    def test_a_client_that_cannot_count_is_still_read(self):
        self.go()                                                    # Canvas above takes no on_progress
        self.assertEqual(filelist.status(self.app, "101")["progress"]["seen"], 6)

    def test_the_real_client_reports_a_page_at_a_time(self):
        from courseforge.canvas_files import FilesOps

        class Files(FilesOps):
            def paged(self, path, **params):
                return iter([{"id": n} for n in range(120)])
        said = []
        out = Files().course_files(7, on_progress=said.append)
        self.assertEqual(len(out), 120)
        self.assertEqual(said, [50, 100, 120])
        self.assertEqual(len(Files().course_files(7)), 120)          # and with nobody listening

    def test_the_page_shows_it_in_the_status_line_and_the_empty_tabs_with_nothing_to_click(self):
        web = REPO / "courseforge" / "web" / "js"
        hub = (web / "hub.js").read_text(encoding="utf-8")
        at = hub.index("function listProgress")
        block = hub[at:hub.index("async function listCourseFiles")]
        self.assertIn("$('#status')", block)                         # the line already in the header
        self.assertIn('class="spin" aria-hidden="true"', block)
        self.assertIn('class="flCount" aria-hidden="true"', block)   # the count is not read out page by page
        self.assertIn("left alone", block)                           # never over another action's message
        self.assertNotIn("<button", block)
        self.assertNotIn("modal", block.lower())
        comp = (web / "components.js").read_text(encoding="utf-8")
        pdf = (web / "pdf.js").read_text(encoding="utf-8")
        for js in (comp, pdf):
            self.assertIn("there is nothing to press", js)
            self.assertIn("S.fileListing", js)
        self.assertIn("in this course.`", comp)                      # a list that was read and is empty says so
        css = (REPO / "courseforge" / "web" / "style.css").read_text(encoding="utf-8")
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn(".spin,", css[css.index("prefers-reduced-motion"):][:300])   # the spinner stops for them


class OnThePage(unittest.TestCase):
    WEB = REPO / "courseforge" / "web" / "js"

    def test_opening_a_course_asks_and_the_course_page_repaints(self):
        js = (self.WEB / "hub.js").read_text(encoding="utf-8")
        self.assertIn("/files/list`, { body: {} }", js)
        self.assertIn("listCourseFiles(String(r.courseId))", js)
        self.assertIn("listed from Canvas", js)
        at = js.index("async function listCourseFiles")
        self.assertIn("adopt(cid, hub); paint(cid, hub);", js[at:at + 2200])

    def test_the_routes_exist(self):
        from courseforge import routing
        import courseforge.hub.routes  # noqa: F401
        have = {(r.method, r.pattern) for r in routing.ROUTES} if hasattr(routing, "ROUTES") else None
        src = (REPO / "courseforge" / "hub" / "routes.py").read_text(encoding="utf-8")
        self.assertIn('@route("POST", "/api/courses/{cid}/files/list", area="hub")', src)
        self.assertIn('@route("GET", "/api/courses/{cid}/files/list", area="hub")', src)
        del have

    def test_word_and_powerpoint_offer_refresh_file_list_on_the_list_and_the_scan_step(self):
        comp = (self.WEB / "components.js").read_text(encoding="utf-8")
        docs = (self.WEB / "docs.js").read_text(encoding="utf-8")
        self.assertIn("listLabel: 'Refresh file list'", docs)
        self.assertEqual(comp.count("btn(spec.listLabel || 'Refresh list', '', 'list'"), 2)
        step2 = comp[comp.index("} else if (gw.step === 2) {"):comp.index("} else if (gw.step === 3) {")]
        self.assertIn("'list'", step2)
        self.assertIn("after(gw.step === 2 ? 2 : 1)", comp)                # and it stays on the step it was pressed on


if __name__ == "__main__":
    unittest.main()
