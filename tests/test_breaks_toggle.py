"""Build a whole course: the "Follow the college's breaks" toggle (F4) and a
clearer "How it meets" with Choice (F5).

Online sections run through MSVCC on their own calendar and do not take the
college's breaks; in-person, hybrid and Choice sections do. unittest, no
network, no model call.

    python -m unittest tests.test_breaks_toggle -v
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from courseforge.content import buildout, state as statemod  # noqa: E402
from courseforge.courseops import due_dates  # noqa: E402
from tests.test_buildout import Base, Canvas  # noqa: E402
from tests.test_courseops import FakeApp, FakeContent  # noqa: E402


def continuous(test, weeks):
    """No week off, each week straight after the one before, finals last."""
    test.assertFalse([w for w in weeks if w["kind"] == "break"])
    test.assertFalse([w for w in weeks if w.get("note")], "no 'no class' notes")
    for a, b in zip(weeks, weeks[1:]):
        da, db = date.fromisoformat(a["start"]), date.fromisoformat(b["start"])
        monday = da - timedelta(days=da.weekday())
        test.assertEqual((db - monday).days, 7, f"{b['label']} does not follow {a['label']}")
    test.assertEqual([w["n"] for w in weeks], list(range(1, len(weeks) + 1)))
    test.assertEqual(weeks[-1]["kind"], "finals")


class TheDefault(unittest.TestCase):
    def test_each_way_of_meeting(self):
        self.assertFalse(buildout.default_follow_breaks("Online"))
        for how in ("In person", "Hybrid", "Choice", "", None):
            self.assertTrue(buildout.default_follow_breaks(how), how)

    def test_an_old_plan_with_no_key_follows_them(self):
        self.assertTrue(buildout.follows_breaks({"weeks": []}))
        self.assertFalse(buildout.follows_breaks({"follow_breaks": False}))


class TheToggleOnThePlan(Base):
    def test_a_new_plan_takes_the_default_from_how_it_meets(self):
        self.assertFalse(self.plan(format="Online")["follow_breaks"])
        self.build.root.joinpath("buildout", "plan.json").unlink()
        for how in ("In person", "Hybrid", "Choice", ""):
            p = self.plan(format=how)
            self.assertTrue(p["follow_breaks"], how)
            self.assertFalse(p["follow_breaks_chosen"])
            buildout.discard(self.build)

    def test_untouched_it_follows_a_change_of_how_it_meets(self):
        self.assertTrue(self.plan(format="In person", follow_breaks=True, follow_breaks_chosen=False)["follow_breaks"])
        self.assertFalse(self.plan(format="Online", follow_breaks=True, follow_breaks_chosen=False)["follow_breaks"])

    def test_a_touched_toggle_survives_a_change_of_how_it_meets(self):
        p = self.plan(format="Online", follow_breaks=True, follow_breaks_chosen=True)
        self.assertTrue(p["follow_breaks"])
        self.assertTrue(p["follow_breaks_chosen"])
        # Laid out again with another way of meeting and nothing said about breaks: kept.
        self.assertTrue(self.plan(format="Online")["follow_breaks"])
        p = self.plan(format="In person", follow_breaks=False, follow_breaks_chosen=True)
        self.assertFalse(p["follow_breaks"])
        self.assertFalse(self.plan(format="Hybrid", follow_breaks=True, follow_breaks_chosen=False)["follow_breaks"])

    def test_an_old_plan_with_no_key_behaves_as_before(self):
        on = self.plan(format="Online", follow_breaks=True, follow_breaks_chosen=True)
        old = dict(on)
        old.pop("follow_breaks")
        old.pop("follow_breaks_chosen")
        buildout.save(self.build, old)
        loaded = buildout.load(self.build)
        self.assertTrue(buildout.follows_breaks(loaded))
        self.assertEqual(buildout.modules(loaded), buildout.modules(on))
        self.assertIn("college breaks followed", buildout.term_summary(loaded))
        # Laid out again without a word about breaks: still followed, though it meets online.
        again = self.plan(format="Online")
        self.assertTrue(again["follow_breaks"])
        self.assertEqual([w["kind"] for w in again["weeks"]], [w["kind"] for w in on["weeks"]])
        self.assertIn("break", [w["kind"] for w in again["weeks"]])
        st = buildout.status(self.app, 101)
        self.assertTrue(st["follow_breaks"])


class LayoutWithBreaksOff(Base):
    def test_fall_2026_full_term(self):
        on = self.plan(format_id="f2f-full", start="", end="")
        self.assertIn("break", [w["kind"] for w in on["weeks"]])      # Thanksgiving week
        off = self.plan(format_id="f2f-full", start="", end="", follow_breaks=False)
        self.assertEqual((off["info"]["start"], off["info"]["end"]), ("2026-08-20", "2026-12-11"))
        continuous(self, off["weeks"])
        self.assertEqual(len(off["weeks"]), 17)
        self.assertEqual(off["weeks"][-1]["label"], "Dec 7 - 11")
        self.assertFalse([m for m in buildout.modules(off) if m["kind"] == "break"])
        self.assertFalse([m for m in buildout.modules(off) if "no class" in m["name"]])
        self.assertEqual(off["calendar_note"], buildout.NO_BREAKS_NOTE)

    def test_online_15_week(self):
        off = self.plan(format="Online", format_id="online-aug-15wk", start="", end="")
        self.assertFalse(off["follow_breaks"])
        continuous(self, off["weeks"])
        self.assertEqual(len(off["weeks"]), 15)
        self.assertEqual((off["weeks"][0]["start"], off["weeks"][-1]["end"]), ("2026-08-24", "2026-12-03"))

    def test_online_october_8_week(self):
        off = self.plan(format="Online", format_id="online-oct-8wk", start="", end="")
        continuous(self, off["weeks"])
        self.assertEqual(len(off["weeks"]), 8)
        self.assertEqual(off["weeks"][-1]["end"], "2026-12-10")
        self.assertTrue(any(w["start"] == "2026-11-23" and w["kind"] == "teach" for w in off["weeks"]),
                        "Thanksgiving week has class")

    def test_a_counted_number_of_weeks_is_calendar_weeks(self):
        for count in ("class", "calendar"):
            off = self.plan(start="2026-10-19", end="", weeks=8, weeks_count=count, follow_breaks=False)
            continuous(self, off["weeks"])
            self.assertEqual(len(off["weeks"]), 8)
            self.assertEqual(off["weeks"][-1]["label"], "Dec 7 - 11")

    def test_days_typed_off_are_not_used_either(self):
        off = self.plan(follow_breaks=False, days_off="2026-09-14 Field day")
        continuous(self, off["weeks"])

    def test_in_units(self):
        off = self.plan(format="Online", format_id="online-aug-15wk", start="", end="", by="units", units=5)
        units = [u for u in off["units"] if u["kind"] == "unit"]
        self.assertEqual(sum(len(u["weeks"]) for u in units), 14)
        self.assertFalse([u for u in off["units"] if u.get("note")])
        self.assertEqual(off["units"][-1]["key"], "fin")
        rows = buildout.calendar_rows(off)
        self.assertFalse([r for r in rows if r["kind"] == "break"])
        on = self.plan(format="Online", format_id="online-aug-15wk", start="", end="", by="units", units=5,
                       follow_breaks=True)
        self.assertTrue(any("No class" in (u.get("note") or "") for u in on["units"]))
        off_oct = self.plan(format="Online", format_id="online-oct-8wk", start="", end="", by="units", units=3,
                            follow_breaks=False)
        self.assertEqual(sum(len(u["weeks"]) for u in off_oct["units"] if u["kind"] == "unit"), 7)
        self.assertEqual(off_oct["units"][-1]["end"], "2026-12-10")

    def test_briefs_and_the_syllabus_schedule(self):
        off = self.plan(format="Online", format_id="online-oct-8wk", start="", end="", level="outline")
        items = buildout.planned_items(off)
        syl = buildout.brief_for(off, next(i for i in items if i["role"] == "syllabus"), items)
        self.assertIn(buildout.BREAKS_NOT_FOLLOWED, syl)
        self.assertNotIn("no class", syl.lower())
        self.assertIn("College breaks: not followed", buildout.outline_prompt(off, ""))
        on = self.plan(format="In person", format_id="f2f-full", start="", end="", level="outline", follow_breaks=True)
        self.assertNotIn(buildout.BREAKS_NOT_FOLLOWED, buildout.brief_for(on, {"key": "syllabus", "role": "syllabus"}, []))
        self.assertIn("no class", buildout._schedule(on))


class TheSummaryLine(Base):
    def test_it_says_which_it_is(self):
        off = self.plan(format="Online", format_id="online-aug-15wk", start="", end="")
        self.assertEqual(buildout.term_summary(off), "15 weeks, college breaks not followed")
        self.assertEqual(buildout.status(self.app, 101)["term_summary"], "15 weeks, college breaks not followed")
        on = self.plan(format_id="online-aug-15wk", start="", end="", follow_breaks=True)
        self.assertEqual(buildout.term_summary(on), "14 weeks and 1 week with no class, college breaks followed")
        units = self.plan(format_id="online-aug-15wk", start="", end="", follow_breaks=False, by="units", units=5)
        self.assertEqual(buildout.term_summary(units),
                         "5 units over 15 weeks, finals week included, college breaks not followed")


class FlippingAfterASend(Base):
    def gate_and_check(self):
        self.gated = None
        dry = buildout.send_plan(self.app, 101, self.canvas)
        out = buildout.send(self.app, 101, self.gate, None, client=self.canvas)
        self.assertEqual(self.gated[0], dry["fingerprint"], "the dry run and the send agree")
        return dry, out

    def test_the_dry_run_and_the_send_agree(self):
        self.plan(format_id="online-aug-15wk", start="", end="", follow_breaks=True)
        self.gate_and_check()
        st = statemod.load(self.build)
        brk = [k for k in st["buildout_modules"] if k.startswith("b")]
        self.assertEqual(len(brk), 1, "Thanksgiving week had a module")
        made = len(self.canvas.of("create_module"))
        # Flip it: the term is laid out again by the same path as a date change.
        self.plan(format_id="online-aug-15wk", start="", end="", follow_breaks=False)
        dry, _out = self.gate_and_check()
        self.assertEqual([x["key"] for x in dry["stale"] if x["action"] == "remove"], brk)
        self.assertEqual(len(self.canvas.of("create_module")) - made, 1, "only week 15 is new")
        names = [m["name"] for m in self.canvas.modules(101)]
        self.assertFalse([n for n in names if "no class" in n])
        self.assertEqual(len(names), len(set(names)), "nothing made twice")
        # Sending again changes nothing.
        again = buildout.send_plan(self.app, 101, self.canvas)
        self.assertTrue(again["nothing"])


class Choice(unittest.TestCase):
    NAMES = [
        ({"name": "202630 PSY 1513 C01 General Psychology (Choice)", "course_code": "PSY 1513 C01"}, "its name"),
        ({"name": "202630 ENG 1113 001 English Composition I", "course_code": "ENG 1113 001 (Choice)"},
         "its course code"),
        ({"name": "202630 BIO 1134 Choice 01 Biology I", "course_code": "BIO 1134"}, "its name"),
        ({"name": "202630 HIS 1163 002 World Civilization I - CHOICE", "course_code": "HIS 1163 002"}, "its name"),
        ({"name": "202710 MAT 1313 College Algebra", "course_code": "MAT 1313 CHOICE"}, "its course code"),
        ({"name": "202630 SPT 1113 01 Public Speaking (choice)", "course_code": "SPT 1113",
          "course_format": "on_campus"}, "its name"),
    ]

    def test_read_from_realistic_names(self):
        for course, said in self.NAMES:
            self.assertEqual(buildout.format_of(course), ("Choice", said), course["name"])

    def test_a_title_with_the_word_in_it_is_not_choice(self):
        self.assertEqual(buildout.format_of({"name": "202630 ECO 2113 001 Public Choice and Policy",
                                             "course_code": "ECO 2113 001"}), ("", ""))
        self.assertEqual(buildout.format_of({"name": "202630 IMT 1213 001 Game Theory (Online)"})[0], "Online")
        self.assertEqual(buildout.format_of({"name": "ECO 2113 Public Choice", "course_format": "online"}),
                         ("Online", "its Canvas settings"))

    def test_treated_as_in_person(self):
        self.assertEqual(buildout.meets_like("Choice"), "In person")
        formats = [{"id": "f2f", "start": "2026-08-20", "end": "2026-12-11", "online": False},
                   {"id": "web", "start": "2026-08-24", "end": "2026-12-03", "online": True}]
        self.assertEqual(buildout.suggest_format(formats, "2026-08-24", "Choice"), "f2f")
        self.assertEqual(buildout.suggest_format(formats, "2026-08-24", "In person"), "f2f")
        self.assertEqual(buildout.suggest_format(formats, "2026-08-24", "Online"), "web")
        self.assertTrue(buildout.default_follow_breaks("Choice"))


class ChoiceOnThePlan(Base):
    def test_the_syllabus_and_start_page_say_choice(self):
        p = self.plan(format="Choice", level="outline")
        self.assertTrue(p["follow_breaks"])
        self.assertEqual(p["info"]["format"], "Choice")
        items = buildout.planned_items(p)
        for role in ("syllabus", "start"):
            brief = buildout.brief_for(p, next(i for i in items if i["role"] == role), items)
            self.assertIn("Format: Choice", brief)
            self.assertNotIn("Format: In person", brief)


class TheHelpText(Base):
    """The help under "How it meets" names only what the code does with it."""

    def test_every_effect_is_real(self):
        self.assertEqual([k for k, _ in buildout.HOW_MEETS_EFFECTS], ["dates", "breaks", "syllabus", "outline"])
        formats = [{"id": "f2f", "start": "2026-08-20", "end": "2026-12-11", "online": False},
                   {"id": "web", "start": "2026-08-20", "end": "2026-12-11", "online": True}]
        # dates
        self.assertNotEqual(buildout.suggest_format(formats, "2026-08-20", "Online"),
                            buildout.suggest_format(formats, "2026-08-20", "In person"))
        # breaks
        self.assertNotEqual(buildout.default_follow_breaks("Online"), buildout.default_follow_breaks("In person"))
        # syllabus and Start Here, and the outline
        a = self.plan(format="Hybrid", level="outline")
        items = buildout.planned_items(a)
        for role in ("syllabus", "start"):
            self.assertIn("Format: Hybrid", buildout.brief_for(a, next(i for i in items if i["role"] == role), items))
        self.assertIn("Format: Hybrid", buildout.outline_prompt(a, ""))
        # Not anywhere else: the weekly briefs are the same whichever way it meets
        # (follow_breaks held fixed), and so is the layout.
        b = self.plan(format="Online", level="outline", follow_breaks=False, follow_breaks_chosen=True)
        a = self.plan(format="Hybrid", level="outline", follow_breaks=False, follow_breaks_chosen=True)
        items_a, items_b = buildout.planned_items(a), buildout.planned_items(b)
        self.assertEqual(items_a, items_b)
        ov = next(i for i in items_a if i["role"] == "overview")
        self.assertEqual(buildout.brief_for(a, ov, items_a), buildout.brief_for(b, ov, items_b))
        self.assertEqual(buildout.modules(a), buildout.modules(b))

    def test_the_words_match_the_effects(self):
        text = buildout.HOW_MEETS_HELP.lower()
        for word in ("term dates", "breaks", "syllabus", "start here", "outline", "choice counts as in person"):
            self.assertIn(word, text)
        for word in ("due date", "grade", "points", "module"):
            self.assertNotIn(word, text)
        st = buildout.status(self.app, 101)
        self.assertEqual(st["how_meets"], ["Online", "In person", "Hybrid", "Choice"])
        self.assertEqual(st["how_meets_help"], buildout.HOW_MEETS_HELP)
        self.assertEqual(st["breaks_default"], {"": True, "Online": False, "In person": True,
                                                "Hybrid": True, "Choice": True})


class DueDates(unittest.TestCase):
    MODULES = [{"id": i, "name": f"Week {i}", "position": i, "items": []} for i in range(1, 16)]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def app(self, name="202630 IMT 1213 001 Game Design (Online)"):
        client = FakeContent(course={"id": 101, "name": name, "course_code": "IMT 1213",
                                     "start_at": "2026-08-24T05:00:00Z"}, modules=self.MODULES)
        return FakeApp(client, self.tmp.name)

    def test_no_build_plan_takes_the_default_and_offers_the_toggle(self):
        app = self.app()
        p = due_dates.plan(app, 101)
        self.assertFalse(p["facts"]["follow_breaks"])
        self.assertFalse(p["facts"]["follow_breaks_fixed"])
        self.assertIn("not followed", p["breaks_note"])
        self.assertIn("online", p["breaks_note"])
        self.assertFalse([r for r in p["table"] if r["moved"] and "final" not in r["moved"]])
        dates = [r["due_date"] for r in p["table"]]
        self.assertIn("2026-09-07", dates, "Labor Day is not stepped off")
        self.assertTrue(any("2026-11-23" <= d <= "2026-11-27" for d in dates), "Thanksgiving week is not skipped")
        on = due_dates.plan(app, 101, {"follow_breaks": True})
        self.assertTrue(on["facts"]["follow_breaks"])
        self.assertNotIn("2026-09-07", [r["due_date"] for r in on["table"]])
        self.assertTrue(due_dates.plan(self.app("202630 ENG 1113 001 English (Choice)"), 101)["facts"]["follow_breaks"])
        self.assertTrue(due_dates.plan(self.app("Test course"), 101)["facts"]["follow_breaks"])

    def test_the_build_plan_decides(self):
        app = self.app("202630 ENG 1113 001 English (In person)")
        build = buildout.BuildDir(app.course_dir(101), 101)
        build.write_json(buildout.plan_path(build), {"weeks": [], "follow_breaks": False})
        p = due_dates.plan(app, 101, {"follow_breaks": True})        # the page cannot overrule it
        self.assertFalse(p["facts"]["follow_breaks"])
        self.assertTrue(p["facts"]["follow_breaks_fixed"])
        self.assertIn("build plan", p["breaks_note"])
        self.assertIn("2026-09-07", [r["due_date"] for r in p["table"]])
        # An old plan with no key follows them, as before.
        build.write_json(buildout.plan_path(build), {"weeks": []})
        p = due_dates.plan(app, 101)
        self.assertTrue(p["facts"]["follow_breaks"])
        self.assertNotIn("2026-09-07", [r["due_date"] for r in p["table"]])



# ======================================================= review fixes
class Finals(Base):
    """The final exam and the final study guide follow finals week wherever
    the term puts it, and a module of the tool's own is never left doubling a week."""
    TOPICS = "\n".join(f"Topic {i}" for i in range(1, 20))

    def setUp(self):
        super().setUp()
        self.canvas = self.app.content = Canvas()

    def lay(self, follow):
        self.plan(format_id="f2f-full", start="", end="", level="full", follow_breaks=follow, topics=self.TOPICS)
        self.write()

    def send(self):
        self.gated = None
        dry = buildout.send_plan(self.app, 101, self.canvas)
        buildout.send(self.app, 101, self.gate, None, client=self.canvas)
        self.assertEqual(self.gated[0], dry["fingerprint"])
        return dry

    def module(self, starts):
        return [m for m in self.canvas.modules(101, include_items=True) if m["name"].startswith(starts)]

    def held(self, m):
        return {(i["type"], str(i.get("page_url") or i.get("content_id"))) for i in m["items"]}

    def test_flipping_breaks_moves_the_final_with_finals_week(self):
        self.lay(True)
        self.send()
        final_id = statemod.load(self.build)["quizzes"]["w16-quiz"]
        self.lay(False)
        plan = buildout.load(self.build)
        self.assertNotEqual((plan["items"].get("w16-quiz") or {}).get("draft_id"),
                            plan["items"]["w17-quiz"]["draft_id"])
        dry = self.send()
        self.assertEqual(sorted(mv["title"] for mv in dry["moves"]), ["Final Exam", "Final Exam Study Guide"])
        self.assertIn("move 2 items", dry["sentence"])
        st = statemod.load(self.build)
        self.assertEqual(st["quizzes"]["w17-quiz"], final_id)
        self.assertNotEqual(st["quizzes"]["w16-quiz"], final_id, "week 16 gets its own quiz")
        row = next(r for r in dry["rows"] if r["key"] == "w16-quiz")
        self.assertEqual(row["action"], "create")
        self.assertTrue(row["title"].startswith("Week 16 Quiz"))
        w16, = self.module("Week 16 (")
        w17, = self.module("Week 17 (")
        self.assertNotIn(("Quiz", str(final_id)), self.held(w16))
        self.assertNotIn(("Page", "final-exam-study-guide"), self.held(w16))
        self.assertIn(("Quiz", str(final_id)), self.held(w17))
        self.assertIn(("Page", "final-exam-study-guide"), self.held(w17))
        sent = buildout.load(self.build)["sent"]
        self.assertNotEqual(sent.get("w16-quiz", {}).get("hash"), sent["w17-quiz"]["hash"])

    def test_a_move_is_written_down_and_the_take_back_says_it_stays(self):
        """Every change is recorded. Taking a send back deletes what it made and
        moves nothing, so it must say the moved items stay where they are."""
        from courseforge.content import unsend
        self.lay(True)
        self.send()
        self.lay(False)
        self.send()
        entry = unsend.sends(self.build)[-1]
        self.assertEqual(sorted(m["title"] for m in entry["moved"]), ["Final Exam", "Final Exam Study Guide"])
        self.assertTrue(all(m["from"] and m["to"] and m["from"] != m["to"] for m in entry["moved"]))
        first = unsend.sends(self.build)[0]
        self.assertNotIn("moved", first)                      # nothing moved the first time
        plan = unsend.unsend_plan(self.app, 101, entry["id"], self.canvas)
        self.assertIn("2 items it moved to another module stay where they are now", plan["sentence"])
        self.assertIn("'Final Exam' (was in 'Week 16", plan["sentence"])

    def test_on_off_on_leaves_no_week_doubled_and_names_what_is_left(self):
        self.lay(True)
        self.send()
        final_id = statemod.load(self.build)["quizzes"]["w16-quiz"]
        self.lay(False)
        self.send()
        self.lay(True)
        dry = self.send()
        left = [x for x in dry["stale"] if x["action"] == "left"]
        self.assertEqual([x["key"] for x in left], ["w17"])
        self.assertIn("Week 17 (Dec 7 - 11)", dry["sentence"])
        self.assertIn("still holds 2 items", dry["sentence"])
        self.assertEqual(statemod.load(self.build)["quizzes"]["w16-quiz"], final_id)
        w16, = self.module("Week 16 (")
        self.assertIn(("Quiz", str(final_id)), self.held(w16))
        w17, = self.module("Week 17 (")
        self.assertNotIn(("Quiz", str(final_id)), self.held(w17))
        self.assertNotIn(("Page", "final-exam-study-guide"), self.held(w17))
        self.assertEqual(len(self.held(w17)), 2)                     # its own two pages, named above
        holders = [m for m in self.canvas.modules(101, include_items=True) if ("Quiz", str(final_id)) in self.held(m)]
        self.assertEqual(len(holders), 1, "the final is in one module")

    def test_an_emptied_module_of_ours_is_removed(self):
        # Skeleton: finals week's module is empty but for nothing; a stale
        # module that only held moved items is removed after the move.
        self.plan(format_id="online-aug-15wk", start="", end="", level="outline", follow_breaks=True,
                  topics=self.TOPICS)
        self.write()
        self.send()
        self.plan(format_id="online-aug-15wk", start="", end="", level="outline", follow_breaks=False,
                  topics=self.TOPICS)
        self.write()
        dry = self.send()
        self.assertFalse([x for x in dry["stale"] if x["action"] == "left"])
        names = [m["name"] for m in self.canvas.modules(101)]
        self.assertFalse([n for n in names if "no class" in n])


class ChoiceLabelsOnly(unittest.TestCase):
    def test_a_title_that_starts_with_choice_is_not_choice(self):
        for course in ({"name": "202630 PSY 2513 Choice Theory and Counseling", "course_format": "online"},
                       {"name": "202630 PSY 2513 Choice Theory and Counseling"},
                       {"name": "202630 ECO 2113 C01 Choice Architecture"},
                       {"name": "202630 PSY 1513 - Choice Theory"},
                       {"name": "Marketing", "course_code": "MKT 2213 01 - Consumer Choice", "course_format": "online"},
                       {"name": "Marketing", "course_code": "MKT 2213 01 - Consumer Choice"},
                       {"name": "202630 ENG 1113 001 Composition (Choice Theory)"}):
            self.assertNotEqual(buildout.format_of(course)[0], "Choice", course)
        self.assertEqual(buildout.format_of({"name": "202630 PSY 2513 Choice Theory and Counseling",
                                             "course_format": "online"}), ("Online", "its Canvas settings"))

    def test_a_name_guess_never_overrides_the_canvas_setting(self):
        self.assertEqual(buildout.format_of({"name": "202630 HIS 1163 002 World Civ I - Choice",
                                             "course_format": "online"}), ("Online", "its Canvas settings"))
        self.assertEqual(buildout.format_of({"name": "202630 ENG 1113 001 Choice"}), ("Choice", "its name"))


class TermFollowsHowItMeets(Base):
    def test_the_page_gets_a_suggestion_for_each_way_of_meeting(self):
        from types import SimpleNamespace
        from courseforge.content import buildout_routes
        req = SimpleNamespace(app=self.app, params={"cid": "101"}, flag=lambda k: False)
        out = buildout_routes.get_state(req)
        by = out["format_suggested_by"]
        self.assertEqual(set(by), {"", "Online", "In person", "Hybrid", "Choice"})
        self.assertEqual(by["Choice"], by["In person"])
        self.assertTrue(by["Online"] and by["In person"])
        self.assertNotEqual(by["Online"], by["In person"])
        js = (Path(__file__).resolve().parents[1] / "courseforge" / "web" / "js" / "buildout.js").read_text(encoding="utf-8")
        self.assertIn("format_suggested_by", js)
        self.assertIn("termAuto", js)
        self.assertIn("These dates were kept", js)


class DueDatesFinalsAndFormats(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def app(self, start, weeks, name="202630 IMT 1213 001 Game Design (Online)", extra=None):
        mods = [{"id": i, "name": f"Week {i}", "position": i, "items": []} for i in range(1, weeks + 1)]
        mods += extra or []
        client = FakeContent(course={"id": 101, "name": name, "course_code": "IMT 1213",
                                     "start_at": start + "T05:00:00Z"}, modules=mods)
        return FakeApp(client, self.tmp.name)

    def test_the_final_is_due_on_the_formats_last_day(self):
        for start, weeks, end in (("2026-08-24", 8, "2026-10-15"), ("2026-08-24", 15, "2026-12-03"),
                                  ("2026-10-19", 8, "2026-12-10")):
            p = due_dates.plan(self.app(start, weeks), 101)
            self.assertEqual(p["facts"]["finals_end"], end, (start, weeks))
            self.assertIn("format in the academic calendar", p["facts"]["sources"]["finals_end"])
            self.assertEqual(p["table"][-1]["due_date"], end)

    def test_the_build_plan_wins_and_the_full_term_is_the_last_resort(self):
        app = self.app("2026-08-24", 8)
        build = buildout.BuildDir(app.course_dir(101), 101)
        build.write_json(buildout.plan_path(build), {"weeks": [], "follow_breaks": False,
                                                    "info": {"start": "2026-08-24", "end": "2026-10-16"}})
        f = due_dates.plan(app, 101)["facts"]
        self.assertEqual(f["finals_end"], "2026-10-16")
        self.assertIn("build plan", f["sources"]["finals_end"])
        other = self.app("2026-08-26", 15, name="Test course")          # no format starts that day
        f = due_dates.plan(other, 101)["facts"]
        self.assertEqual(f["finals_end"], "2026-12-11")
        self.assertIn("full term", f["sources"]["finals_end"])

    def test_the_finals_week_module_is_the_last_week(self):
        final = {"id": 99, "name": "Finals Week (Dec 7 - 11)", "position": 99,
                 "items": [{"type": "Quiz", "content_id": 500, "title": "Final Exam"}]}
        app = self.app("2026-08-20", 15, name="202630 ENG 1113 001 English (In person)", extra=[final])
        app.content.state["quizzes"] = [{"id": 500, "title": "Final Exam", "due_at": None}]
        p = due_dates.plan(app, 101)
        self.assertEqual(p["facts"]["weeks"], 16)
        row = next(r for r in p["rows"] if r["module"].startswith("Finals Week"))
        self.assertEqual(row["week"], 16)
        self.assertEqual(row["due_local"][:10], p["facts"]["finals_end"])
        self.assertEqual([x["id"] for x in row["items"]], ["500"])
        week15 = next(r for r in p["rows"] if r["week"] == 15)
        self.assertNotEqual(week15["due_local"][:10], p["facts"]["finals_end"])

if __name__ == "__main__":
    unittest.main()
