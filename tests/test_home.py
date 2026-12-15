"""The home page and course search (hub/routes.py).

The list is read from this computer; the search reads Canvas through the
content-scoped client. Scratch folders and a fake client only.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from courseforge import ledger
from courseforge.hub import routes as hub
from courseforge.routing import HTTPError
from courseforge.store import Store


class FakeClient:
    """Answers the three reads the search makes and records each call."""

    def __init__(self, admin=True):
        self.admin = admin
        self.calls = []

    def course(self, cid):
        self.calls.append(("course", cid))
        if str(cid) == "555":
            return {"id": 555, "name": "202630-ENG-1113-01 Composition I",
                    "course_code": "ENG 1113", "term": {"name": "Fall 2026"}}
        raise RuntimeError("404")

    def admin_accounts(self):
        self.calls.append(("accounts",))
        return [{"id": 1, "name": "Gulf Coast"}] if self.admin else []

    def account_courses(self, account_id, search, by="course", limit=25):
        self.calls.append(("account_courses", account_id, search, by))
        if by == "teacher" and search.lower() == "garcia":
            return [{"id": 777, "name": "BIO 1134 Biology I", "course_code": "BIO 1134",
                     "teachers": [{"display_name": "Ana Garcia"}]}]
        if by == "course" and "bio" in search.lower():
            return [{"id": 777, "name": "BIO 1134 Biology I", "course_code": "BIO 1134",
                     "teachers": [{"display_name": "Ana Garcia"}]}]
        return []


class FakeApp:
    def __init__(self, root: Path, admin=True):
        self.store = Store(root)
        self.client = FakeClient(admin)
        self.area_status = {}
        self._courses = [{"id": 101, "name": "Intro to Programming", "title": "Intro to Programming",
                          "code": "CPT 1113", "term_label": "Fall 2026"}]

    def courses(self, refresh=False):
        return [dict(c) for c in self._courses]

    def term_summary(self, refresh=False):
        return {"terms": [{"label": "Fall 2026", "count": 1}], "default": "Fall 2026"}

    def course_dir(self, cid):
        path = self.store.root / str(cid)
        path.mkdir(parents=True, exist_ok=True)
        return path


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = FakeApp(self.tmp)


class LocalState(Base):
    def test_a_course_never_opened_is_not_given_a_folder(self):
        state = hub.local_state(self.app, "404")
        self.assertEqual(state, {"known": False, "writes_today": 0, "worked_at": None})
        self.assertFalse((self.tmp / "404").exists())

    def test_a_canvas_write_counts_once(self):
        cdir = self.tmp / "9"
        cdir.mkdir()
        ledger.record(cdir, "a11y", "Fixed the headings on Week 1.", kind="applied")
        state = hub.local_state(self.app, "9")
        self.assertTrue(state["known"])
        self.assertEqual(state["writes_today"], 1)
        self.assertTrue(state["worked_at"])


class ThePicker(Base):
    def test_found_courses_join_the_list_once(self):
        hub.remember_found(self.app, {"id": 777, "name": "BIO 1134 Biology I", "title": "Biology I"})
        hub.remember_found(self.app, {"id": 101, "name": "Intro to Programming"})
        out = hub.picker_payload(self.app)
        ids = [str(c["id"]) for c in out["courses"]]
        self.assertEqual(ids, ["101", "777"], "an enrolled course is not listed twice")
        found = [c for c in out["courses"] if c.get("found")]
        self.assertEqual([c["id"] for c in found], [777])

    def test_the_found_list_keeps_the_newest_fifty(self):
        for cid in range(60):
            hub.remember_found(self.app, {"id": cid + 1000})
        rows = hub._found(self.app)
        self.assertEqual(len(rows), 50)
        self.assertEqual(rows[0]["id"], 1059)

    def test_nothing_worked_on_means_no_resume(self):
        self.assertIsNone(hub.picker_payload(self.app)["resume"])

    def test_the_course_worked_on_last_is_offered(self):
        cdir = self.tmp / "101"
        cdir.mkdir()
        ledger.record(cdir, "build", "Placed a page in Week 1.")
        resume = hub.picker_payload(self.app)["resume"]
        self.assertEqual(resume["course_id"], 101)
        self.assertEqual(resume["title"], "Intro to Programming")

    def test_the_payload_carries_no_grading_figures(self):
        row = hub.picker_payload(self.app)["courses"][0]
        for gone in ("waiting", "to_grade", "graded", "students"):
            self.assertNotIn(gone, row)


class TheSearch(Base):
    def test_a_single_letter_is_refused(self):
        with self.assertRaises(HTTPError):
            hub.search_courses(self.app, "a")

    def test_a_course_id_opens_that_course(self):
        out = hub.search_courses(self.app, "555")
        self.assertEqual(out["courses"][0]["id"], 555)
        self.assertEqual(out["courses"][0]["how"], "id")
        self.assertEqual(out["courses"][0]["code"], "ENG 1113")

    def test_a_pasted_canvas_link_opens_exactly_that_course(self):
        from types import SimpleNamespace
        self.app.cfg = SimpleNamespace(base_url="https://mgccc.instructure.com")
        for link in ("https://mgccc.instructure.com/courses/555",
                     "https://mgccc.instructure.com/courses/555/modules",
                     "mgccc.instructure.com/courses/555/pages/start-here?module_item_id=9",
                     " https://MGCCC.instructure.com/courses/555#top "):
            self.app.client.calls.clear()
            out = hub.search_courses(self.app, link)
            self.assertEqual(out["direct"], 555, link)
            self.assertEqual([c["id"] for c in out["courses"]], [555])
            # Nothing else is searched: the link already says which course.
            self.assertEqual(self.app.client.calls, [("course", "555")])

    def test_a_link_to_another_canvas_or_a_course_that_cannot_be_opened_says_so(self):
        from types import SimpleNamespace
        self.app.cfg = SimpleNamespace(base_url="https://mgccc.instructure.com")
        out = hub.search_courses(self.app, "https://other.instructure.com/courses/555")
        self.assertEqual(out["courses"], [])
        self.assertIn("other.instructure.com", out["notes"][0])
        self.assertIn("mgccc.instructure.com", out["notes"][0])
        self.assertEqual(self.app.client.calls, [])              # nothing was asked of Canvas
        out = hub.search_courses(self.app, "https://mgccc.instructure.com/courses/999")
        self.assertEqual(out["courses"], [])
        self.assertIn("999", out["notes"][0])
        # Text that merely mentions a path is still an ordinary search.
        self.assertIsNone(hub.course_from_link(self.app, "courses/555 biology"))
        self.assertIsNone(hub.course_from_link(self.app, "ENG 1113"))

    def test_an_unknown_id_says_so(self):
        out = hub.search_courses(self.app, "999")
        self.assertTrue(any("999" in n for n in out["notes"]))

    def test_the_enrolled_list_is_searched_by_code(self):
        out = hub.search_courses(self.app, "cpt 1113")
        self.assertEqual([c["id"] for c in out["courses"]], [101])
        self.assertEqual(out["courses"][0]["how"], "enrolled")

    def test_a_saved_course_with_no_term_code_in_its_name_is_found(self):
        """It crashed: "'str' object has no attribute 'get'". A row this app saved
        carries its term as plain text, and a name with no "202630" in it sent the
        search to read that text as if it were Canvas's own {"name": ...}."""
        self.app._courses = [{"id": 202, "name": "Game Narrative Design", "title": "Game Narrative Design",
                              "code": "IMT 2313", "term": "Fall 2026", "term_code": "202630",
                              "term_label": "Fall 2026", "term_sort": 202630, "teachers": ["Avery Chen"]},
                             {"id": 203, "name": "Sandbox", "title": "Sandbox", "code": "",
                              "term": "Default Term", "term_label": "Other", "teachers": []},
                             {"id": 204, "name": "Old Sandbox", "title": "Old Sandbox", "term": None}]
        out = hub.search_courses(self.app, "narrative")
        row = out["courses"][0]
        self.assertEqual((row["id"], row["term_label"], row["term"]), (202, "Fall 2026", "Fall 2026"))
        self.assertEqual(row["teachers"], ["Avery Chen"])            # a saved row's teachers are kept
        self.assertEqual([c["id"] for c in hub.search_courses(self.app, "sandbox")["courses"]], [203, 204])

    def test_a_term_is_read_whether_canvas_sent_it_or_this_app_saved_it(self):
        from courseforge import terms
        for term in ({"name": "Fall 2026"}, "Fall 2026"):
            got = terms.term_of({"name": "Game Narrative Design", "term": term})
            self.assertEqual(got["label"], terms.term_of({"name": "202630 X"})["label"], term)
        for odd in (None, "", "Default Term", 7, ["x"]):
            terms.term_of({"name": "No code here", "term": odd})      # never raises

    def test_an_admin_searches_by_teacher(self):
        out = hub.search_courses(self.app, "Garcia")
        self.assertTrue(out["admin"])
        self.assertEqual([c["id"] for c in out["courses"]], [777])
        self.assertEqual(out["courses"][0]["teachers"], ["Ana Garcia"])
        self.assertIn(("account_courses", 1, "Garcia", "teacher"), self.app.client.calls)

    def test_a_course_found_two_ways_is_listed_once(self):
        out = hub.search_courses(self.app, "bio")
        self.assertEqual([c["id"] for c in out["courses"]], [777])

    def test_without_admin_rights_it_says_why(self):
        app = FakeApp(self.tmp, admin=False)
        out = hub.search_courses(app, "Garcia")
        self.assertFalse(out["admin"])
        self.assertEqual(out["courses"], [])
        self.assertTrue(any("course id" in n for n in out["notes"]))

    def test_the_search_and_the_list_routes_exist(self):
        from courseforge.routing import ROUTER
        seen = {(r.method, r.pattern) for r in ROUTER.routes}
        for want in (("GET", "/api/course-search"), ("POST", "/api/course-search/open"),
                     ("POST", "/api/picker/refresh"), ("GET", "/api/picker")):
            self.assertIn(want, seen)


class TheHub(Base):
    def test_the_hub_has_no_grade_or_attendance_card(self):
        out = hub.build_hub(self.app, "101")
        self.assertNotIn("grade", out["areas"])
        self.assertNotIn("attendance", out["areas"])
        labels = [s["label"] for s in out["stats"]]
        self.assertEqual(labels, ["Canvas writes today", "Changes recorded"])

    def test_a_found_course_names_its_teachers(self):
        hub.remember_found(self.app, {"id": 777, "name": "BIO 1134 Biology I",
                                      "teachers": ["Ana Garcia"]})
        out = hub.build_hub(self.app, "777")
        self.assertEqual(out["course"]["teachers"], ["Ana Garcia"])


if __name__ == "__main__":
    unittest.main()
