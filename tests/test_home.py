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
        self.ends_after = []
        self.access = {}

    def course(self, cid):
        self.calls.append(("course", cid))
        if str(cid) == "555":
            return {"id": 555, "name": "202630-ENG-1113-01 Composition I",
                    "course_code": "ENG 1113", "term": {"name": "Fall 2026"}}
        raise RuntimeError("404")

    def admin_accounts(self):
        self.calls.append(("accounts",))
        return [{"id": 1, "name": "Gulf Coast"}] if self.admin else []

    def course_access(self, cid):
        """The course with what Canvas says this account may do in it."""
        self.calls.append(("course_access", str(cid)))
        if str(cid) in self.access:
            got = self.access[str(cid)]
            if isinstance(got, Exception):
                raise got
            return got
        return {"id": int(cid), "name": "A course", "concluded": False,
                "permissions": {"create_discussion_topic": True, "create_announcement": True}}

    def course_rights(self, cid, names):
        """Yes or no per right named, for this account. No to all unless a test says otherwise."""
        self.calls.append(("course_rights", str(cid), tuple(names)))
        got = getattr(self, "rights", {}).get(str(cid))
        if isinstance(got, Exception):
            raise got
        return {n: bool((got or {}).get(n)) for n in names}

    def account_courses(self, account_id, search, by="course", limit=25, ends_after=None):
        self.calls.append(("account_courses", account_id, search, by))
        self.ends_after.append(ends_after)
        if search.lower() == "rivers":                 # an instructor with years of sections
            if by != "teacher":
                return []
            rows = [{"id": 900 + i, "name": f"{code} CPT 1113 0{i} Intro to Programming", "course_code": "CPT 1113",
                     "teachers": [{"display_name": "Sam Rivers"}], "_first": first}
                    for i, (code, first) in enumerate([("202430", "2024-08-01"), ("202510", "2025-01-01"),
                                                       ("202530", "2025-08-01"), ("202610", "2026-01-01"),
                                                       ("202630", "2026-08-01"), ("202710", "2027-01-01")])]
            rows.append({"id": 990, "name": "Sandbox for Sam Rivers", "course_code": "SBX", "teachers": []})
            # Canvas leaves out what ended before the date it is given.
            return [r for r in rows if not ends_after or not r.get("_first") or r["_first"] >= ends_after]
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
        # (Within a term, results now come back by name.)
        self.assertEqual([c["id"] for c in hub.search_courses(self.app, "sandbox")["courses"]], [204, 203])

    def test_a_term_is_read_whether_canvas_sent_it_or_this_app_saved_it(self):
        from courseforge import terms
        for term in ({"name": "Fall 2026"}, "Fall 2026"):
            got = terms.term_of({"name": "Game Narrative Design", "term": term})
            self.assertEqual(got["label"], terms.term_of({"name": "202630 X"})["label"], term)
        for odd in (None, "", "Default Term", 7, ["x"]):
            terms.term_of({"name": "No code here", "term": odd})      # never raises

    # ---- the term filter (the demo: an instructor's name brought back years of old sections)
    def at(self, y, m, d):
        from datetime import date
        from unittest import mock
        from courseforge import terms
        real = terms.current_code
        return mock.patch.object(terms, "current_code", lambda today=None: real(today or date(y, m, d)))

    def test_a_name_brings_back_this_term_and_the_coming_ones_by_default(self):
        with self.at(2026, 12, 18):
            out = hub.search_courses(self.app, "Rivers")
        self.assertEqual(out["term"], "current")
        self.assertEqual([c["term_label"] for c in out["courses"]][:2], ["Spring 2027", "Fall 2026"])   # newest first
        self.assertEqual([c["id"] for c in out["courses"]], [905, 904, 990])      # and the undated sandbox, last
        # Canvas itself was asked to leave out what ended before this term began.
        self.assertEqual(set(self.app.client.ends_after), {"2026-08-01"})

    def test_all_terms_and_one_named_term(self):
        with self.at(2026, 12, 18):
            every = hub.search_courses(self.app, "Rivers", term="all")
            self.assertEqual(len(every["courses"]), 7)
            self.assertEqual(set(self.app.client.ends_after[-2:]), {None})
            one = hub.search_courses(self.app, "Rivers", term="202530")
        self.assertEqual([c["id"] for c in one["courses"]], [902])
        self.assertTrue(any("not shown" in n for n in one["notes"]))            # and says others exist
        self.assertEqual(one["older"], 4)                                      # each course left out is counted once

    def test_nothing_in_the_current_terms_points_at_all_terms(self):
        with self.at(2028, 3, 1):
            out = hub.search_courses(self.app, "Rivers")
        self.assertEqual([c["id"] for c in out["courses"]], [990])               # only the sandbox is left
        with self.at(2026, 12, 18):
            out = hub.search_courses(self.app, "zzzz")
        self.assertEqual(out["courses"], [])
        self.assertIn("All terms", out["notes"][0])

    def test_the_term_box_offers_current_then_recent_terms_then_all(self):
        with self.at(2026, 12, 18):
            choices = hub.search_courses(self.app, "Rivers")["terms"]
        self.assertEqual(choices[0], {"value": "current", "label": "Current and upcoming terms"})
        self.assertEqual([c["label"] for c in choices[1:4]], ["Spring 2027", "Fall 2026", "Summer 2026"])
        self.assertEqual(choices[-1], {"value": "all", "label": "All terms"})

    def test_a_course_id_or_a_link_is_never_filtered_by_term(self):
        with self.at(2030, 1, 15):                                               # long after Fall 2026
            out = hub.search_courses(self.app, "555")
        self.assertEqual([c["id"] for c in out["courses"]], [555])

    def test_an_odd_term_value_falls_back_to_current(self):
        with self.at(2026, 12, 18):
            self.assertEqual(hub.search_courses(self.app, "Rivers", term="'; drop")["term"], "current")

    def test_stepping_through_terms(self):
        from courseforge import terms
        self.assertEqual([terms.step("202630", k) for k in (1, 0, -1, -2, -3)],
                         ["202710", "202630", "202620", "202610", "202530"])
        self.assertEqual(terms.first_day("202630").isoformat(), "2026-08-01")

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


class AnInstructorByNameAndTerm(Base):
    """'Brian Donegan Fall 2026' found nothing, though he taught three sections
    that term. The whole line went to Canvas as a name, and 'Fall 2026' is in
    nobody's name. Three more ways it could miss are closed here too."""

    COURSES = [
        {"id": 734704, "name": "202630 DDT 2153 06A Civil Planning and Design (Online)", "course_code": "DDT 2153",
         "term": {"name": "Fall 2026 (MSVCC)"}, "teachers": [{"display_name": "Brian Donegan"}]},
        {"id": 735206, "name": "202630 DDT 2623 06A Architectural Design II (Online)", "course_code": "DDT 2623",
         "term": {"name": "Fall 2026 (MSVCC)"}, "teachers": [{"display_name": "Brian Donegan"}]},
        {"id": 735489, "name": "202630 DDT 1163 06A Engineering Graphics (Online)", "course_code": "DDT 1163",
         "term": {"name": "Fall 2026 (MSVCC)"}, "teachers": [{"display_name": "Brian Donegan"}]},
        {"id": 701001, "name": "202530 DDT 1163 06A Engineering Graphics (Online)", "course_code": "DDT 1163",
         "term": {"name": "Fall 2025 (MSVCC)"}, "teachers": [{"display_name": "Brian Donegan"}]},
    ]

    def canvas(self, answer, accounts=None):
        """answer(search, by, ends_after) -> courses."""
        client = self.app.client
        asked = []

        def account_courses(account_id, search, by="course", limit=25, ends_after=None):
            asked.append((account_id, search, by, ends_after))
            return [dict(c) for c in answer(search, by, ends_after)]
        client.account_courses = account_courses
        if accounts is not None:
            client.admin_accounts = lambda: accounts
        return asked

    def by_teacher(self, name="brian donegan"):
        return lambda search, by, after: self.COURSES if by == "teacher" and search.lower() == name else []

    def search(self, q, **kw):
        from datetime import date
        from unittest import mock
        from courseforge import terms
        real = terms.current_code
        with mock.patch.object(terms, "current_code", lambda today=None: real(today or date(2026, 12, 18))):
            return hub.search_courses(self.app, q, **kw)

    def test_the_term_typed_with_the_name_is_read_as_the_term(self):
        asked = self.canvas(self.by_teacher())
        out = self.search("Brian Donegan Fall 2026")
        self.assertEqual(sorted(c["id"] for c in out["courses"]), [734704, 735206, 735489])
        self.assertEqual((out["q"], out["term"], out["term_from_query"]), ("Brian Donegan", "202630", True))
        self.assertTrue(all(a[1] == "Brian Donegan" for a in asked), "Canvas was asked for the name alone")
        self.assertIn("Looking in Fall 2026", out["notes"][0])
        for typed in ("fall 2026 Brian Donegan", "Brian Donegan, Fall 26", "Brian Donegan fall'26"):
            self.canvas(self.by_teacher())
            self.assertEqual(len(self.search(typed)["courses"]), 3, typed)

    def test_how_a_term_is_read_out_of_a_line(self):
        from courseforge import terms
        self.assertEqual(terms.from_text("Brian Donegan Fall 2026"), ("202630", "Brian Donegan"))
        self.assertEqual(terms.from_text("spring 27 Rivers"), ("202710", "Rivers"))
        self.assertEqual(terms.from_text("Summer 2026 BIO 1134"), ("202620", "BIO 1134"))
        self.assertEqual(terms.from_text("Autumn 2026 Lee"), ("202630", "Lee"))
        self.assertEqual(terms.from_text("202630 DDT 2153"), ("202630", "202630 DDT 2153"))   # a code stays in
        self.assertEqual(terms.from_text("Brian Donegan"), (None, "Brian Donegan"))
        self.assertEqual(terms.from_text("Fall Prevention"), (None, "Fall Prevention"))       # no year, no term
        self.assertEqual(terms.from_text("Springfield 2026"), (None, "Springfield 2026"))

    def test_a_term_and_nothing_else_asks_for_a_name(self):
        from courseforge.routing import HTTPError
        with self.assertRaises(HTTPError) as cm:
            self.search("Fall 2026")
        self.assertIn("as well as the term", str(cm.exception))

    def test_a_course_code_in_the_line_sets_the_term_so_its_own_course_is_not_filtered_out(self):
        self.canvas(lambda search, by, after: [self.COURSES[3]] if by == "course" and "202530" in search else [])
        out = self.search("202530 DDT 1163")
        self.assertEqual([c["id"] for c in out["courses"]], [701001])

    def test_when_canvas_leaves_it_out_by_date_it_is_asked_again_and_kept_to_the_term_here(self):
        """Canvas's term dates are not dependable: a Fall term can carry an end date in the past."""
        answer = lambda search, by, after: ([] if after else (self.COURSES if by == "teacher" else []))  # noqa: E731
        asked = self.canvas(answer)
        out = self.search("Brian Donegan", term="202630")
        self.assertEqual(sorted(c["id"] for c in out["courses"]), [734704, 735206, 735489])   # not the 2025 one
        self.assertEqual([a[3] for a in asked], ["2026-08-01", "2026-08-01", None, None])

    def test_a_name_canvas_holds_differently_is_still_found_and_a_namesake_is_not(self):
        held = [dict(c, teachers=[{"display_name": "Donegan, Brian K."}]) for c in self.COURSES[:3]]
        other = {"id": 800001, "name": "202630 NUR 1113 01 Nursing I", "course_code": "NUR 1113",
                 "teachers": [{"display_name": "Mary Donegan"}]}
        asked = self.canvas(lambda search, by, after: held + [other]
                            if by == "teacher" and search.lower() == "donegan" else [])
        out = self.search("Brian Donegan", term="202630")
        self.assertEqual(sorted(c["id"] for c in out["courses"]), [734704, 735206, 735489])
        self.assertEqual(asked[-1][1:3], ("donegan", "teacher"))

    def test_a_sub_account_is_not_searched_twice_and_more_than_five_accounts_are_reached(self):
        accounts = [{"id": 46, "name": "CareerTech-HC"}, {"id": 198, "name": "DDT", "parent_account_id": 46}] + \
                   [{"id": 300 + n, "name": "Campus %d" % n} for n in range(6)]
        asked = self.canvas(lambda search, by, after: [], accounts=accounts)
        self.search("Brian Donegan", term="all")
        seen = {a[0] for a in asked}
        self.assertNotIn(198, seen, "its parent's search already covers it")
        self.assertEqual(seen, {46, 300, 301, 302, 303, 304, 305})

    def test_finding_nothing_says_what_was_looked_for_and_where(self):
        self.canvas(lambda search, by, after: [],
                    accounts=[{"id": 46, "name": "CareerTech-HC"}])
        out = self.search("Brian Donegan Fall 2026")
        said = " ".join(out["notes"])
        self.assertIn('Nothing in Fall 2026 matches "Brian Donegan".', said)
        self.assertIn("Looked in your own courses and in CareerTech-HC, by course name and by teacher.", said)
        self.assertEqual(out["courses"], [])

    def test_a_course_id_and_a_link_are_never_read_as_a_term(self):
        out = self.search("202630")                                   # all digits: a course id
        self.assertFalse(out.get("term_from_query"))


class CanIChangeThisCourse(Base):
    """The demo: "Apply to Canvas" failed on a course the designer could not
    edit, after the work was done. Canvas is asked when the course is opened."""

    def setUp(self):
        super().setUp()
        hub._ACCESS.clear()

    def test_a_course_the_account_can_change(self):
        got = hub.course_access(self.app, 101)
        self.assertEqual((got["can_edit"], got["kind"], got["sentence"]), (True, "ok", ""))

    def test_a_course_on_another_campus_is_view_only_and_says_what_to_do(self):
        self.app.client.access["202"] = {"id": 202, "concluded": False, "permissions": {
            "create_discussion_topic": False, "create_announcement": False}}
        got = hub.course_access(self.app, 202)
        self.assertEqual((got["can_edit"], got["kind"]), (False, "view_only"))
        self.assertIn("none of the rights to change", got["sentence"])
        self.assertIn("warning only", got["sentence"])               # nothing is blocked by it
        self.assertIn("another campus", got["sentence"])
        self.assertIn("prepare fixes on this computer", got["sentence"])        # what still works
        self.assertIn("pages, files, assignments and quizzes", got["detail"])   # what was asked about

    def test_a_sub_account_admin_who_is_not_in_the_course_is_not_called_view_only(self):
        """The designers' own case: rights come from an admin role on a
        sub-account. The course's two discussion rights read no; the content
        rights, asked by name, read yes. That is a yes."""
        self.app.client.access["752303"] = {"id": 752303, "concluded": False, "permissions": {
            "create_discussion_topic": False, "create_announcement": False}}
        self.app.client.rights = {"752303": {n: True for n in hub.RIGHT_NAMES}}
        got = hub.course_access(self.app, 752303)
        self.assertEqual((got["can_edit"], got["kind"], got["sentence"], got["detail"]), (True, "ok", "", ""))
        self.assertEqual(got["rights"], {"pages": True, "files": True, "assignments": True, "content": True})
        asked = next(c for c in self.app.client.calls if c[0] == "course_rights")
        self.assertEqual(asked[2], hub.RIGHT_NAMES)

    def test_one_yes_in_a_group_is_a_yes_whichever_name_canvas_knows(self):
        # An older Canvas answers the old names; a newer one the split ones; some send "true" as text.
        self.app.client.access["301"] = {"id": 301, "permissions": {
            "create_discussion_topic": False, "create_announcement": False}}
        self.app.client.rights = {"301": {"manage_wiki": True, "manage_files": True,
                                          "manage_assignments": True, "manage_content": True}}
        self.assertEqual(hub.course_access(self.app, 301)["rights"],
                         {"pages": True, "files": True, "assignments": True, "content": True})
        self.assertTrue(hub._yes("true") and hub._yes(True))
        self.assertFalse(hub._yes("false") or hub._yes(None) or hub._yes(0))

    def test_some_rights_and_not_others_is_no_warning_and_says_which_are_missing(self):
        self.app.client.access["302"] = {"id": 302, "permissions": {}}
        self.app.client.rights = {"302": {"manage_wiki_update": True, "manage_assignments_edit": True}}
        got = hub.course_access(self.app, 302)
        self.assertTrue(got["can_edit"])                              # no strip: the work can go ahead
        self.assertEqual(got["sentence"], "")
        self.assertIn("files and modules and other course content", got["detail"])

    def test_when_canvas_will_not_answer_about_rights_the_two_discussion_rights_never_mean_no(self):
        from courseforge.canvas import CanvasError
        self.app.client.access["303"] = {"id": 303, "permissions": {
            "create_discussion_topic": False, "create_announcement": False}}
        self.app.client.rights = {"303": CanvasError(404, "/api/v1/courses/303/permissions", "not found")}
        got = hub.course_access(self.app, 303)
        self.assertEqual((got["can_edit"], got["kind"], got["sentence"]), (None, "unknown", ""))
        self.app.client.rights = {}                                   # and it was not remembered
        self.assertEqual(hub.course_access(self.app, 303)["kind"], "view_only")

    def test_a_course_that_has_ended(self):
        self.app.client.access["203"] = {"id": 203, "concluded": True, "permissions": {
            "create_discussion_topic": False, "create_announcement": False}}
        self.assertEqual(hub.course_access(self.app, 203)["kind"], "ended")
        # An ended course the account can still change (an admin) is not warned about.
        self.app.client.access["204"] = {"id": 204, "concluded": True, "permissions": {
            "create_discussion_topic": True, "create_announcement": False}}
        self.assertTrue(hub.course_access(self.app, 204)["can_edit"])

    def test_a_course_that_cannot_be_opened_at_all(self):
        from courseforge.canvas import CanvasError
        self.app.client.access["205"] = CanvasError(403, "/api/v1/courses/205", "unauthorized")
        got = hub.course_access(self.app, 205)
        self.assertEqual((got["can_edit"], got["kind"]), (False, "closed"))

    def test_when_it_cannot_be_found_out_nothing_is_claimed_or_remembered(self):
        self.app.client.access["206"] = TimeoutError("timed out")
        got = hub.course_access(self.app, 206)
        self.assertEqual((got["can_edit"], got["sentence"]), (None, ""))
        self.app.client.access["207"] = {"id": 207}                              # Canvas did not say,
        self.app.client.rights = {"207": TimeoutError("timed out")}              # either way it was asked
        self.assertIsNone(hub.course_access(self.app, 207)["can_edit"])
        from courseforge.canvas import CanvasError
        self.app.client.access["208"] = CanvasError(403, "/x", "403 Forbidden (Rate Limit Exceeded)")
        self.assertIsNone(hub.course_access(self.app, 208)["can_edit"])          # busy is not "not allowed"
        del self.app.client.access["206"]
        self.assertTrue(hub.course_access(self.app, 206)["can_edit"])            # asked again, not cached

    def test_the_answer_is_remembered_for_a_while_and_can_be_asked_again(self):
        hub.course_access(self.app, 101)
        hub.course_access(self.app, 101)
        self.assertEqual(self.app.client.calls.count(("course_access", "101")), 1)
        hub.course_access(self.app, 101, fresh=True)
        self.assertEqual(self.app.client.calls.count(("course_access", "101")), 2)

    def test_it_reads_the_course_only_and_passes_the_content_policy(self):
        from courseforge import canvas_policy
        canvas_policy.check_scope("content", "GET",
                                  "/api/v1/courses/101?include[]=permissions&include[]=concluded&include[]=term")
        canvas_policy.check_scope("content", "GET",
                                  "/api/v1/accounts/1/courses?search_term=rivers&search_by=teacher"
                                  "&include[]=term&include[]=teachers&per_page=25&ends_after=2026-08-01")
        with self.assertRaises(canvas_policy.PolicyDenied):
            canvas_policy.check_scope("content", "GET", "/api/v1/courses/101?include[]=students")
        src = (Path(hub.__file__).parent.parent / "canvas.py").read_text(encoding="utf-8")
        at = src.index("def course_access")
        self.assertIn('include=["permissions", "concluded", "term"]', src[at:at + 700])
        self.assertIn("attempts=1, timeout=8", src[at:at + 700])      # asked once, briefly: it must not hold a page up
        at = src.index("def course_rights")
        self.assertIn('f"/courses/{course_id}/permissions", attempts=1, timeout=8', src[at:at + 700])

    def test_the_rights_question_is_the_only_thing_that_path_may_be_used_for(self):
        """One narrow door: this account's own rights in one course, by name.
        Anything else on or beside that path stays refused."""
        from courseforge import canvas_policy as policy
        from courseforge.canvas import _encode
        ask = "/api/v1/courses/752303/permissions?" + _encode({"permissions": list(hub.RIGHT_NAMES)})
        policy.check_scope("content", "GET", ask)                               # exactly what the client sends
        policy.check_scope("content", "GET", "/api/v1/courses/1/permissions?permissions[]=manage_wiki")
        refused = [
            ("GET", "/api/v1/courses/1/permissions"),                           # no names: not this question
            ("POST", ask), ("PUT", ask), ("DELETE", ask),                       # asking only, never changing
            ("GET", ask + "&include[]=students"),                               # people slipped in beside it
            ("GET", ask + "&as_user_id=5"),                                     # or somebody else's rights
            ("GET", "/api/v1/courses/1/permissions?permissions[]=../users"),    # a name is a plain word
            ("GET", "/api/v1/courses/1/permissions?permissions[]=Manage Wiki"),
            ("GET", "/api/v1/accounts/1/permissions?permissions[]=manage_wiki"),  # a course, nothing wider
            ("GET", "/api/v1/courses/1/permissions/users?permissions[]=manage_wiki"),
            ("GET", "/api/v1/courses/1/users/5/permissions?permissions[]=manage_wiki"),
            ("GET", "/api/v1/courses/1/enrollments"),                           # the deny list is untouched
            ("GET", "/api/v1/courses/1/users"),
        ]
        for method, url in refused:
            with self.assertRaises(policy.PolicyDenied, msg="%s %s" % (method, url)):
                policy.check_scope("content", method, url)

    def test_adding_a_course_from_search_says_so_at_once(self):
        self.app.client.access["777"] = {"id": 777, "permissions": {
            "create_discussion_topic": False, "create_announcement": False}}
        from types import SimpleNamespace
        out = hub.course_search_open(SimpleNamespace(app=self.app, body={"id": 777, "name": "BIO 1134"}))
        self.assertTrue(out["ok"])
        self.assertEqual(out["access"]["kind"], "view_only")

    def test_check_again_has_three_answers_and_the_strip_belongs_to_one_course(self):
        js = (Path(__file__).resolve().parent.parent / "courseforge/web/js/hub.js").read_text(encoding="utf-8")
        self.assertIn("fresh.can_edit === true", js)                    # "could not find out" is not "yes"
        self.assertIn("fresh.can_edit === false", js)
        self.assertIn("Canvas could not be asked just now", js)
        self.assertNotIn("const ok = fresh.can_edit !== false", js)
        self.assertIn("shown.dataset.cid !== cid", js)                  # course A's warning never sits on course B


class OnThePage(unittest.TestCase):
    WEB = Path(hub.__file__).parent.parent / "web"

    def src(self, name):
        return (self.WEB / "js" / name).read_text(encoding="utf-8")

    def test_both_searches_have_the_term_box_and_send_it(self):
        home, visit = self.src("home.js"), self.src("visit.js")
        self.assertIn("termSelectHtml('homeSearchTerm', S.searchTerm)", home)
        self.assertIn("'&term=' + encodeURIComponent(S.searchTerm || 'current')", home)
        self.assertIn("termSelectHtml('prepSearchTerm', S.visit.prepTerm)", visit)
        self.assertIn("'&term=' + encodeURIComponent(S.visit.prepTerm || 'current')", visit)
        self.assertIn('aria-label="Which terms to search"', home)      # a box with a name

    def test_the_term_choices_have_their_own_route(self):
        from courseforge.routing import ROUTER
        have = {(r.method, r.pattern) for r in ROUTER.routes}
        self.assertIn(("GET", "/api/course-search/terms"), have)
        self.assertIn(("GET", "/api/courses/{cid}/access"), have)

    def test_every_screen_of_a_course_says_when_it_cannot_be_changed(self):
        hub_js = self.src("hub.js")
        self.assertIn("document.addEventListener('studio:view'", hub_js)
        self.assertIn("'/access'", hub_js)
        self.assertIn("<b>View only.</b>", hub_js)
        self.assertIn("a.can_edit !== false", hub_js)                 # not known is not a warning
        self.assertIn("id=\"accessAgain\"", hub_js)
        # And as a course is added to the list of courses to get ready.
        visit = self.src("visit.js")
        self.assertIn("noteAccess(row, got)", visit)
        self.assertIn("pill('view only', 'v-warn')", visit)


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
