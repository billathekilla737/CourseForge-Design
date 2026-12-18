"""The path through a visit: the order, and the one thing to do next.

A visit used to be a row of tabs: starting it only stamped a time, and the
questions page with nothing to ask sent the designer back where they came from.
`core.guide_from` decides what comes next from the report card and the sign-off
state, and the page shows it on every Visit screen.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from courseforge.visit import core  # noqa: E402


def card(**over):
    c = {"course_id": "7", "course": "ENG 1113", "needs_prep": False,
         "questions": {"open": 0, "total": 0}, "sections": [], "policies": None,
         "session": {}}
    c.update(over)
    return c


LIVE = {"started_at": "2026-12-14T15:00:00+00:00", "ended_at": None, "instructor": "Avery Chen"}
# Ended an hour ago: still "what is next". (A visit that ended long ago is history; see LongOver.)
from datetime import datetime, timedelta, timezone  # noqa: E402
ENDED = dict(LIVE, ended_at=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds"))
FOUND = [{"id": "pptx", "label": "PowerPoint", "findings": [{"text": "a", "severity": 3}, {"text": "b", "severity": 2}]}]
NOTHING_WAITING = {"waiting_total": 0, "covered": False, "not_covered": [], "latest": None}


def waiting(n, covered=False, at=None):
    return {"waiting_total": n, "covered": covered,
            "not_covered": [] if covered else [{"id": "pptx", "text": "x", "count": n}],
            "latest": {"at": at} if at else None}


class TheOrder(unittest.TestCase):
    def test_the_steps_are_in_the_order_of_a_visit(self):
        g = core.guide_from(card(), NOTHING_WAITING)
        self.assertEqual([s["id"] for s in g["steps"]], ["ready", "ask", "fix", "signoff", "wrap"])
        self.assertEqual([s["label"] for s in g["steps"]],
                         ["Get ready", "Ask the instructor", "Fix it", "Sign off", "Wrap up"])

    def test_every_step_leads_somewhere_in_this_course(self):
        for s in core.guide_from(card(), NOTHING_WAITING)["steps"]:
            self.assertTrue(s["href"].startswith("#/c/7/visit/"), s)
        hrefs = {s["id"]: s["href"] for s in core.guide_from(card(), NOTHING_WAITING)["steps"]}
        self.assertEqual(hrefs["ask"], "#/c/7/visit/ask")
        self.assertEqual(hrefs["fix"], "#/c/7/visit/card/fix")
        self.assertEqual(hrefs["signoff"], "#/c/7/visit/signoff")
        self.assertEqual(hrefs["wrap"], "#/c/7/visit/summary")

    def test_without_the_sign_off_feature_its_step_is_left_out(self):
        g = core.guide_from(card(session=LIVE), None)
        self.assertEqual([s["id"] for s in g["steps"]], ["ready", "ask", "fix", "wrap"])
        self.assertEqual(g["next"]["step"], "wrap")


class WhatComesNext(unittest.TestCase):
    def nxt(self, c, so=NOTHING_WAITING):
        return core.guide_from(c, so)["next"]

    def test_a_course_not_looked_at_is_looked_at_first_visit_or_no_visit(self):
        for sess in ({}, LIVE):
            n = self.nxt(card(needs_prep=True, session=sess))
            self.assertEqual((n["step"], n["action"], n["label"]), ("ready", "prep", "Get this course ready"))
            self.assertIn("writes nothing to Canvas", n["text"])

    def test_a_course_that_is_ready_waits_for_the_visit_to_start(self):
        n = self.nxt(card(questions={"open": 4, "total": 4}))
        self.assertEqual((n["action"], n["label"]), ("start", "Start the visit"))

    def test_starting_leads_to_the_questions_when_there_are_any(self):
        n = self.nxt(card(session=LIVE, questions={"open": 4, "total": 6}, sections=FOUND))
        self.assertEqual((n["step"], n["action"], n["href"]), ("ask", "", "#/c/7/visit/ask"))
        self.assertIn("4 questions", n["text"])

    def test_with_nothing_to_ask_it_goes_on_to_what_was_found(self):
        n = self.nxt(card(session=LIVE, sections=FOUND))
        self.assertEqual((n["step"], n["href"]), ("fix", "#/c/7/visit/card/fix"))
        self.assertIn("2 things", n["text"])

    def test_a_missing_syllabus_statement_counts_as_something_found(self):
        n = self.nxt(card(session=LIVE, policies={"missing": ["Title IX"], "empty": False}))
        self.assertEqual(n["step"], "fix")
        self.assertIn("1 thing to fix was found", n["text"])

    def test_fixing_comes_before_sign_off_as_the_path_says(self):
        n = self.nxt(card(session=LIVE, sections=FOUND), waiting(3))
        self.assertEqual(n["step"], "fix")
        self.assertIn("go on to sign-off", n["text"])

    def test_fixed_work_waiting_asks_for_the_instructors_approval(self):
        n = self.nxt(card(session=LIVE), waiting(3))
        self.assertEqual((n["step"], n["label"]), ("signoff", "Go to sign-off"))
        self.assertIn("3 things", n["text"])

    def test_work_fixed_after_an_approval_asks_for_another(self):
        so = waiting(2, covered=False, at="2026-12-14T15:40:00+00:00")
        n = self.nxt(card(session=LIVE, sections=FOUND), so)
        self.assertEqual(n["step"], "signoff")                      # not back to "fix it"

    def test_once_approved_the_visit_can_end_even_with_things_still_found(self):
        """Otherwise "fix it" would be next for ever: a course is rarely spotless in an hour."""
        n = self.nxt(card(session=LIVE, sections=FOUND), waiting(3, covered=True, at="2026-12-14T15:40:00+00:00"))
        self.assertEqual((n["step"], n["action"], n["label"]), ("wrap", "end", "End the visit"))
        self.assertIn("2 things still found", n["text"])

    def test_an_approval_from_an_earlier_visit_does_not_skip_the_fixing(self):
        n = self.nxt(card(session=LIVE, sections=FOUND), waiting(0, covered=False, at="2026-11-01T15:40:00+00:00"))
        self.assertEqual(n["step"], "fix")

    def test_a_clean_course_goes_straight_to_wrapping_up(self):
        n = self.nxt(card(session=LIVE))
        self.assertEqual((n["step"], n["action"]), ("wrap", "end"))

    def test_after_the_visit_the_summary_is_next(self):
        n = self.nxt(card(session=ENDED, questions={"open": 2, "total": 2}))
        self.assertEqual((n["step"], n["action"], n["label"]), ("wrap", "", "Open the summary"))

    def test_the_next_step_is_never_a_dead_end(self):
        """Whatever the state, next names a step that is on the path and a place to go."""
        for needs in (True, False):
            for sess in ({}, LIVE, ENDED):
                for q in (0, 3):
                    for secs in ([], FOUND):
                        for so in (None, NOTHING_WAITING, waiting(2), waiting(2, covered=True, at="2026-12-14T15:30:00+00:00")):
                            g = core.guide_from(card(needs_prep=needs, session=sess, sections=secs,
                                                     questions={"open": q, "total": q}), so)
                            n = g["next"]
                            self.assertIn(n["step"], [s["id"] for s in g["steps"]], (needs, sess, q, so))
                            self.assertTrue(n["href"].startswith("#/c/7/visit/") and n["label"] and n["text"])


BUILD = dict(LIVE, purpose="build")


def built(**over):
    b = {"has_plan": True, "total": 20, "planned": 0, "failed": 0, "to_fix": 0, "written": 0,
         "in_canvas": 0, "changed": 0}
    b.update(over)
    return b


class AVisitThatBuildsTheCourse(unittest.TestCase):
    """A visit is for one thing: making the course accessible, or building it.
    In the demo the room lost track when the two were mixed. A build visit's
    path is the steps of Build a whole course, with the instructor's approval
    before anything goes to Canvas."""

    def g(self, build, so=NOTHING_WAITING, sess=BUILD, **card_over):
        return core.guide_from(card(session=sess, **card_over), so, build)

    def test_its_steps_are_the_build_steps_and_lead_into_build(self):
        g = self.g(built())
        self.assertEqual([s["id"] for s in g["steps"]], ["setup", "outline", "write", "signoff", "canvas", "wrap"])
        hrefs = {s["id"]: s["href"] for s in g["steps"]}
        self.assertEqual(hrefs["setup"], "#/c/7/build/course/setup")
        self.assertEqual(hrefs["write"], "#/c/7/build/course/write")
        self.assertEqual(hrefs["canvas"], "#/c/7/build/course/canvas")
        self.assertEqual(hrefs["signoff"], "#/c/7/visit/signoff")
        self.assertEqual(g["purpose"], "build")

    def test_the_accessibility_findings_do_not_steer_a_build_visit(self):
        n = self.g(None, questions={"open": 9, "total": 9}, sections=FOUND, needs_prep=True)["next"]
        self.assertEqual((n["step"], n["label"]), ("setup", "Set up the course"))      # not "ask" or "get ready"

    def test_it_walks_set_up_write_approve_put_in_wrap_up(self):
        self.assertEqual(self.g(built(has_plan=False, total=0))["next"]["step"], "setup")
        n = self.g(built(planned=12, failed=1))["next"]
        self.assertEqual((n["step"], n["label"]), ("write", "Go to Write"))
        self.assertIn("13 pieces", n["text"])
        self.assertEqual(self.g(built(to_fix=2, written=18))["next"]["step"], "write")
        n = self.g(built(written=20), waiting(20))["next"]
        self.assertEqual(n["step"], "signoff")                                          # approval before Canvas
        n = self.g(built(written=20), waiting(20, covered=True, at="2026-12-14T15:30:00+00:00"))["next"]
        self.assertEqual((n["step"], n["label"]), ("canvas", "Put it in Canvas"))
        n = self.g(built(in_canvas=20))["next"]
        self.assertEqual((n["step"], n["action"]), ("wrap", "end"))

    def test_a_piece_changed_after_it_went_in_goes_back_to_canvas(self):
        n = self.g(built(in_canvas=19, changed=1))["next"]
        self.assertEqual(n["step"], "canvas")

    def test_without_the_build_tools_numbers_it_still_gives_a_path(self):
        g = self.g(None)
        self.assertEqual(g["next"]["step"], "setup")
        self.assertTrue(all(s["href"] for s in g["steps"]))

    def test_an_ordinary_visit_is_unchanged_and_an_old_session_has_no_purpose(self):
        g = core.guide_from(card(session=LIVE, questions={"open": 2, "total": 2}), NOTHING_WAITING, built())
        self.assertEqual([s["id"] for s in g["steps"]], ["ready", "ask", "fix", "signoff", "wrap"])
        self.assertEqual(g["purpose"], "")
        g = core.guide_from(card(session=dict(LIVE, purpose="fix")), NOTHING_WAITING)
        self.assertEqual(g["purpose"], "fix")
        # A build visit that has ended is an ordinary ended visit: the summary is next.
        g = core.guide_from(card(session=dict(ENDED, purpose="build")), NOTHING_WAITING, built())
        self.assertEqual(g["next"]["label"], "Open the summary")

    def test_the_session_remembers_what_it_is_for_and_can_be_switched(self):
        import shutil
        import tempfile
        from types import SimpleNamespace
        from unittest import mock
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        app = SimpleNamespace()
        with mock.patch.object(core, "vdir", lambda a, c: tmp), \
                mock.patch.object(core.score, "forecast", lambda a, c: {}):
            self.assertEqual(core.start_session(app, 7, "Avery Chen", "build")["purpose"], "build")
            self.assertEqual(core.set_purpose(app, 7, "fix")["purpose"], "fix")
            self.assertEqual(core.set_purpose(app, 7, "nonsense")["purpose"], "fix")       # ignored
            self.assertEqual(core.start_session(app, 7, "", "nonsense")["purpose"], "")
            core.end_session(app, 7)
            self.assertEqual(core.set_purpose(app, 7, "build")["purpose"], "")             # not after it ended


class WhatTheLastSendLeftOut(unittest.TestCase):
    """A piece the send leaves out on purpose (the syllabus that was kept) stays
    'written'. Counted as still waiting, the path said 'put it in' for ever while
    the Canvas screen said there was nothing to put in."""

    def state(self, items, sends, slots):
        from unittest import mock
        from courseforge.visit import routes
        st = {"plan": {"items": slots}, "items": items,
              "counts": {"written": sum(1 for i in items if i["state"] == "written"),
                         "in_canvas": sum(1 for i in items if i["state"] == "in_canvas")}}
        app = mock.Mock()
        with mock.patch("courseforge.content.buildout.status", return_value=st), \
                mock.patch("courseforge.content.unsend.sends", return_value=sends), \
                mock.patch("courseforge.content.paths.BuildDir", return_value=object()):
            return routes.build_state(app, "7")

    ITEMS = [{"key": "syllabus", "state": "written"}, {"key": "w1-page", "state": "in_canvas"}]
    SLOTS = {"syllabus": {"written_at": "2026-12-18T10:00:00+00:00"},
             "w1-page": {"written_at": "2026-12-18T10:01:00+00:00"}}

    def test_a_piece_written_before_the_last_send_and_not_sent_is_not_waiting(self):
        b = self.state(self.ITEMS, [{"id": "s1", "at": "2026-12-18T10:30:00+00:00"}], self.SLOTS)
        self.assertEqual((b["written"], b["left_out"], b["total"]), (0, 1, 1))
        g = core.guide_from(card(session=BUILD), NOTHING_WAITING, b)
        self.assertEqual(g["next"]["step"], "wrap")
        self.assertIn("1 piece was left out of Canvas by the last send", g["next"]["text"])

    def test_a_piece_written_after_the_last_send_is_still_waiting(self):
        slots = dict(self.SLOTS, syllabus={"written_at": "2026-12-18T11:00:00+00:00"})
        b = self.state(self.ITEMS, [{"id": "s1", "at": "2026-12-18T10:30:00+00:00"}], slots)
        self.assertEqual((b["written"], b["left_out"]), (1, 0))

    def test_an_undone_or_half_finished_send_does_not_count(self):
        for send in ({"id": "s1", "at": "2026-12-18T10:30:00+00:00", "undone_at": "2026-12-18T10:40:00+00:00"},
                     {"id": "s1", "at": "2026-12-18T10:30:00+00:00", "partial": True}):
            b = self.state(self.ITEMS, [send], self.SLOTS)
            self.assertEqual((b["written"], b["left_out"]), (1, 0), send)

    def test_nothing_sent_yet_changes_nothing(self):
        b = self.state(self.ITEMS, [], self.SLOTS)
        self.assertEqual((b["written"], b["left_out"], b["total"]), (1, 0, 2))


class TheStripInOtherAreas(unittest.TestCase):
    """A build visit is spent in Build. Its strip there must keep up with the work."""
    JS = (REPO / "courseforge/web/js/visit.js").read_text(encoding="utf-8")
    PY = (REPO / "courseforge/visit/routes.py").read_text(encoding="utf-8")

    def test_it_asks_the_light_path_and_looks_again_while_it_is_up(self):
        self.assertIn("'/guide?light=1'", self.JS)
        self.assertIn("setInterval(", self.JS)
        self.assertIn("document.hidden", self.JS)                       # not while the window is away
        self.assertIn("el.dataset.html !== html", self.JS)              # nothing redrawn when nothing changed

    def test_the_light_path_builds_no_report_card(self):
        at = self.PY.index('if req.flag("light"):')
        light = self.PY[at:self.PY.index("return core.guide(req.app, cid, signoff", at)]
        self.assertNotIn("core.card(", light)
        self.assertIn("core.guide_from(", light)

    def test_switching_what_an_ended_visit_is_for_is_refused_out_loud(self):
        self.assertIn('if rec.get("purpose") != want:', self.PY)
        self.assertIn("no visit is in progress", self.PY)


class LongOver(unittest.TestCase):
    """Opening a course days after its last visit must offer the next visit,
    not point back at the old summary for ever."""

    def test_a_visit_that_ended_days_ago_is_history(self):
        old = dict(LIVE, ended_at="2026-12-14T16:00:00+00:00")
        now = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)
        g = core.guide_from(card(session=old, questions={"open": 2, "total": 2}), NOTHING_WAITING, now=now)
        self.assertEqual((g["next"]["action"], g["next"]["label"]), ("start", "Start the visit"))
        self.assertEqual({s["id"]: s["state"] for s in g["steps"]}["wrap"], "todo")
        self.assertFalse(g["visit"]["live"])
        self.assertTrue(g["visit"]["ended_at"])                       # still said on the bar: "the last visit ended ..."

    def test_one_that_ended_an_hour_ago_still_leads_to_its_summary(self):
        now = datetime(2026, 12, 14, 17, 0, tzinfo=timezone.utc)
        g = core.guide_from(card(session=dict(LIVE, ended_at="2026-12-14T16:00:00+00:00")), NOTHING_WAITING, now=now)
        self.assertEqual(g["next"]["label"], "Open the summary")

    def test_a_course_not_looked_at_since_goes_to_getting_ready(self):
        old = dict(LIVE, ended_at="2026-12-14T16:00:00+00:00")
        now = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)
        g = core.guide_from(card(session=old, needs_prep=True), NOTHING_WAITING, now=now)
        self.assertEqual(g["next"]["action"], "prep")


class OddInput(unittest.TestCase):
    """The path must not fall over on a sign-off state it did not expect."""

    def test_a_malformed_sign_off_state_still_gives_a_path(self):
        for so in ({"latest": "yesterday", "waiting_total": "many"}, {"not_covered": ["x", {"count": "2"}]}, [], "x"):
            g = core.guide_from(card(session=LIVE, sections=FOUND), so)
            self.assertTrue(g["next"]["label"], so)

    def test_times_are_compared_as_moments_not_as_text(self):
        # 05:30 at -05:00 is 10:30 UTC: after a visit that started at 10:00 UTC.
        so = waiting(2, covered=True, at="2026-12-14T05:30:00-05:00")
        sess = dict(LIVE, started_at="2026-12-14T10:00:00+00:00")
        n = core.guide_from(card(session=sess, sections=FOUND), so)["next"]
        self.assertEqual(n["step"], "wrap")                 # signed during this visit


class WhatEachStepSays(unittest.TestCase):
    def steps(self, c, so=NOTHING_WAITING):
        return {s["id"]: s for s in core.guide_from(c, so)["steps"]}

    def test_before_the_course_is_looked_at_nothing_is_claimed(self):
        s = self.steps(card(needs_prep=True))
        self.assertEqual(s["ready"]["state"], "todo")
        self.assertEqual(s["ask"]["note"], "after step 1")   # not "nothing to ask"
        self.assertEqual(s["fix"]["state"], "todo")

    def test_counts_are_said_in_words(self):
        s = self.steps(card(session=LIVE, questions={"open": 1, "total": 5}, sections=FOUND), waiting(1))
        self.assertEqual(s["ready"]["state"], "done")
        self.assertEqual(s["ask"]["note"], "1 question to ask")
        self.assertEqual(s["fix"]["note"], "2 things found")
        self.assertEqual(s["signoff"]["note"], "1 thing to approve")
        self.assertEqual(s["wrap"]["state"], "todo")

    def test_done_steps_say_why(self):
        s = self.steps(card(session=ENDED, questions={"open": 0, "total": 5}),
                       waiting(2, covered=True, at="2026-12-14T15:30:00+00:00"))
        self.assertEqual((s["ask"]["state"], s["ask"]["note"]), ("done", "all answered or skipped"))
        self.assertEqual((s["fix"]["state"], s["fix"]["note"]), ("done", "nothing found to fix"))
        self.assertEqual((s["signoff"]["state"], s["signoff"]["note"]), ("done", "approved"))
        self.assertEqual(s["wrap"]["state"], "done")


class OnTheHub(unittest.TestCase):
    """Opening a course lands on its hub. The Visit card leads it and names the next step."""

    def test_the_hub_has_a_visit_card_first_with_the_next_step_as_its_button(self):
        hub_js = (REPO / "courseforge/web/js/hub.js").read_text(encoding="utf-8")
        cards = hub_js[hub_js.index("const CARDS = ["):hub_js.index("];", hub_js.index("const CARDS = ["))]
        self.assertLess(cards.index("id: 'visit'"), cards.index("id: 'a11y'"))
        hub_py = (REPO / "courseforge/hub/routes.py").read_text(encoding="utf-8")
        self.assertIn('areas["visit"] = _normalise(visit_status(app, cid))', hub_py)

    def test_the_card_says_where_the_visit_stands_and_what_is_next(self):
        from unittest import mock
        from courseforge.visit import routes
        c = card(session=LIVE, questions={"open": 2, "total": 2}, sections=FOUND)
        with mock.patch.object(core, "card", return_value=c), \
                mock.patch("courseforge.visit.safety.signoff_state", return_value=NOTHING_WAITING):
            got = routes.hub_status(object(), "7")
        self.assertIn("A visit is in progress with Avery Chen.", got["lines"][0])
        self.assertTrue(got["lines"][1].startswith("Next: Ask the instructor 2 questions"))
        self.assertEqual(got["actions"], [{"label": "Go to the questions", "href": "#/c/7/visit/ask"}])
        self.assertIn("Fix it: 2 things found", got["lines"][2])
        self.assertNotIn("Ask the instructor", got["lines"][2])        # not said twice


class OnThePage(unittest.TestCase):
    JS = (REPO / "courseforge/web/js/visit.js").read_text(encoding="utf-8")

    def test_the_path_is_on_every_visit_tab_and_holds_start_and_end(self):
        self.assertIn("paintGuide(cid, guide, guideAt);", self.JS)
        self.assertIn('data-start="fix"', self.JS)                 # the visit starts with a question
        self.assertIn('data-start="build"', self.JS)
        self.assertIn("What does the instructor need today?", self.JS)
        self.assertIn('id="vgEnd"', self.JS)
        self.assertNotIn('id="vsStart"', self.JS)                  # no second Start on the card

    def test_on_the_step_it_names_the_page_offers_the_one_after(self):
        """Being on the current step must not leave the bar with nowhere to go."""
        self.assertIn("Then: ${esc(then.label)}", self.JS)

    def test_starting_goes_to_the_first_thing_to_do(self):
        at = self.JS.index("starts.forEach(start => { start.onclick")
        self.assertIn("fresh.next.href", self.JS[at:at + 900])

    def test_the_questions_page_no_longer_sends_you_back_to_the_card(self):
        self.assertNotIn("'Open the report card'", self.JS)
        self.assertIn("Get this course ready, above, looks at it", self.JS)   # one button, on the path
        self.assertIn("'Next: see what to fix'", self.JS)

    def test_other_areas_show_the_way_back_while_a_visit_is_on(self):
        self.assertIn("document.addEventListener('studio:view'", self.JS)
        self.assertIn("Back to the visit", self.JS)

    def test_the_routes_are_there_and_read_only(self):
        from courseforge.routing import ROUTER
        from courseforge.visit import routes  # noqa: F401
        have = {(r.method, r.pattern) for r in ROUTER.routes}
        self.assertIn(("GET", "/api/visit/{cid}/guide"), have)
        self.assertIn(("GET", "/api/visit/{cid}/session"), have)


if __name__ == "__main__":
    unittest.main()
