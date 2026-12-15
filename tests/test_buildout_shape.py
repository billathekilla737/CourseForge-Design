"""Build a whole course: the shape of the term. Picking the term the course is
in from the college calendar, the two ways of counting a number of weeks, and
courses organised by units instead of weeks.

unittest, no network, no model call.

    python -m unittest tests.test_buildout_shape -v
"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from courseforge.content import buildout, existing  # noqa: E402
from courseforge.courseops import calendar as termcal  # noqa: E402
from tests.test_buildout import Base  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
THANKSGIVING = {date(2026, 11, d): "Thanksgiving" for d in range(23, 28)}


class TheCalendarFile(unittest.TestCase):
    def test_lookup_and_the_old_readers_still_work(self):
        hit = termcal.lookup("2026-08-24")
        self.assertEqual(hit["term"], "Fall 2026")
        self.assertEqual(hit["finals_end"], "2026-12-11")
        self.assertIn("2026-11-23..2026-11-27", hit["breaks"])
        self.assertEqual(len(termcal.expand_breaks(hit["breaks"])), 1 + 2 + 5)
        self.assertIn("Spring 2027", termcal.read_table())
        self.assertEqual(termcal.lookup("2027-01-11")["finals_end"], "2027-05-07")

    def test_fall_2026_formats_are_the_dates_the_file_states(self):
        got = {f["id"]: (f["start"], f["end"], f["online"]) for f in termcal.formats("Fall 2026")}
        self.assertEqual(got["f2f-full"], ("2026-08-20", "2026-12-11", False))
        self.assertEqual(got["f2f-8wk-1"], ("2026-08-20", "2026-10-09", False))
        self.assertEqual(got["f2f-8wk-2"], ("2026-10-14", "2026-12-11", False))
        self.assertEqual(got["f2f-13wk"], ("2026-09-08", "2026-12-11", False))
        self.assertEqual(got["online-aug-15wk"], ("2026-08-24", "2026-12-03", True))   # classes end, not grades due
        self.assertEqual(got["online-oct-8wk"], ("2026-10-19", "2026-12-10", True))
        self.assertEqual(got["online-nov-4wk"], ("2026-11-16", "2026-12-10", True))
        self.assertEqual(len(got), 12)
        self.assertEqual(termcal.formats("2026-10-19"), termcal.formats("Fall 2026"))   # by a date in it
        self.assertEqual(termcal.format_by_id("online-oct-8wk")["term"], "Fall 2026")

    def test_terms_with_no_formats_have_none_made_up(self):
        self.assertEqual(termcal.formats("Spring 2027"), [])
        self.assertEqual(termcal.formats("Summer 2027"), [])
        self.assertEqual(termcal.formats("2029-09-01"), [])
        self.assertEqual(termcal.formats("not a date"), [])
        self.assertIsNone(termcal.format_by_id("nope"))


class PickingTheTerm(Base):
    def test_picking_a_format_fills_the_first_and_last_day(self):
        plan = self.plan(start=None, end=None, format_id="online-oct-8wk")
        self.assertEqual((plan["info"]["start"], plan["info"]["end"]), ("2026-10-19", "2026-12-10"))
        self.assertEqual(plan["info"]["format_id"], "online-oct-8wk")
        self.assertEqual(plan["info"]["format_label"], "October 8-week, online")
        self.assertEqual(plan["weeks"][-1]["label"], "Dec 7 - 10")
        thanks = [w for w in plan["weeks"] if w["kind"] == "break"]
        self.assertEqual([w["label"] for w in thanks], ["Nov 23 - 27"])
        self.assertEqual(len(plan["weeks"]), 8)                     # 8 calendar weeks, Thanksgiving inside

    def test_dates_typed_over_the_format_win_and_the_format_is_let_go(self):
        plan = self.plan(start="2026-10-21", end="2026-12-11", format_id="online-oct-8wk")
        self.assertEqual(plan["info"]["start"], "2026-10-21")
        self.assertEqual(plan["info"]["format_id"], "")

    def test_a_term_with_no_formats_falls_back_to_typing(self):
        self.assertEqual(buildout.term_formats("2027-01-11"), [])
        plan = self.plan(start="2027-01-11", end="2027-05-07")
        self.assertEqual(plan["info"]["format_id"], "")
        self.assertEqual(plan["info"]["end"], "2027-05-07")
        self.assertEqual(buildout.suggest_format(buildout.term_formats(None), "2027-01-11", "Online"), "")

    def test_the_form_pre_picks_by_how_it_meets_and_the_nearest_start(self):
        every = buildout.term_formats(None)
        # Canvas's start is often the day access opens, a few days early.
        self.assertEqual(buildout.suggest_format(every, "2026-10-12", "Online"), "online-oct-8wk")
        self.assertEqual(buildout.suggest_format(every, "2026-10-12", "In person"), "f2f-8wk-2")
        self.assertEqual(buildout.suggest_format(every, "2026-08-17", "Online"), "online-aug-15wk")   # the longest
        self.assertEqual(buildout.suggest_format(every, "2026-08-17", "Hybrid"), "f2f-full")
        self.assertEqual(buildout.suggest_format(every, "", "Online"), "")

    def test_the_page_gets_the_formats_and_a_suggestion(self):
        st = buildout.status(self.app, 101)
        self.assertTrue(any(f["id"] == "f2f-8wk-2" for f in st["formats"]))
        routes = (REPO / "courseforge/content/buildout_routes.py").read_text(encoding="utf-8")
        self.assertIn('out["format_suggested"] = buildout.suggest_format(', routes)


class CountingWeeks(Base):
    """The two October terms: the face-to-face 2nd 8-week counts weeks with
    class (8, Thanksgiving week on top: Oct 14 to Dec 11); the online October
    8-week counts weeks on the calendar (8, Thanksgiving included: Oct 19 to
    the week of Dec 10)."""

    def test_face_to_face_2nd_8_week_counts_weeks_with_class(self):
        plan = self.plan(start="2026-10-14", end=None, weeks=8, weeks_count="class")
        self.assertEqual(plan["info"]["end"], "2026-12-11")
        self.assertEqual(len(buildout.teaching_weeks(plan)), 8)
        self.assertEqual(sum(w["kind"] == "break" for w in plan["weeks"]), 1)
        self.assertEqual(plan["weeks_count"], "class")
        # Counted on the calendar, the same 8 would stop a week short.
        short = self.plan(start="2026-10-14", end=None, weeks=8, weeks_count="calendar")
        self.assertEqual(short["info"]["end"], "2026-12-04")

    def test_online_october_8_week_counts_weeks_on_the_calendar(self):
        plan = self.plan(start="2026-10-19", end=None, weeks=8, weeks_count="calendar")
        self.assertEqual(len(plan["weeks"]), 8)
        self.assertEqual(plan["weeks"][-1]["label"], "Dec 7 - 11")      # the week holding Thu Dec 10
        self.assertEqual(len(buildout.teaching_weeks(plan)), 7)
        self.assertEqual(plan["weeks_count"], "calendar")
        # Counted as weeks with class, the same 8 would run a week past the term.
        long = self.plan(start="2026-10-19", end=None, weeks=8, weeks_count="class")
        self.assertEqual(long["info"]["end"], "2026-12-18")

    def test_term_weeks_counts_both_ways(self):
        cal = buildout.term_weeks(date(2026, 10, 19), count=8, breaks=THANKSGIVING, count_calendar=True)
        self.assertEqual((len(cal), cal[-1]["end"]), (8, "2026-12-11"))
        cls = buildout.term_weeks(date(2026, 10, 14), count=8, breaks=THANKSGIVING)
        self.assertEqual((len(cls), cls[-1]["end"]), (9, "2026-12-11"))


class ByUnits(Base):
    FORM = {**Base.FORM, "by": "units", "units": 6}

    def test_units_spread_evenly_with_the_extra_to_the_later_ones(self):
        plan = self.plan()
        units = [u for u in plan["units"] if u["kind"] == "unit"]
        # 14 weeks with class, finals week aside: 2, 2, 2, 2, 3, 3.
        self.assertEqual([len(u["weeks"]) for u in units], [2, 2, 2, 2, 3, 3])
        self.assertEqual(plan["units"][-1]["kind"], "finals")
        self.assertEqual(plan["units"][-1]["key"], "fin")
        self.assertEqual(units[1]["label"], "Sep 7 - 18")
        self.assertIn("No class Mon Sep 7", units[1]["note"])

    def test_units_by_a_given_list_and_blanks_take_what_is_left(self):
        plan = self.plan(unit_weeks=[3, 3, 3, 2, 2, 1])
        self.assertEqual([len(u["weeks"]) for u in plan["units"] if u["kind"] == "unit"], [3, 3, 3, 2, 2, 1])
        self.assertEqual(plan["unit_weeks_given"], [3, 3, 3, 2, 2, 1])
        plan = self.plan(unit_weeks=[4, None, None, None, None, None])
        self.assertEqual([len(u["weeks"]) for u in plan["units"] if u["kind"] == "unit"], [4, 2, 2, 2, 2, 2])
        with self.assertRaises(ValueError) as ctx:
            self.plan(unit_weeks=[3, 3, 3, 3, 3, 3])
        self.assertIn("add up to 18 weeks, but the term has 14", str(ctx.exception))
        for bad in ({"units": 0}, {"units": 40}, {"units": "some"}, {"unit_weeks": ["x"]}):
            with self.assertRaises(ValueError):
                self.plan(**bad)

    def test_a_break_inside_a_unit_is_noted_and_one_between_units_keeps_its_module(self):
        # Unit 4 ends Nov 20 and unit 5 starts Nov 30: Thanksgiving falls between them.
        plan = self.plan(units=5, unit_weeks=[3, 3, 3, 4, 1])
        names = [m["name"] for m in buildout.modules(plan)]
        self.assertEqual(names[4:], ["Unit 4 (Oct 26 - Nov 20)", "Campus break (Nov 23 - 27): no class",
                                     "Unit 5 (Nov 30 - Dec 4)", "Finals Week (Dec 7 - 11)"])
        self.assertNotIn("No class Nov 23", plan["units"][3]["note"] + plan["units"][4]["note"])
        # Spread evenly over 5 units (2, 3, 3, 3, 3): Thanksgiving falls inside unit 5.
        plan = self.plan(units=5, unit_weeks=None)
        u5 = plan["units"][4]
        self.assertEqual(u5["label"], "Nov 9 - Dec 4")
        self.assertIn("No class Nov 23 - 27 (Campus break).", u5["note"])
        names = [m["name"] for m in buildout.modules(plan)]
        self.assertFalse(any("no class" in n for n in names))
        self.assertEqual(names, ["Start Here", "Unit 1 (Aug 24 - Sep 4)", "Unit 2 (Sep 7 - 25)",
                                 "Unit 3 (Sep 28 - Oct 16)", "Unit 4 (Oct 19 - Nov 6)", "Unit 5 (Nov 9 - Dec 4)",
                                 "Finals Week (Dec 7 - 11)"])

    def test_module_names_piece_titles_and_keys_say_unit(self):
        plan = self.plan(level="full", units=5, unit_weeks=None, topics="Cells\nGenes\nEvolution\nEcology\nBodies")
        mods = buildout.modules(plan)
        self.assertEqual(mods[2]["name"], "Unit 2 (Sep 7 - 25): Genes")
        self.assertEqual(mods[2]["key"], "u02")
        items = buildout.planned_items(plan)
        by = {it["key"]: it for it in items}
        self.assertEqual(by["u02-lesson"]["title"], "Unit 2 Lesson: Genes")
        self.assertEqual(by["u02-quiz"]["title"], "Unit 2 Quiz: Genes")
        self.assertEqual(by["u02-overview"]["title"], "Unit 2 Overview: Genes")
        self.assertEqual((by["u02-quiz"]["week"], by["u02-quiz"]["unit"], by["u02-quiz"]["module"]), (2, 2, "u02"))
        self.assertIn("u02-discussion", by)                          # every unit, not every other
        self.assertEqual(by["fin-quiz"]["title"], "Final Exam")
        self.assertNotIn("fin-assignment", by)
        self.assertIn("u-guide-final", by)
        self.assertFalse(any(k.startswith("w") for k in by))
        titles = [it["title"] for it in items]
        self.assertEqual(len(titles), len(set(titles)))

    def test_first_units_built_counts_units(self):
        plan = self.plan(level="starter", options={"built_weeks": 2})
        keys = [it["key"] for it in buildout.planned_items(plan)]
        self.assertIn("u02-lesson", keys)
        self.assertNotIn("u03-lesson", keys)
        self.assertIn("u03-overview", keys)
        st = buildout.status(self.app, 101)
        self.assertEqual(st["level_units"]["starter"]["label"], "First units built")
        self.assertEqual((st["by"], st["slot_word"]), ("units", "Unit"))

    def test_finals_week_is_not_counted_as_a_unit(self):
        # Six units with six topics typed: the one left without is finals week, not "unit 7".
        self.plan(level="full", topics="\n".join(f"T{n}" for n in range(1, 7)))
        with self.assertRaises(ValueError) as ctx:
            self.write()
        self.assertIn("Give finals week a topic first", str(ctx.exception))
        self.assertNotIn("unit 7", str(ctx.exception))
        self.assertEqual(buildout.status(self.app, 101)["missing_names"], "finals week")
        # First units built, the box at 3 and only 2 units: finals is not built as if it were unit 3.
        plan = self.plan(level="starter", units=2, unit_weeks=None, options={"built_weeks": 3}, topics="")
        keys = {it["key"] for it in buildout.planned_items(plan)}
        self.assertIn("u02-lesson", keys)
        self.assertIn("fin-overview", keys)
        self.assertFalse({"fin-lesson", "fin-quiz"} & keys)

    def test_a_lesson_page_for_each_week_of_the_unit(self):
        plan = self.plan(level="full", units=5, unit_weeks=None, lesson_each_week=True, topics="Cells\nGenes")
        keys = [it["key"] for it in buildout.planned_items(plan)]
        self.assertEqual([k for k in keys if k.startswith("u02-lesson")], ["u02-lesson-1", "u02-lesson-2", "u02-lesson-3"])
        self.assertNotIn("u02-lesson", keys)
        by = {it["key"]: it for it in buildout.planned_items(plan)}
        self.assertEqual(by["u02-lesson-2"]["title"], "Unit 2, Week 2 Lesson: Genes")
        buildout.apply_outline(plan, {"units": [{"n": 2, "topic": "x", "lessons": ["DNA", "Inheritance", "Mutation"]}]})
        by = {it["key"]: it for it in buildout.planned_items(plan)}
        self.assertEqual(by["u02-lesson-3"]["title"], "Unit 2, Week 3 Lesson: Mutation")
        brief = buildout.brief_for(plan, by["u02-lesson-2"], buildout.planned_items(plan))
        self.assertIn("This is lesson page 2 of 3 in the unit", brief)

    def test_writing_records_the_unit_and_the_quiz_reads_every_lesson_page(self):
        self.plan(level="starter", options={"built_weeks": 1}, lesson_each_week=True, topics="Cells")
        self.write(keys=["u01-lesson-1", "u01-lesson-2", "u01-quiz"])
        drafts = {d["buildout"]["key"]: d["buildout"] for d in self.build.drafts()}
        self.assertEqual(drafts["u01-quiz"], {"key": "u01-quiz", "week": 1, "role": "quiz", "unit": 1})
        quiz = next(c for c in self.calls if c["kind"] == "quiz")
        self.assertIn("THE UNIT'S LESSON PAGES", quiz["source"])
        self.assertIn("Unit 1", quiz["brief"])
        self.assertIn("By the end of the unit students can:", quiz["brief"])
        self.assertEqual(quiz["module"], "Unit 1 (Aug 24 - Sep 4): Cells")

    def test_the_outline_prompt_plans_units_and_says_how_long_each_is(self):
        plan = self.plan(level="outline", topics="Cells")
        prompt = buildout.outline_prompt(plan, "")
        self.assertIn("UNITS TO PLAN:", prompt)
        self.assertNotIn("WEEKS TO PLAN", prompt)
        self.assertIn("- Unit 1: Aug 24 - Sep 4, 2 weeks with class.", prompt)
        self.assertIn('FIXED topic: "Cells"', prompt)
        self.assertIn("Finals week (answer it as unit 7)", prompt)
        answer = SimpleNamespace(data={"units": [{"n": u["n"], "topic": f"T{u['n']}"} for u in plan["units"]],
                                       "notes": ""}, text="")
        with mock.patch("courseforge.content.buildout.llm.run", return_value=answer) as run:
            buildout.outline(self.app, 101)
        self.assertIs(run.call_args.kwargs["system"], buildout.UNIT_OUTLINE_SYSTEM)
        self.assertIn("unit by unit", buildout.UNIT_OUTLINE_SYSTEM)
        plan = buildout.load(self.build)
        self.assertEqual(plan["units"][0]["topic"], "Cells")            # typed: kept
        self.assertEqual(plan["units"][1]["topic"], "T2")
        self.assertEqual(buildout.missing_topics(plan), [])

    def test_the_syllabus_schedule_has_one_row_per_unit_and_what_is_due(self):
        plan = self.plan(level="starter", options={"built_weeks": 1}, topics="Cells\nGenes")
        items = buildout.planned_items(plan)
        brief = buildout.brief_for(plan, items[0], items)
        self.assertIn("one row per unit", brief)
        self.assertIn("- Unit 1 (Aug 24 - Sep 4, 2 weeks): Cells Graded work: Unit 1 Discussion: Cells; "
                      "Unit 1 Assignment: Cells; Unit 1 Quiz: Cells.", brief)
        self.assertIn("- Unit 2 (Sep 7 - 18, 2 weeks): Genes No class Mon Sep 7", brief)
        self.assertIn("- Unit 6 (Nov 9 - Dec 4, 3 weeks): [topic to be set] No class Nov 23 - 27 (Campus break).", brief)
        self.assertIn("- Finals week (Dec 7 - 11)", brief)
        self.assertNotIn("- Week ", brief)
        start = next(it for it in items if it["key"] == "start-here")
        self.assertIn("one module a unit", buildout.brief_for(plan, start, items))

    def test_switching_between_weeks_and_units_keeps_both_and_shares_no_key(self):
        self.plan(by="weeks", level="starter", topics="Variables")
        self.write(keys=["w01-lesson"])
        plan = self.plan(topics="Cells")
        self.assertEqual(plan["by"], "units")
        keys = {it["key"] for it in buildout.planned_items(plan)}
        self.assertFalse(any(k.startswith("w0") for k in keys))
        self.assertIn("w01-lesson", plan["items"])                     # still recorded, not planned
        self.assertEqual(len(self.build.drafts()), 1)                  # the draft is kept
        back = self.plan(by="weeks", level="starter", topics="")
        self.assertEqual(buildout.teaching_weeks(back)[0]["topic"], "Variables")
        self.assertIn("w01-lesson", {it["key"] for it in buildout.planned_items(back)})
        again = self.plan(topics="")
        self.assertEqual(again["units"][0]["topic"], "Cells")          # each layout keeps its own topics

    def test_a_course_by_weeks_still_plans_exactly_what_it_did(self):
        plan = self.plan(by="weeks", level="full")
        self.assertEqual(plan["by"], "weeks")
        self.assertFalse(buildout.by_units(plan))
        keys = [it["key"] for it in buildout.planned_items(plan)]
        self.assertIn("w01-discussion", keys)
        self.assertNotIn("w02-discussion", keys)
        self.assertIn("guide-final", keys)
        self.assertEqual(buildout.modules(plan)[1]["name"], "Week 1 (Aug 24 - 28)")
        self.assertIn("WEEKS TO PLAN:", buildout.outline_prompt(plan, ""))


class FinalsAndTheTermFromReview(Base):
    """Fixes from a review that ran the real functions: finals week decided on
    the calendar, the pre-picked format, a format's end, a typed number of
    weeks over a typed end, and finals never counted as a unit."""

    def test_a_term_of_eight_calendar_weeks_has_a_finals_week(self):
        # Online October 8-week: 7 weeks with class plus Thanksgiving week.
        plan = self.plan(start=None, end=None, format_id="online-oct-8wk", level="full")
        self.assertEqual(plan["weeks"][-1]["kind"], "finals")
        last = buildout.teaching_weeks(plan)[-1]["n"]
        by = {it["key"]: it for it in buildout.planned_items(plan)}
        self.assertEqual(by[f"w{last:02d}-quiz"]["title"], "Final Exam")
        units = self.plan(start=None, end=None, format_id="online-oct-8wk", level="full", by="units", units=3)
        self.assertEqual(units["units"][-1]["key"], "fin")
        self.assertEqual({it["key"]: it for it in buildout.planned_items(units)}["fin-quiz"]["title"], "Final Exam")
        # Every Fall 2026 format: 8 calendar weeks or more have finals, the 4-week ones do not.
        with_finals = set()
        for f in termcal.formats("Fall 2026"):
            p = self.plan(start=None, end=None, format_id=f["id"], by="weeks")
            if p["weeks"][-1]["kind"] == "finals":
                with_finals.add(f["id"])
        self.assertEqual(with_finals, {"f2f-full", "f2f-8wk-1", "f2f-13wk", "f2f-8wk-2", "online-aug-15wk",
                                       "online-aug-8wk", "online-sep-13wk", "online-oct-8wk"})

    def test_a_format_is_suggested_only_when_it_starts_near_the_course(self):
        every = buildout.term_formats(None)
        # A Spring course opening Dec 28 is not the November 4-week.
        self.assertEqual(buildout.suggest_format(every, "2026-12-28", "Online"), "")
        # A Canvas start of Jul 31 is the Fall term opening three weeks later.
        self.assertEqual(buildout.suggest_format(every, "2026-07-31", "In person"), "f2f-full")
        self.assertEqual(buildout.suggest_format(every, "2026-07-31", "Online"), "online-aug-15wk")
        self.assertEqual(buildout.suggest_format(every, "2026-06-01", "Online"), "")

    def test_a_format_lends_its_end_only_to_its_own_start(self):
        plan = self.plan(start="2026-10-14", end=None, format_id="f2f-8wk-1")
        self.assertEqual((plan["info"]["start"], plan["info"]["end"]), ("2026-10-14", "2026-12-11"))
        self.assertEqual(plan["info"]["format_id"], "")
        other = self.plan(start="2027-01-11", end=None, format_id="online-oct-8wk")   # another term's format
        self.assertEqual(other["info"]["end"], "2027-05-07")

    def test_a_typed_number_of_weeks_over_a_typed_end_says_which_was_used(self):
        plan = self.plan(start="2026-08-24", end="2026-10-09", weeks="4")
        self.assertEqual(plan["info"]["end"], "2026-09-18")
        self.assertIn("The number of weeks was used", plan["term_note"])
        self.assertIn("Sep 18", plan["term_note"])
        self.assertIn("Oct 9", plan["term_note"])
        self.assertEqual(buildout.status(self.app, 101)["term_note"], plan["term_note"])
        self.assertEqual(self.plan(start="2026-08-24", end="2026-09-18", weeks="4")["term_note"], "")
        self.assertEqual(self.plan(start="2026-08-24", end="2026-10-09")["term_note"], "")
        js = (REPO / "courseforge/web/js/buildout.js").read_text(encoding="utf-8")
        self.assertIn("${st.term_note ? `<div class=\"callout\">${esc(st.term_note)}</div>` : ''}", js)
        self.assertIn("if ($('#boWeeks').value) $('#boEnd').value = '';", js)


class UnitsOnExistingModules(Base):
    FORM = {**Base.FORM, "by": "units", "units": 5, "mode": "build_on"}

    def placed(self, names):
        record = {"modules": [{"id": i + 1, "name": n, "items": []} for i, n in enumerate(names)], "items": {}}
        got = existing.map_modules(self.plan(), record)
        return ({n: m["name"] for n, m in got["weeks"].items()}, (got["start"] or {}).get("name"),
                [m["name"] for m in got["left"]])

    def test_unit_module_and_chapter_numbers_map_to_units(self):
        weeks, start, left = self.placed(["Start Here", "Unit 1: Cells", "Module 2", "Chapter 3: Evolution"])
        self.assertEqual(weeks, {1: "Unit 1: Cells", 2: "Module 2", 3: "Chapter 3: Evolution"})
        self.assertEqual((start, left), ("Start Here", []))

    def test_a_week_reference_maps_to_the_unit_holding_that_week(self):
        # 14 weeks with class in 5 units (2, 3, 3, 3, 3): weeks 4-6 are unit 2, week 13 is unit 5.
        weeks, start, _left = self.placed(["Week 0 - Orientation", "Weeks 4-6: Genes", "Week 13 Review"])
        self.assertEqual(weeks, {2: "Weeks 4-6: Genes", 5: "Week 13 Review"})
        self.assertEqual(start, "Week 0 - Orientation")
        # Their own unit number wins over the weeks named beside it.
        weeks, _s, _l = self.placed(["Unit 2 (Weeks 4-6)", "Unit 3 (Weeks 7-9)"])
        self.assertEqual(weeks, {2: "Unit 2 (Weeks 4-6)", 3: "Unit 3 (Weeks 7-9)"})
        self.assertEqual(existing.unit_number(self.plan(), "Week 15: Final"), 6)       # finals week

    def test_a_unit_laid_on_their_module_gets_only_what_it_lacks(self):
        plan = self.plan(level="starter")
        record = {"modules": [{"id": 9, "name": "Unit 2: Genes", "items": [{"type": "Quiz", "title": "Genes quiz",
                                                                             "key": "quiz_1"}]}],
                  "items": {"quiz_1": {"kind": "quiz"}}}
        existing.apply_to_plan(plan, record)
        u2 = plan["units"][1]
        self.assertEqual((u2["existing"]["id"], u2["topic"], u2["topic_source"]), (9, "Genes", "course"))
        self.assertFalse(buildout.week_pieces(plan, u2)["quiz"])
        self.assertFalse(any(w.get("existing") for w in buildout.teaching_weeks(plan)))
        self.assertEqual(buildout.modules(plan)[2]["adopt_id"], 9)
        summary_plan = {**plan}
        self.assertTrue(buildout.by_units(summary_plan))


class ThePage(unittest.TestCase):
    def setUp(self):
        self.js = (REPO / "courseforge/web/js/buildout.js").read_text(encoding="utf-8")
        self.css = (REPO / "courseforge/web/css/buildout.css").read_text(encoding="utf-8")

    def test_the_form_offers_the_term_the_count_and_units(self):
        self.assertIn("Which term is this course in?", self.js)
        self.assertIn("weeks with class in them", self.js)
        self.assertIn("weeks on the calendar, counting a week off", self.js)
        self.assertIn("A lesson page for each week of the unit", self.js)
        for key in ("format_id", "weeks_count", "unit_weeks", "lesson_each_week"):
            self.assertIn(key, self.js)
        self.assertIn("n1(unitsNow, 'unit')) + ' over ' + esc(n1(teach, 'week'))", self.js)   # "6 units over 16 weeks"

    def test_the_plug_in_points_are_still_there(self):
        for name in ("Studio.buildout.writeExtras", "Studio.buildout.canvasExtras", "boWriteExtras",
                     "boCanvasExtras", "function paintExtras", "Studio.buildout.open = open"):
            self.assertIn(name, self.js)

    def test_no_colour_of_its_own(self):
        import re
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,8}\b", self.css), [])
        self.assertNotIn("rgb(", self.css)


if __name__ == "__main__":
    unittest.main()
