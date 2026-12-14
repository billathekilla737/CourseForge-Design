"""Regressions from the December audit of the whole app.

Each test pins one thing an instructional designer would have hit, named for
what was wrong. The page-side ones read the source, since there is no
JavaScript runner here.
"""
import re
import unittest
from pathlib import Path

from courseforge import canvas_policy
from courseforge.courseops import due_dates

REPO = Path(__file__).resolve().parent.parent
WEB = REPO / "courseforge" / "web"


def js(name: str) -> str:
    return (WEB / "js" / name).read_text(encoding="utf-8")


class NoStudentIdsRideAlongWithAssignments(unittest.TestCase):
    """include[]=assignment_visibility makes Canvas list the ids of the
    students who can see each assignment. Both assignment listings asked for
    it and nothing used it. Design reads no students."""

    def test_the_policy_refuses_it(self):
        with self.assertRaises(canvas_policy.PolicyDenied):
            canvas_policy.check_scope(
                "content", "GET", "/api/v1/courses/1/assignments?include[]=assignment_visibility")
        canvas_policy.check_scope("content", "GET", "/api/v1/courses/1/assignments?order_by=position")

    def test_no_client_method_asks_for_it(self):
        for name in ("canvas.py", "canvas_content.py", "canvas_course.py", "canvas_files.py"):
            src = (REPO / "courseforge" / name).read_text(encoding="utf-8")
            for m in re.finditer(r"assignment_visibility", src):
                line = src[src.rfind("\n", 0, m.start()) + 1:src.find("\n", m.end())]
                self.assertTrue(line.lstrip().startswith("#"), f"{name} still asks for it: {line.strip()}")


class TheAssistantSuggestsDesignWork(unittest.TestCase):
    def test_no_starter_asks_about_grades_or_students(self):
        from courseforge.assistant import session
        for job in session.QUICK_JOBS:
            text = (job["label"] + " " + job["prompt"]).lower()
            for word in ("graded so far", "who is behind", "class doing", "the tags"):
                self.assertNotIn(word, text, job["label"])

    def test_the_allow_card_does_not_talk_about_grading(self):
        for name in ("gate.py", "manager.py"):
            src = (REPO / "courseforge" / "assistant" / name).read_text(encoding="utf-8")
            strings = re.findall(r'"([^"\n]{12,})"', src)
            for s in strings:
                self.assertNotIn("grading data", s, f"{name}: {s}")
                self.assertNotIn("grading files", s, f"{name}: {s}")
        self.assertNotIn("the swap covers", js("assistant.js"))


class ImportAddAnywayCanBeUsed(unittest.TestCase):
    """The tick was read off a checkbox that only exists while the plan is
    refused. The second dry run cleared the refusal, the box went with it, and
    Import was sent without it and refused again."""

    def test_the_tick_is_remembered_not_read_off_the_page(self):
        src = js("courseops.js")
        self.assertIn("force: !!S.tools.importForce", src)
        self.assertNotIn("force: on('imForce')", src)
        self.assertIn("S.tools.importForce = force.checked", src)


class TypedStartDateStillGetsTheCalendar(unittest.TestCase):
    BASE = {"start": None, "weeks": 16, "term": None, "finals_end": None, "breaks": [],
            "weekday": "Monday", "time": "23:59", "sources": {}, "missing": ["start", "finals_end"]}

    def setUp(self):
        from courseforge.courseops import calendar as cal
        if not cal.lookup("2026-08-17"):
            self.skipTest("the academic calendar has no Fall 2026")

    def test_a_typed_start_brings_finals_week_and_days_off(self):
        """A sandbox has no start date in Canvas. Typing one used to leave the
        days off empty with no warning, so due dates landed on Thanksgiving."""
        out = due_dates._apply_overrides(dict(self.BASE), {"start": "2026-08-17"})
        self.assertEqual(out["term"], "Fall 2026")
        self.assertTrue(out["finals_end"])
        self.assertTrue(out["breaks"], "the days off did not come from the calendar")
        self.assertEqual(out["missing"], [])

    def test_days_off_from_the_old_term_do_not_follow_a_new_start(self):
        fall = dict(self.BASE, start="2026-08-17", term="Fall 2026", finals_end="2026-12-11",
                    breaks=["2026-09-07"], missing=[])
        # the page sends every box back, unchanged ones included
        out = due_dates._apply_overrides(fall, {"start": "2027-01-11", "term": "Fall 2026",
                                                "finals_end": "2026-12-11", "breaks": "2026-09-07"})
        self.assertEqual(out["term"], "Spring 2027")
        self.assertNotEqual(out["finals_end"], "2026-12-11")
        self.assertNotIn("2026-09-07", out["breaks"])

    def test_days_off_someone_typed_are_kept(self):
        fall = dict(self.BASE, start="2026-08-17", term="Fall 2026", finals_end="2026-12-11",
                    breaks=["2026-09-07"], missing=[])
        out = due_dates._apply_overrides(fall, {"start": "2027-01-11", "breaks": "2027-03-08..2027-03-12"})
        self.assertEqual(out["breaks"], ["2027-03-08..2027-03-12"])


class SmallerThings(unittest.TestCase):
    def test_outcomes_sends_the_course_code_that_was_typed(self):
        self.assertRegex(js("courseops.js"), r"course_code: val\('sloCode'\)")

    def test_points_are_only_asked_for_graded_things(self):
        src = js("content.js")
        self.assertIn("const graded = ['assignment', 'discussion', 'quiz'].includes(kind.id)", src)
        self.assertIn("${graded ? '' : ' hidden'}", src)

    def test_no_error_text_names_the_old_product(self):
        src = (REPO / "courseforge" / "server.py").read_text(encoding="utf-8")
        self.assertNotIn("Studio was restarted", src)
        self.assertNotIn("Studio server on this machine", src)

    def test_the_claude_banner_tells_missing_from_signed_out(self):
        src = js("core.js")
        self.assertIn("Claude Code is not installed on this computer", src)
        self.assertIn("Claude is not signed in", src)
        self.assertIn("bnClaudeAgain", src)


if __name__ == "__main__":
    unittest.main()
