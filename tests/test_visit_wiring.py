"""The visit's feature modules, wired together, and the bugs found while trying
them in the browser. Each test names what went wrong before it was fixed.

Run: python -m unittest tests.test_visit_wiring
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from courseforge import ledger
from courseforge.visit import core, routes, safety  # noqa: F401 -- routes wires the features in
from tests.test_visit_safety import SafetyBase

REPO = Path(__file__).resolve().parents[1]
WEB = REPO / "courseforge" / "web"


def src(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


class FeaturesAreWiredIn(unittest.TestCase):
    def test_every_feature_registers_and_in_the_order_the_card_shows(self):
        # Approval and overdue follow-ups come before the nice-to-knows: the
        # report card keeps only the first eight "start here" lines.
        def order(hooks):                       # each module once, in the order its first hook runs
            names = [f.__module__.rsplit(".", 1)[1] for f in hooks]
            return [n for i, n in enumerate(names) if n not in names[:i]]
        self.assertEqual(order(core.CARD_EXTRAS), ["safety", "board", "checks", "sections"])
        # Every hook of a module sits together, so the order above is the order on the card.
        names = [f.__module__.rsplit(".", 1)[1] for f in core.CARD_EXTRAS]
        self.assertEqual(names, sorted(names, key=order(core.CARD_EXTRAS).index))
        self.assertEqual([f.__module__.rsplit(".", 1)[1] for f in core.SUMMARY_EXTRAS],
                         ["safety", "board", "checks"])

    def test_a_missing_feature_is_an_error_not_a_silent_skip(self):
        text = src("courseforge/visit/routes.py")
        self.assertIn("from . import safety, board, checks, sections, estimate", text)
        self.assertNotIn("importlib", text)

    def test_the_page_loads_every_feature_script_and_sheet(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for name in ("visit_checks", "visit_safety", "visit_board", "visit_sections"):
            self.assertIn(f"js/{name}.js", html)
            self.assertIn(f"css/{name}.css", html)
            self.assertTrue((WEB / "js" / f"{name}.js").is_file())
        for rel in ("js/visit_estimate.js", "js/presenter.js", "css/presenter.css"):
            self.assertIn(rel, html)
            self.assertTrue((WEB / rel).is_file())
        # presenter.js adds to the header the other scripts build: it loads last.
        scripts = re.findall(r'<script src="js/([\w]+)\.js', html)
        self.assertLess(scripts.index("visit"), scripts.index("visit_checks"))


class RollBackARestyle(unittest.TestCase):
    """The Record page's Roll back for a page restyle sent {confirm} alone. The
    restore route answers with a preview unless the body says `apply`, and the
    page took that answer for success: "rolled back", nothing changed."""

    def test_a_restyle_records_an_undo_that_asks_to_apply(self):
        for rel in ("courseforge/a11y/routes.py", "courseforge/a11y/batch.py", "courseforge/a11y/cli.py"):
            text = src(rel)
            self.assertIn('html/restore" % cid, "body": {"apply": True}}', text, rel)
            self.assertNotIn('html/restore" % cid, "body": {}}', text, rel)

    def test_roll_back_sends_apply_for_entries_recorded_before_the_fix(self):
        js = src("courseforge/web/js/components.js")
        self.assertIn("{ apply: true, ...(undo.body || {}), confirm: token }", js)

    def test_the_restore_route_still_previews_without_it(self):
        text = src("courseforge/a11y/routes.py")
        self.assertIn('if not (req.body or {}).get("apply", False):', text)


class UndosAreNotCountedAsStuck(SafetyBase):
    """After "Undo everything", the page said "2 changes cannot be undone here":
    the two it meant were the undos it had just made."""

    def test_an_undo_is_listed_but_not_counted(self):
        core.start_session(self.app, "101", "Sam")
        ledger.record(self.cd, "docs", "Uploaded 1 fixed PowerPoint file",
                      undo={"route": "/a11y/101/pptx/restore", "body": {"file_ids": ["5"]}}, kind="pptx")
        ledger.record(self.cd, "docs", "Put 1 original PowerPoint file back over the fixed copy",
                      kind="pptx.restore")
        ledger.record(self.cd, "content", "Added a page", kind="page")
        st = safety.undo_list(self.app, "101")
        by = {r["sentence"]: r for r in st["rows"]}
        self.assertTrue(by["Put 1 original PowerPoint file back over the fixed copy"]["is_undo"])
        self.assertFalse(by["Added a page"]["is_undo"])
        self.assertEqual(st["counts"]["not_here"], 1)      # the page, not the undo
        self.assertEqual(st["counts"]["undoable"], 1)


class WhatTheBrowserShowed(unittest.TestCase):
    def test_a_slow_tab_cannot_paint_over_the_one_now_showing(self):
        # Going from the report card to another tab before the card had
        # answered let the card paint over that tab. Each opening now gets its
        # own box, and every tab checks the box is still on the page.
        js = src("courseforge/web/js/visit.js")
        # (The path bar goes in with it, in a box of its own that checks the same thing.)
        self.assertIn("$('#areaBody').replaceChildren(guide, body)", js)
        self.assertIn("if (seq !== guideSeq || S.visit.courseId !== String(cid) || !box.isConnected) return g;", js)
        self.assertNotIn("const body = $('#areaBody');", js)
        for name in ("visit_checks", "visit_safety", "visit_sections"):
            self.assertIn("isConnected", src(f"courseforge/web/js/{name}.js"), name)

    def test_no_browser_pop_ups_in_the_visit(self):
        for p in sorted((WEB / "js").glob("visit*.js")) + [WEB / "js" / "presenter.js"]:
            text = p.read_text(encoding="utf-8")
            for word in ("window.confirm(", "window.alert(", "window.prompt(", " alert(", " prompt("):
                self.assertNotIn(word, text, f"{p.name}: {word}")
        self.assertIn("Delete for good?", src("courseforge/web/js/visit_board.js"))

    def test_the_jump_chips_do_not_scroll_the_window_itself(self):
        # The page scrolls inside its own pane; scrollIntoView also moved the
        # window, which pushed the tab bar off the top with no way back.
        js = src("courseforge/web/js/visit_checks.js")
        at = js.index("scrollIntoView(")
        self.assertIn("window.scrollTo(0, 0)", js[at:at + 200])

    def test_the_link_totals_are_added_from_the_same_counts(self):
        # "6 outside links tried: 1 work, 5 do not, 1 could not be checked."
        js = src("courseforge/web/js/visit_checks.js")
        self.assertIn("(lc.works || 0) + (lc.broken || 0) + (lc.unchecked || 0)", js)
        self.assertNotIn("L.outside || 0", js)

    def test_two_sections_of_one_course_are_told_apart(self):
        from courseforge.visit import sections
        c = {"id": 103, "name": "202630 CPT 1113 02 Intro to Programming",
             "title": "Intro to Programming", "code": "CPT 1113"}
        self.assertEqual(sections._label(c), "202630 CPT 1113 02 Intro to Programming")
        self.assertIn("prepName(c)", src("courseforge/web/js/visit.js"))

    def test_files_that_could_not_be_compared_read_as_a_sentence(self):
        from courseforge.visit import sections
        out = sections._summarise_left([{"file": "", "what": "PowerPoint file",
                                         "why": sections.NOT_BOTH, "count": 1}])
        self.assertTrue(out[0]["text"].startswith("1 PowerPoint file: not downloaded in both"))
        out = sections._summarise_left([{"file": "", "what": "PDF", "why": sections.NOT_BOTH, "count": 2}])
        self.assertTrue(out[0]["text"].startswith("2 PDFs: "))

    def test_a_replaced_file_tells_the_page_its_new_id(self):
        # "Open in Canvas" on a replaced .ppt opened the hidden original.
        text = src("courseforge/docs/gateway.py")
        self.assertIn('"new_id": (self.push or {}).get("new_id") if (self.push or {}).get("replace") else None',
                      text)
        self.assertIn("it.new_id", src("courseforge/web/js/docs.js"))

    def test_the_pdf_viewer_keeps_close_on_screen_in_presenter_view(self):
        css = src("courseforge/web/css/presenter.css")
        self.assertIn("body.presenting .pdfViewHost { height: max(300px, calc(94vh / 1.2 - 175px)) }", css)

    def test_the_time_hint_follows_the_pdf_tick(self):
        self.assertIn("$('#prepPdfs').onchange = paintGo;", src("courseforge/web/js/visit.js"))


class GettingCoursesReady(unittest.TestCase):
    """The designer is not the one who teaches. The list used to be the
    designer's own courses, which are almost never the ones to get ready."""

    def setUp(self):
        js = src("courseforge/web/js/visit.js")
        self.prep = js[js.index("async function openPrep()"):js.index("registerArea({ id: 'visit'")]

    def test_it_starts_with_a_search_for_the_instructors_courses(self):
        self.assertIn('id="prepSearchForm" role="search"', self.prep)
        self.assertIn("Find the instructor\'s courses", self.prep.replace('"', "'").replace("instructor's", "instructor\'s"))
        self.assertIn("api('/course-search?q=' + encodeURIComponent(q))", self.prep)
        self.assertIn("paste the course's Canvas link", self.prep)

    def test_a_found_course_goes_on_the_list_ticked_and_stays_there(self):
        self.assertIn("api('/course-search/open', { body: row })", self.prep)       # kept for next time
        self.assertIn("picked.add(String(row.id));", self.prep)
        self.assertIn("all.filter(c => c.found || order.includes(String(c.id)))", self.prep)
        self.assertIn("result.direct && (result.courses || []).length === 1", self.prep)   # a pasted link

    def test_the_designers_own_courses_are_folded_away_not_the_list(self):
        self.assertIn('<details class="vsPrepMine"', self.prep)
        self.assertIn("Your own courses in", self.prep)
        self.assertIn("The list is empty", self.prep)
        self.assertNotIn("No courses in this term.", self.prep)


if __name__ == "__main__":
    unittest.main()
