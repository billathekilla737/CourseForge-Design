"""Build a whole course on a course the instructor already started: read what
is there and build on it, or back it up and start fresh.

unittest, no network, no model call.

    python -m unittest tests.test_buildout_existing -v
"""
from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from courseforge.content import buildout, existing, state as statemod  # noqa: E402
from tests.test_buildout import Base, Canvas  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def docx_bytes(heading: str, text: str) -> bytes:
    from docx import Document
    doc = Document()
    doc.add_heading(heading, 1)
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


class Started(Canvas):
    """A course an instructor got a head start on: three modules, a few pages,
    an assignment, a quiz with questions, a syllabus and two files."""

    def __init__(self):
        super().__init__(
            modules=[{"id": 1, "name": "Start Here", "position": 1, "published": True},
                     {"id": 2, "name": "Week 1: Why Stories Matter", "position": 2, "published": False},
                     {"id": 3, "name": "Week 2 - Three-Act Structure (Jan 18-22)", "position": 3, "published": False},
                     {"id": 4, "name": "Instructor Resources", "position": 4, "published": False}],
            pages=[{"url": "welcome", "title": "Welcome", "body": "<h2>Welcome</h2><p>Read the syllabus first.</p>"},
                   {"url": "stories", "title": "Why Stories Matter", "body": "<h2>Stories</h2><p>Players remember stories.</p>"},
                   {"url": "home", "title": "Home", "body": "<p>Home page.</p>", "front_page": True},
                   {"url": "loose-notes", "title": "Loose notes", "body": "<p>Notes on pacing and beats.</p>"}],
            assignments=[{"id": 50, "name": "Scene Analysis", "description": "<p>Analyse one scene.</p>",
                          "points_possible": 40, "has_submitted_submissions": False}],
            quizzes=[{"id": 60, "title": "Three-Act Quiz", "description": "<p>Ten questions.</p>"}],
            discussions=[{"id": 70, "title": "Introduce yourself", "message": "<p>Say hello.</p>"}])
        self._questions[60] = [{"id": 1, "question_text": "<p>Name the three acts.</p>"}]
        self.syllabus = "<h2>Syllabus</h2><p>" + "The instructor's own syllabus sentence. " * 8 + "</p>"
        self._items = {1: [{"id": 11, "type": "Page", "title": "Welcome", "page_url": "welcome"}],
                       2: [{"id": 21, "type": "Page", "title": "Why Stories Matter", "page_url": "stories"},
                           {"id": 22, "type": "Assignment", "title": "Scene Analysis", "content_id": 50}],
                       3: [{"id": 31, "type": "Quiz", "title": "Three-Act Quiz", "content_id": 60}],
                       4: [{"id": 41, "type": "SubHeader", "title": "For me only"}]}
        self.files = [{"id": 900, "display_name": "Lecture notes.docx", "size": 2000,
                       "url": "https://files.example/900", "updated_at": "2026-12-01T00:00:00Z"},
                      {"id": 901, "display_name": "logo.png", "size": 500, "url": "https://files.example/901"},
                      {"id": 902, "display_name": "Old scan.pdf", "size": 900, "url": "https://files.example/902"}]
        self.blobs = {"https://files.example/900": docx_bytes("Pacing", "Pacing is the rhythm of beats in a scene."),
                      "https://files.example/902": b"not really a pdf"}
        self.front_page_refuses = True

    # reads
    def iter_content_bodies(self, cid):
        for slug, p in self._pages.items():
            yield {"kind": "page", "id": slug, "key": f"page_{slug}", "title": p.get("title"),
                   "body": p.get("body") or "", "url": f"https://x/pages/{slug}",
                   "published": p.get("published"), "front_page": p.get("front_page")}
        for a in self._assignments:
            if a.get("quiz_id") or a.get("discussion_topic"):
                continue
            yield {"kind": "assignment", "id": a["id"], "key": f"assignment_{a['id']}", "title": a.get("name"),
                   "body": a.get("description") or "", "url": "", "published": a.get("published")}
        for d in self._discussions:
            yield {"kind": "discussion", "id": d["id"], "key": f"discussion_{d['id']}", "title": d.get("title"),
                   "body": d.get("message") or "", "url": "", "published": d.get("published")}
        for q in self._quizzes:
            yield {"kind": "quiz", "id": q["id"], "key": f"quiz_{q['id']}", "title": q.get("title"),
                   "body": q.get("description") or "", "url": "", "published": q.get("published")}
        yield {"kind": "syllabus", "id": str(cid), "key": "syllabus", "title": "Syllabus",
               "body": self.syllabus, "url": "", "published": True}

    def course_files(self, cid):
        return [dict(f) for f in self.files]

    def download_file(self, url, dest, expect_size=None):
        Path(dest).write_bytes(self.blobs[url])
        return Path(dest)

    def course_counts(self, cid):
        return {"pages": len(self._pages), "modules": len(self._modules), "assignments": len(self._assignments),
                "quizzes": len(self._quizzes), "discussions": len(self._discussions), "files": len(self.files)}

    # the deletes only "start fresh" makes
    def delete_module(self, cid, mid):
        super().delete_module(cid, mid)
        self._items.pop(mid, None)

    def delete_page(self, cid, slug):
        if self._pages.get(slug, {}).get("front_page") and self.front_page_refuses:
            raise RuntimeError("The front page cannot be deleted")
        self._pages.pop(slug, None)
        self.writes.append(("delete_page", slug))

    def delete_assignment(self, cid, aid):
        self._assignments = [a for a in self._assignments if a["id"] != aid]
        self.writes.append(("delete_assignment", aid))

    def delete_discussion(self, cid, tid):
        self._discussions = [d for d in self._discussions if d["id"] != tid]
        self.writes.append(("delete_discussion", tid))

    def delete_quiz(self, cid, qid):
        self._quizzes = [q for q in self._quizzes if q["id"] != qid]
        self.writes.append(("delete_quiz", qid))


class Existing(Base):
    FORM = {**Base.FORM, "start": "2027-01-11", "end": "2027-05-07", "level": "starter"}

    def setUp(self):
        super().setUp()
        self.canvas = self.app.content = Started()

    def read(self, mode="build_on", **over):
        self.plan(mode=mode, **over)
        existing.ingest(self.app, 101)
        return buildout.load(self.build)

    def topics(self):
        """Give every week still without a topic one, as the designer would."""
        plan = buildout.load(self.build)
        buildout.edit_plan(self.build, {"weeks": [{"n": w["n"], "topic": f"Topic {w['n']}"}
                                                  for w in buildout.teaching_weeks(plan) if not w.get("topic")]})

    def backup(self, fresh=True):
        row = {"at": "2027-01-05T10:00:00+00:00", "name": "101_backup.imscc",
               "path": str(self.store.root / "101_backup.imscc"), "kb": 512, "fresh": fresh}
        p = mock.patch("courseforge.content.existing.latest_backup", return_value=row)
        p.start()
        self.addCleanup(p.stop)
        return row


class ReadingTheCourse(Existing):
    def test_everything_is_read_and_nothing_is_written(self):
        self.read()
        rec = existing.load(self.build)
        self.assertEqual(self.canvas.writes, [])
        self.assertEqual(rec["counts"], {"page": 4, "assignment": 1, "discussion": 1, "quiz": 1,
                                         "module": 4, "file": 3})
        self.assertEqual(existing.summary_sentence(rec),
                         "4 modules, 4 pages, 1 assignment, 1 discussion, 1 quiz, "
                         "3 files (1 read for their words), a syllabus")
        self.assertEqual(rec["items"]["assignment_50"]["points"], 40)
        self.assertEqual(rec["items"]["page_stories"]["modules"], ["2"])
        texts = dict(existing.texts(self.build))
        self.assertIn("Name the three acts.", texts["In the course already: Three-Act Quiz (quiz)"])
        self.assertIn("own syllabus sentence", texts["In the course already: the syllabus"])
        self.assertIn("Pacing is the rhythm", texts["A file in the course: Lecture notes.docx"])

    def test_a_file_that_cannot_be_read_says_why_and_stops_nothing(self):
        self.read()
        files = {f["name"]: f for f in existing.load(self.build)["files"]}
        self.assertTrue(files["Lecture notes.docx"]["read"])
        self.assertFalse(files["logo.png"]["read"])
        self.assertIn("not a document", files["logo.png"]["why"])
        self.assertFalse(files["Old scan.pdf"]["read"])
        self.assertTrue(files["Old scan.pdf"]["why"])
        summary = existing.summary(self.app, 101, buildout.load(self.build))
        self.assertEqual(summary["files_read"], ["Lecture notes.docx"])
        self.assertEqual(len(summary["files_skipped"]), 2)

    def test_the_set_up_screen_is_told_the_course_is_not_empty(self):
        got = buildout.canvas_facts(self.app, 101)
        self.assertFalse(got["shell"]["empty"])
        self.assertEqual(got["shell"]["counts"]["pages"], 4)
        self.assertEqual(self.canvas.writes, [])
        empty = buildout.canvas_facts(self.app, 101, client=Canvas())
        self.assertTrue(empty["shell"]["empty"])


class BuildingOnIt(Existing):
    def test_each_module_is_laid_on_its_week_by_the_number_in_its_name(self):
        plan = self.read()
        w1, w2, w3 = buildout.teaching_weeks(plan)[:3]
        self.assertEqual((w1["existing"]["id"], w2["existing"]["id"]), (2, 3))
        self.assertNotIn("existing", w3)
        self.assertEqual(plan["start_existing"]["name"], "Start Here")
        self.assertEqual((w1["topic"], w1["topic_source"]), ("Why Stories Matter", "course"))
        self.assertEqual(w2["topic"], "Three-Act Structure")             # the dates in brackets are not the topic
        summary = existing.summary(self.app, 101, plan)
        by = {m["name"]: m for m in summary["modules"]}
        self.assertEqual(by["Week 1: Why Stories Matter"]["week"], 1)
        self.assertTrue(by["Start Here"]["start"])
        self.assertIsNone(by["Instructor Resources"]["week"])            # left exactly as it is

    def test_modules_with_no_numbers_are_taken_in_order(self):
        self.canvas._modules = [{"id": 1, "name": "Welcome", "position": 1},
                                {"id": 2, "name": "Why Stories Matter", "position": 2},
                                {"id": 3, "name": "Structure", "position": 3},
                                {"id": 4, "name": "Character", "position": 4},
                                {"id": 5, "name": "Final Exam", "position": 5}]
        plan = self.read()
        w1, w2, w3 = buildout.teaching_weeks(plan)[:3]
        self.assertEqual([w["existing"]["name"] for w in (w1, w2, w3)],
                         ["Why Stories Matter", "Structure", "Character"])
        self.assertEqual(plan["start_existing"]["name"], "Welcome")
        self.assertEqual(buildout.teaching_weeks(plan)[-1]["existing"]["name"], "Final Exam")   # finals week
        self.assertEqual(existing.topic_from("Module 3: Character and Motivation (Sep 7-11)"),
                         "Character and Motivation")

    def test_names_that_do_not_say_a_week_are_not_guessed_at(self):
        def placed(names):
            record = {"modules": [{"id": i + 1, "name": n, "items": []} for i, n in enumerate(names)], "items": {}}
            got = existing.map_modules(self.plan(mode="build_on"), record)
            return ({n: m["name"] for n, m in got["weeks"].items()}, (got["start"] or {}).get("name"),
                    [m["name"] for m in got["left"]])
        # One catch-all module is not week 1.
        self.assertEqual(placed(["Course Content"]), ({}, None, ["Course Content"]))
        # A unit that says which weeks it covers goes on the first of them.
        weeks, start, left = placed(["Week 0 - Orientation", "Unit 1 (Weeks 1-3): Basics", "Unit 2 (Weeks 4-6): More"])
        self.assertEqual((weeks, start, left), ({1: "Unit 1 (Weeks 1-3): Basics", 4: "Unit 2 (Weeks 4-6): More"},
                                                "Week 0 - Orientation", []))
        # A second module claiming the same week, or one past the end of the term, is left alone.
        weeks, _start, left = placed(["Week 1: A", "Week 1: B", "Week 2: C", "Week 40: Later"])
        self.assertEqual((weeks, left), ({1: "Week 1: A", 2: "Week 2: C"}, ["Week 1: B", "Week 40: Later"]))

    def test_a_week_gets_only_what_its_module_lacks(self):
        plan = self.read()
        w1, w2, w3 = buildout.teaching_weeks(plan)[:3]
        p1, p2, p3 = (buildout.week_pieces(plan, w) for w in (w1, w2, w3))
        self.assertFalse(p1["lesson"])                # it has a page
        self.assertFalse(p1["assignment"])            # and an assignment
        self.assertTrue(p1["quiz"])                   # but no quiz
        self.assertFalse(p2["quiz"])                  # week 2 has the quiz
        self.assertTrue(p2["lesson"])
        self.assertTrue(p3["lesson"] and p3["quiz"])  # a week with nothing gets the level's lot
        keys = [it["key"] for it in buildout.planned_items(plan)]
        self.assertIn("w01-quiz", keys)
        self.assertNotIn("w01-assignment", keys)
        self.assertNotIn("w02-quiz", keys)

    def test_the_instructors_syllabus_is_kept_unless_the_designer_says(self):
        plan = self.read()
        self.assertFalse(plan["options"]["syllabus"])
        self.assertTrue(plan["kept_syllabus"])
        self.assertNotIn("syllabus", [it["key"] for it in buildout.planned_items(plan)])
        buildout.edit_plan(self.build, {"options": {"syllabus": True}})
        existing.ingest(self.app, 101)                                   # reading again does not untick it
        plan = self.plan(mode="build_on")                                # nor does laying the term out again
        self.assertTrue(plan["options"]["syllabus"])

    def test_what_is_written_is_told_what_is_already_there(self):
        plan = self.read()
        items = buildout.planned_items(plan)
        quiz = next(it for it in items if it["key"] == "w01-quiz")
        brief = buildout.brief_for(plan, quiz, items)
        self.assertIn("Already in this week's module, made by the instructor. It stays.", brief)
        self.assertIn("- Page: Why Stories Matter", brief)
        self.assertIn("- Assignment: Scene Analysis", brief)
        texts = buildout.material_texts(self.build, plan)
        source = buildout.source_for(self.app, self.build, plan, quiz, texts)
        self.assertTrue(source.startswith("WHAT THE INSTRUCTOR ALREADY PUT IN THIS WEEK'S MODULE"))
        self.assertIn("Players remember stories.", source)
        self.assertIn("Analyse one scene.", source)
        self.assertTrue(any(name.startswith("A file in the course") for name, _ in texts))

    def test_claude_plans_around_the_instructors_own_topics(self):
        plan = self.read()
        prompt = buildout.outline_prompt(plan, "")
        self.assertIn('FIXED topic: "Why Stories Matter"', prompt)
        buildout.apply_outline(plan, {"weeks": [
            {"n": 1, "topic": "Something Claude preferred", "objectives": ["Explain why stories matter"]},
            {"n": 3, "topic": "Character", "objectives": ["Describe a motivation"]}]})
        w1, _w2, w3 = buildout.teaching_weeks(plan)[:3]
        self.assertEqual((w1["topic"], w1["topic_source"]), ("Why Stories Matter", "course"))
        self.assertEqual(w1["objectives"], ["Explain why stories matter"])       # objectives are still welcome
        self.assertEqual((w3["topic"], w3["topic_source"]), ("Character", "claude"))

    def test_the_designer_can_move_a_module_to_another_week_or_off_the_plan(self):
        self.read()
        buildout.edit_plan(self.build, {"weeks": [{"n": 3, "module": "4"}, {"n": 2, "module": "new"}]})
        plan = buildout.load(self.build)
        w2, w3 = buildout.teaching_weeks(plan)[1:3]
        self.assertNotIn("existing", w2)
        self.assertEqual(w3["existing"]["name"], "Instructor Resources")
        existing.ingest(self.app, 101)                                   # the choice outlives a re-read
        self.assertNotIn("existing", buildout.teaching_weeks(buildout.load(self.build))[1])

    def test_new_pieces_join_the_instructors_module_and_their_work_is_untouched(self):
        self.read()
        self.topics()
        self.write()
        before = {slug: dict(p) for slug, p in self.canvas._pages.items()}
        self.canvas.writes.clear()
        plan = buildout.send_plan(self.app, 101, self.canvas)
        rows = {m["key"]: m for m in plan["modules"]}
        self.assertEqual((rows["w01"]["action"], rows["w01"]["theirs"]), ("rename", True))
        self.assertEqual(rows["w01"]["was"], "Week 1: Why Stories Matter")
        self.assertEqual(rows["start"]["action"], "keep")                # their Start Here keeps its name
        self.assertEqual(rows["w03"]["action"], "create")
        self.assertIn("add to", plan["sentence"])
        self.assertIn("each straight after the week before it", plan["sentence"])
        self.assertIn("of theirs", plan["sentence"])
        self.assertIn("are renamed, as listed", plan["sentence"])
        buildout.send(self.app, 101, self.gate, None, client=self.canvas)
        # No second module for a week that already had one, and nothing deleted.
        names = [m["name"] for m in sorted(self.canvas.modules(101), key=lambda m: m["position"] or 0)]
        self.assertEqual(sum(n.startswith("Week 1 ") for n in names), 1)
        self.assertEqual(self.canvas.of("delete_module"), [])
        self.assertIn(("update_module", 2, "Week 1 (Jan 11 - 15): Why Stories Matter"), self.canvas.writes)
        week1 = next(m for m in self.canvas.modules(101, include_items=True) if m["id"] == 2)
        self.assertEqual([i["type"] for i in week1["items"]][:2], ["Page", "Assignment"])   # theirs, still first
        self.assertIn("Quiz", [i["type"] for i in week1["items"]])                           # ours, added
        for slug, page in before.items():
            self.assertEqual(self.canvas._pages[slug].get("body"), page.get("body"), slug)
        # A new week's module goes straight after the previous week's, not at the bottom.
        created = {w[1]: w for w in self.canvas.of("create_module")}
        week3 = next(m for m in self.canvas._modules if m["name"].startswith("Week 3 "))
        self.assertEqual(week3["position"], 4)
        self.assertTrue(created)
        self.assertEqual(statemod.load(self.build)["buildout_adopted"], ["1", "2", "3"])

    def test_the_names_can_be_left_as_the_instructor_wrote_them(self):
        self.read()
        buildout.edit_plan(self.build, {"options": {"rename_modules": False}})
        self.topics()
        self.write()
        self.canvas.writes.clear()
        buildout.send(self.app, 101, self.gate, None, client=self.canvas)
        self.assertEqual(self.canvas.of("update_module"), [])
        self.assertIn("Week 1: Why Stories Matter", [m["name"] for m in self.canvas.modules(101)])


class ChoicesFollowedFromReview(Existing):
    """The designer's choice of module for a slot is what is used, and the
    confirmation says what happens to every module of theirs it touches."""
    FORM = {**Existing.FORM, "level": "skeleton"}

    def test_the_finals_choice_stays_on_finals_when_a_unit_is_added(self):
        plan = self.read(by="units", units=5)
        fin = plan["units"][-1]
        self.assertEqual(fin["key"], "fin")
        buildout.edit_plan(self.build, {"weeks": [{"n": fin["n"], "module": "4"}]})   # "Instructor Resources"
        self.assertEqual(buildout.load(self.build)["module_map"], {"fin": "4"})
        buildout.send(self.app, 101, self.gate, None, client=self.canvas)
        plan = self.plan(by="units", units=6)
        self.assertEqual(plan["units"][-1]["existing"]["id"], 4)
        self.assertFalse(any((u.get("existing") or {}).get("id") == 4 for u in plan["units"][:-1]))
        dry = buildout.send_plan(self.app, 101, self.canvas)
        rows = {m["key"]: m for m in dry["modules"]}
        self.assertEqual(rows["fin"]["action"], "keep")
        self.assertEqual(rows["u06"]["action"], "create")
        self.canvas.writes.clear()
        buildout.send(self.app, 101, self.gate, None, client=self.canvas)
        mine = statemod.load(self.build)["buildout_modules"]
        self.assertEqual(mine["fin"], 4)
        self.assertNotEqual(mine["u06"], 4)
        self.assertEqual([w for w in self.canvas.of("update_module") if w[1] == 4], [])
        self.assertTrue(next(m for m in self.canvas._modules if m["id"] == 4)["name"].startswith("Finals Week"))

    def test_an_old_plans_finals_choice_is_read_once_as_fin(self):
        plan = self.read(by="units", units=5)
        n = plan["units"][-1]["n"]
        plan["module_map"] = {f"u{n}": "4"}                             # as a plan saved before the fix
        buildout.save(self.build, plan)
        self.assertEqual(buildout.load(self.build)["module_map"], {"fin": "4"})
        plan = self.plan(by="units", units=6)
        self.assertEqual(plan["module_map"], {"fin": "4"})
        self.assertEqual(plan["units"][-1]["existing"]["id"], 4)
        self.assertNotIn("existing", plan["units"][5])

    def test_a_new_pick_for_a_week_is_followed_and_the_old_module_is_left_as_it_is(self):
        self.read()
        buildout.edit_plan(self.build, {"options": {"rename_modules": False}})
        buildout.send(self.app, 101, self.gate, None, client=self.canvas)
        self.assertEqual(statemod.load(self.build)["buildout_modules"]["w01"], 2)
        # Week 1 moved onto another of their modules.
        buildout.edit_plan(self.build, {"weeks": [{"n": 1, "module": "4"}]})
        dry = buildout.send_plan(self.app, 101, self.canvas)
        rows = {m["key"]: m for m in dry["modules"]}
        self.assertEqual((rows["w01"]["name"], rows["w01"]["action"], rows["w01"]["theirs"]),
                         ("Instructor Resources", "keep", True))
        self.assertEqual([(x["id"], x["action"]) for x in dry["left_theirs"]], [(2, "left")])
        self.assertIn("'Week 1: Why Stories Matter' is no longer used", dry["sentence"])
        self.canvas.writes.clear()
        buildout.send(self.app, 101, self.gate, None, client=self.canvas)
        self.assertEqual(statemod.load(self.build)["buildout_modules"]["w01"], 4)
        self.assertEqual(self.canvas.of("update_module"), [])
        self.assertIn(("the instructor's module", "left as it is"), {(d["from"], d["to"]) for d in self.gated[2]})
        # Then "a new module": theirs is left, a module of ours is made.
        buildout.edit_plan(self.build, {"weeks": [{"n": 1, "module": "new"}]})
        dry = buildout.send_plan(self.app, 101, self.canvas)
        rows = {m["key"]: m for m in dry["modules"]}
        self.assertEqual((rows["w01"]["action"], rows["w01"]["theirs"]), ("create", False))
        self.assertEqual([x["id"] for x in dry["left_theirs"]], [4])
        before = [dict(i) for i in self.canvas._items[4]]
        self.canvas.writes.clear()
        buildout.send(self.app, 101, self.gate, None, client=self.canvas)
        self.assertNotIn(statemod.load(self.build)["buildout_modules"]["w01"], (2, 4))
        self.assertEqual(self.canvas.of("update_module"), [])
        names = {m["id"]: m["name"] for m in self.canvas._modules}
        self.assertEqual((names[2], names[4]), ("Week 1: Why Stories Matter", "Instructor Resources"))
        self.assertEqual(self.canvas._items[4], before)

    def test_the_same_for_a_unit(self):
        self.read(by="units", units=5)
        buildout.edit_plan(self.build, {"options": {"rename_modules": False}})
        buildout.send(self.app, 101, self.gate, None, client=self.canvas)
        first = statemod.load(self.build)["buildout_modules"]["u01"]
        self.assertIn(first, (2, 3))
        buildout.edit_plan(self.build, {"weeks": [{"n": 1, "module": "new"}]})
        dry = buildout.send_plan(self.app, 101, self.canvas)
        self.assertEqual({m["key"]: m["action"] for m in dry["modules"]}["u01"], "create")
        self.assertEqual([x["id"] for x in dry["left_theirs"]], [first])
        self.canvas.writes.clear()
        buildout.send(self.app, 101, self.gate, None, client=self.canvas)
        self.assertEqual(self.canvas.of("update_module"), [])
        self.assertNotEqual(statemod.load(self.build)["buildout_modules"]["u01"], first)


class StartingFresh(Existing):
    def test_the_old_work_is_material_and_the_weeks_stay_clear(self):
        plan = self.read(mode="fresh")
        self.assertFalse(any(w.get("existing") for w in buildout.teaching_weeks(plan)))
        self.assertNotIn("start_existing", plan)
        self.assertTrue(plan["options"]["syllabus"])                     # a fresh start writes a new one
        names = [n for n, _ in buildout.material_texts(self.build, plan)]
        self.assertIn("In the course already: Why Stories Matter (page)", names)
        self.plan(mode="fresh", use_existing=False)
        self.assertEqual(buildout.material_texts(self.build, buildout.load(self.build)), [])

    def test_nothing_is_removed_without_a_backup_made_today(self):
        self.read(mode="fresh")
        with mock.patch("courseforge.content.existing.latest_backup", return_value=None):
            p = existing.clear_plan(self.app, 101)
            self.assertIn("Back the course up first", p["refusal"])
            with self.assertRaises(ValueError):
                existing.clear(self.app, 101, self.gate)
        stale = {"at": "2026-12-01T10:00:00+00:00", "name": "old.imscc", "path": "x", "kb": 1, "fresh": False}
        with mock.patch("courseforge.content.existing.latest_backup", return_value=stale):
            self.assertIn("more than 24 hours old", existing.clear_plan(self.app, 101)["refusal"])
        self.assertEqual(self.canvas.writes, [])

    def test_it_is_refused_outright_when_work_has_been_handed_in(self):
        self.backup()
        self.canvas._assignments[0]["has_submitted_submissions"] = True
        self.read(mode="fresh")
        p = existing.clear_plan(self.app, 101)
        self.assertIn("handed in to 'Scene Analysis'", p["refusal"])
        self.assertIn("Build on what is there instead", p["refusal"])
        with self.assertRaises(ValueError):
            existing.clear(self.app, 101, self.gate)
        self.assertEqual(self.canvas.writes, [])
        self.assertEqual(existing.summary(self.app, 101)["submitted"], 1)

    def test_the_gate_is_asked_before_anything_is_deleted(self):
        self.backup()
        self.read(mode="fresh")

        def refuse(payload, sentence, detail):
            raise PermissionError(sentence)
        with self.assertRaises(PermissionError) as ctx:
            existing.clear(self.app, 101, refuse)
        self.assertEqual(self.canvas.writes, [])
        sentence = str(ctx.exception)
        self.assertIn("Delete what is in Fake Course now: 4 modules, 4 pages, 1 assignment, 1 discussion, 1 quiz.",
                      sentence)
        self.assertIn("The course's files, its settings and anything Build a whole course created are kept",
                      sentence)
        self.assertIn("101_backup.imscc", sentence)

    def test_the_old_work_goes_before_the_new_goes_in(self):
        # Sent first, a new page that shared a name with an old one was left out as
        # "already in the course", and then the old one was cleared: neither was left.
        self.backup()
        self.read(mode="fresh")
        self.topics()
        self.write()
        self.assertTrue(buildout.status(self.app, 101)["must_clear"])
        with self.assertRaises(ValueError) as ctx:
            buildout.send(self.app, 101, self.gate, None, client=self.canvas)
        self.assertIn("Clear out the old work first", str(ctx.exception))
        self.assertEqual(self.canvas.writes, [])
        existing.clear(self.app, 101, self.gate)
        self.assertFalse(buildout.status(self.app, 101)["must_clear"])
        out = buildout.send(self.app, 101, self.gate, None, client=self.canvas, replace_syllabus=True)
        self.assertTrue(out["applied"])
        self.assertTrue(all(r["action"] != "skip" for r in out["plan"]["rows"]))
        self.assertIn("start-here", self.canvas._pages)

    def test_it_clears_the_old_work_keeps_ours_and_names_what_would_not_go(self):
        self.backup()
        self.read(mode="build_on")                        # some of ours is in the course already
        self.topics()
        self.write()
        buildout.send(self.app, 101, self.gate, None, client=self.canvas)
        self.plan(mode="fresh")                           # then the instructor decides to start over
        adopted = set(statemod.load(self.build)["buildout_adopted"])
        ours_modules = {v for v in statemod.load(self.build)["buildout_modules"].values()
                        if str(v) not in adopted}

        ours_pages = {v["url"] for v in statemod.load(self.build)["pages"].values()}
        self.canvas.writes.clear()
        out = existing.clear(self.app, 101, self.gate)
        self.assertTrue(out["applied"])
        self.assertEqual(out["removed"], {"module": 4, "quiz": 1, "discussion": 1, "assignment": 1, "page": 3})
        # What Build a whole course put there is still there.
        self.assertEqual({m["id"] for m in self.canvas.modules(101)}, ours_modules)
        self.assertTrue(ours_pages <= set(self.canvas._pages))
        self.assertTrue(any(q["title"] == "Syllabus Quiz" for q in self.canvas._quizzes))
        # The home page would not go, and it is named with what to do.
        self.assertEqual([f["title"] for f in out["failures"]], ["Home"])
        self.assertIn("home page", out["failures"][0]["reason"])
        self.assertIn("1 could not be deleted", out["sentence"])
        self.assertIn("Backed up first as 101_backup.imscc", out["sentence"])
        self.assertEqual(len(self.canvas.files), 3)                      # files are never removed
        self.assertTrue(buildout.load(self.build)["cleared_at"])
        again = existing.clear(self.app, 101, self.gate)                 # only the home page is left
        self.assertEqual([r["title"] for r in again["plan"]["rows"]], ["Home"])

    def test_a_backup_is_fresh_for_a_day(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        rows = [{"type": "common_cartridge", "exists": True, "name": "new.imscc", "path": "p", "kb": 9,
                 "at": (now - timedelta(hours=2)).isoformat()},
                {"type": "common_cartridge", "exists": True, "name": "old.imscc", "path": "p", "kb": 9,
                 "at": (now - timedelta(days=3)).isoformat()}]
        with mock.patch("courseforge.courseops.export_import.export_history", return_value=rows):
            self.assertEqual((existing.latest_backup(self.app, 101)["name"],
                              existing.latest_backup(self.app, 101)["fresh"]), ("new.imscc", True))
        with mock.patch("courseforge.courseops.export_import.export_history", return_value=rows[1:]):
            self.assertFalse(existing.latest_backup(self.app, 101)["fresh"])
        gone = [{**rows[0], "exists": False}, {**rows[0], "type": "zip"}]
        with mock.patch("courseforge.courseops.export_import.export_history", return_value=gone):
            self.assertIsNone(existing.latest_backup(self.app, 101))     # a files-only zip is not a backup


class ThePageAndRoutes(unittest.TestCase):
    def setUp(self):
        self.js = (REPO / "courseforge/web/js/buildout.js").read_text(encoding="utf-8")
        self.routes = (REPO / "courseforge/content/buildout_routes.py").read_text(encoding="utf-8")

    def test_deleting_goes_only_through_the_confirmation(self):
        self.assertIn("runJobConfirmed('Clearing out the old work'", self.js)
        self.assertIn("runJobConfirmed('Backing up the course'", self.js)
        self.assertIn("'/export', { body: { type: 'common_cartridge', confirm: token } }", self.js)
        for word in ("window.confirm(", "window.alert("):
            self.assertNotIn(word, self.js)
        self.assertIn('app._gate("build.course.clear"', self.routes)

    def test_the_clear_is_recorded_with_the_backup_as_the_way_back(self):
        self.assertIn('kind="buildout.clear"', self.routes)
        self.assertIn('undo={"route": f"/tools/{cid}/import"', self.routes)
        self.assertIn('"imscc_path": out["backup"]["path"], "force": True, "apply": True', self.routes)

    def test_the_choice_is_offered_only_when_the_course_has_work_in_it(self):
        self.assertIn("${hasWork ? modeChoice(S.buildout.mode) : ''}", self.js)
        self.assertIn("Build on what is there", self.js)
        self.assertIn("Start fresh", self.js)
        self.assertIn("Needs a backup made in the last day.", self.js)
        # The two choices look alike but are separate: picking build-on or fresh
        # once reset the level, because both sets of buttons shared one handler.
        self.assertNotIn("querySelectorAll('.boLevel')", self.js)
        self.assertIn("querySelectorAll('.boLevel:not(.boMode)')", self.js)

    def test_only_start_fresh_can_delete_and_never_a_file(self):
        src = (REPO / "courseforge/content/existing.py").read_text(encoding="utf-8")
        for call in ("delete_file", "delete_folder", "reset_content", "delete_course"):
            self.assertNotIn(call, src)
        other = (REPO / "courseforge/content/buildout.py").read_text(encoding="utf-8")
        for call in ("delete_page(", "delete_assignment(", "delete_quiz(", "delete_discussion("):
            self.assertNotIn("client." + call, other)
        # The one delete the build itself makes: an empty module of its own that the plan no longer has.
        self.assertEqual(other.count("client.delete_module("), 1)
        self.assertIn('if x["action"] == "remove":\n                client.delete_module(cid, x["id"])', other)


if __name__ == "__main__":
    unittest.main()
