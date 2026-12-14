"""The Build area audit fixes. unittest, no network, no model call.

    python -m unittest tests.test_build_fixes -v

1. quiz questions are edited, saved and re-checked, with problems per question;
2. a draft's settings are saved, and "draft it again" is real and never
   replaces hand edits without being told to;
3. the course plan file and rubric file are chosen, checked and removed;
4. placing names a new assignment group, and matches an existing one by name;
5. a module typed by hand is matched by name, or created and named first.
Plus the plug-in list and the per-opening body in content.js.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from courseforge import routing  # noqa: E402
from courseforge.content import generate, place, routes  # noqa: E402
from courseforge.content.paths import BuildDir  # noqa: E402
from tests.test_content import GOOD_HTML, PROJECT_MANIFEST, FakeClient  # noqa: E402

CID = "12345"
QUESTIONS = PROJECT_MANIFEST["quizzes"][0]["questions"]


class NeedsConfirm(Exception):
    pass


class FakeStore:
    def courses(self):
        return [{"id": CID, "name": "Fake Course", "course_code": "FAKE 101"}]


class FakeApp:
    """Records every gate; only the token "yes" goes through."""

    def __init__(self, root, client):
        self.root, self.content, self.store = Path(root), client, FakeStore()
        self.cfg = SimpleNamespace(base_url="https://canvas.test", model="opus", models=["opus"],
                                   a11y_look="clean", brand_path="", claude_timeout_s=60)
        self.gates: list[dict] = []

    def course_dir(self, cid):
        p = self.root / str(cid)
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _gate(self, kind, payload, summary, token, detail="", what=""):
        self.gates.append({"kind": kind, "payload": payload, "sentence": summary, "detail": detail})
        if token != "yes":
            raise NeedsConfirm(summary)


def req(app, body=None, **params):
    return routing.Request(app=app, handler=None, method="POST", path="",
                           params={"cid": CID, **params}, body=dict(body or {}))


def quiet(*_a, **_k):
    return None


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-build-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.client = FakeClient(modules=[{"id": 7, "name": "Week 9"}])
        self.client._groups = [{"id": 1, "name": "Assignments"}, {"id": 2, "name": "Quizzes"}]
        self.app = FakeApp(self.tmp, self.client)
        self.build = BuildDir(self.app.course_dir(CID), CID)

    def save(self, **fields):
        record = {"id": "d1", "kind": "page", "title": "Week 3: Loops", "html": GOOD_HTML,
                  "summary": "", "module": "", "module_id": None, "position": None, "group": "",
                  "publish": False, "brief": "Loops.", "look": "clean", "placed": None,
                  "created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-01T00:00:00+00:00",
                  "source": {"title": "model", "html": "model", "summary": "model"}}
        record.update(fields)
        record["findings"] = generate.scan(record)
        self.build.save_draft(record)
        return record

    def quiz(self, **fields):
        return self.save(kind="quiz", title="Final", quiz={"questions": json.loads(json.dumps(QUESTIONS)),
                                                         "time_limit": 60, "shuffle_answers": True},
                         assignment={"points": 10, "submission_types": ["online_quiz"]},
                         source={"title": "model", "html": "model", "quiz": "model"}, **fields)

    def place(self, body, token=None):
        """Run the place job twice, as the page does: refused, then confirmed."""
        job = routes.place(req(self.app, dict(body, confirm=token)))
        return job.fn(quiet)

    def place_confirmed(self, body):
        with self.assertRaises(NeedsConfirm):
            self.place(body)
        self.assertEqual([w for w in self.client.writes if w[0] != "noop"], [], "a write before the yes")
        first = self.app.gates[-1]
        out = self.place(body, token="yes")
        self.assertEqual(self.app.gates[-1]["payload"], first["payload"], "the token spends on what was shown")
        return first, out


# --------------------------------------------------------------- 1 quiz edits
class QuizEditRoundTrip(Base):
    def test_saving_the_questions_rechecks_and_names_the_question(self):
        self.quiz()
        qs = json.loads(json.dumps(QUESTIONS))
        qs[2]["answers"][1]["correct"] = True        # two correct on question 3
        qs[0]["text"] = ""                           # empty text on question 1
        qs.append({"text": "Explain a core loop.", "type": "essay_question", "points": 5})
        out = routes.save_draft(req(self.app, {"id": "d1", "quiz": {"questions": qs, "time_limit": 60,
                                                                    "shuffle_answers": True}}))
        rec = out["draft"]
        self.assertEqual(rec["source"]["quiz"], "human")
        quiz = rec["findings"]["quiz"]
        self.assertFalse(quiz["ok"])
        self.assertEqual(quiz["count"], 4)
        per = quiz["questions"]
        self.assertEqual(len(per), 4)
        self.assertTrue(any("text is empty" in m for m in per[0]["failed"]), per[0])
        self.assertEqual(per[1]["failed"], [])
        self.assertTrue(any("2 answers marked correct" in m for m in per[2]["failed"]), per[2])
        self.assertEqual(per[3]["failed"], [])
        # The whole-quiz message still names the question for the place refusal.
        self.assertTrue(any(f.startswith("question 3:") for f in quiz["failed"]))
        # Points no longer add up to the quiz's 10: a plain warning.
        self.assertTrue(any("questions total 15 points" in w for w in quiz["warned"]), quiz["warned"])
        self.assertTrue(generate.hard_failures(self.build.draft("d1")))

        qs[2]["answers"][1]["correct"] = False
        qs[0]["text"] = "MDA stands for Mechanics, Dynamics and ___."
        rec = routes.save_draft(req(self.app, {"id": "d1", "quiz": {"questions": qs}}))["draft"]
        self.assertTrue(rec["findings"]["quiz"]["ok"], rec["findings"]["quiz"]["failed"])
        self.assertEqual(generate.hard_failures(rec), [])

    def test_place_refuses_a_quiz_whose_questions_fail(self):
        self.quiz()
        qs = json.loads(json.dumps(QUESTIONS))
        qs[1]["answers"] = []
        routes.save_draft(req(self.app, {"id": "d1", "quiz": {"questions": qs}}))
        with self.assertRaises(routing.HTTPError) as ctx:
            routes.place(req(self.app, {"id": "d1"}))
        self.assertEqual(ctx.exception.status, 409)
        self.assertIn("question 2", ctx.exception.message)


# ------------------------------------------------------------ 2 settings
class SettingsPersist(Base):
    def test_where_it_goes_is_saved(self):
        self.quiz()
        routes.save_draft(req(self.app, {"id": "d1", "module": "Week 9", "module_id": "7", "position": 3,
                                         "points": 20, "group": "Quizzes", "publish": True}))
        rec = self.build.draft("d1")
        self.assertEqual((rec["module"], rec["module_id"], rec["position"], rec["group"], rec["publish"]),
                         ("Week 9", "7", 3, "Quizzes", True))
        self.assertEqual(rec["assignment"]["points"], 20)
        # Settings are not hand edits of the content.
        self.assertEqual(generate.hand_edited(rec), [])
        # Back to no module, unpublished.
        routes.save_draft(req(self.app, {"id": "d1", "module": "", "module_id": "", "position": "",
                                         "publish": False}))
        rec = self.build.draft("d1")
        self.assertEqual((rec["module"], rec["module_id"] or None, rec["position"] or None, rec["publish"]),
                         ("", None, None, False))

    def test_summary_passes_buildout_through(self):
        row = routes._draft_summary({"id": "x", "kind": "page", "buildout": {"key": "w3", "week": 3}})
        self.assertEqual(row["buildout"], {"key": "w3", "week": 3})
        self.assertIsNone(routes._draft_summary({"id": "y", "kind": "page"})["buildout"])


# ---------------------------------------------------------- 2 draft again
def fake_claude(title="Week 3: Loops", html=GOOD_HTML):
    result = SimpleNamespace(data={"title": title, "html": html, "summary": "Claude's second go.",
                                   "module_item": {"type": "Page"}},
                             text="", cost_usd=0.0, repaired=False, parse_error="")
    return mock.patch.object(generate.llm, "run", return_value=result)


class DraftAgain(Base):
    SECOND = GOOD_HTML.replace("Why loops", "Why we loop")

    def again(self, body):
        return routes.draft_again(req(self.app, body, id="d1")).fn(quiet)

    def test_an_untouched_draft_is_replaced_in_place_with_its_settings(self):
        self.save(module="Week 9", module_id=7, position=2, brief="Old brief.",
                  buildout={"key": "w3", "week": 3})
        with fake_claude(html=self.SECOND) as run:
            out = self.again({"brief": "New brief: cover while loops."})
        self.assertEqual(out["mode"], "replace")
        self.assertEqual(out["id"], "d1")
        prompt = run.call_args[0][0]
        self.assertIn("New brief: cover while loops.", prompt)
        self.assertIn("Module: Week 9", prompt)
        self.assertIn("Position in module: 2", prompt)
        rec = self.build.draft("d1")
        self.assertIn("Why we loop", rec["html"])
        self.assertEqual(rec["brief"], "New brief: cover while loops.")
        self.assertEqual(rec["buildout"], {"key": "w3", "week": 3})
        self.assertEqual(rec["created_at"], "2026-01-01T00:00:00+00:00")
        self.assertEqual(len(self.build.drafts()), 1)

    def test_hand_edits_are_never_replaced_without_being_told(self):
        self.save()
        routes.save_draft(req(self.app, {"id": "d1", "html": GOOD_HTML.replace("Why loops", "My words")}))
        with fake_claude(html=self.SECOND) as run:
            with self.assertRaises(routing.HTTPError) as ctx:
                routes.draft_again(req(self.app, {"mode": "replace"}, id="d1"))
            self.assertEqual(ctx.exception.status, 409)
            self.assertEqual(ctx.exception.extra.get("edited"), ["html"])
            with self.assertRaises(PermissionError):
                generate.redraft(self.app.cfg, self.build, "d1", mode="replace")
            run.assert_not_called()
        self.assertIn("My words", self.build.draft("d1")["html"])

        # The safe choice: keep mine, save Claude's as a new draft.
        with fake_claude(html=self.SECOND):
            out = self.again({"mode": "new"})
        self.assertNotEqual(out["id"], "d1")
        self.assertEqual(out["mode"], "new")
        self.assertIn("My words", self.build.draft("d1")["html"])
        self.assertIn("Why we loop", self.build.draft(out["id"])["html"])
        self.assertEqual(self.build.draft(out["id"])["drafted_from"], "d1")
        self.assertEqual(len(self.build.drafts()), 2)

        # Told to: replaced.
        with fake_claude(html=self.SECOND):
            out = self.again({"mode": "replace", "replace_edits": True})
        self.assertEqual(out["id"], "d1")
        self.assertIn("Why we loop", self.build.draft("d1")["html"])
        self.assertEqual(generate.hand_edited(self.build.draft("d1")), [])

    def test_edited_questions_count_as_hand_edits(self):
        self.quiz()
        routes.save_draft(req(self.app, {"id": "d1", "quiz": {"questions": QUESTIONS[:2]}}))
        with self.assertRaises(routing.HTTPError) as ctx:
            routes.draft_again(req(self.app, {}, id="d1"))
        self.assertEqual(ctx.exception.extra.get("edited"), ["quiz"])

    def test_a_placed_draft_gets_a_new_unplaced_draft(self):
        self.save(placed={"placed_at": "2026-02-01T10:00:00", "html_url": "https://x/p"})
        with fake_claude(html=self.SECOND):
            out = self.again({"mode": "replace"})
        self.assertEqual(out["mode"], "new")
        self.assertNotEqual(out["id"], "d1")
        self.assertIn("already in the course", out["said"])
        self.assertIsNone(self.build.draft(out["id"])["placed"])
        self.assertTrue(self.build.draft("d1")["placed"])

    def test_place_refusal_points_at_draft_again(self):
        self.save(placed={"placed_at": "2026-02-01T10:00:00"})
        with self.assertRaises(routing.HTTPError) as ctx:
            routes.place(req(self.app, {"id": "d1"}))
        self.assertIn("Draft it again with Claude", ctx.exception.message)


# ------------------------------------------------------- 3 file uploads
class FileUploads(Base):
    def test_course_plan_file_is_checked_saved_and_removed(self):
        with self.assertRaises(routing.HTTPError) as ctx:
            routes.manifest_save(req(self.app, {"manifest": "{not json"}))
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("near line 1", ctx.exception.message)
        self.assertNotIn("JSON", ctx.exception.message)
        self.assertFalse(self.build.manifest_path.exists())

        out = routes.manifest_save(req(self.app, {"manifest": json.dumps(PROJECT_MANIFEST)}))
        self.assertEqual(out["summary"]["quizzes"], 1)
        self.assertTrue(self.build.manifest_path.exists())

        bad = dict(PROJECT_MANIFEST, pages=[], assignments=[], discussions=[], quizzes=[], modules=[],
                   syllabus_file=None)
        out = routes.manifest_save(req(self.app, {"manifest": json.dumps(bad)}))
        self.assertTrue(out["problems"])
        joined = " ".join(out["problems"])
        self.assertNotIn("manifest", joined.lower())

        self.assertEqual(routes.manifest_delete(req(self.app))["removed"], True)
        self.assertFalse(self.build.manifest_path.exists())
        self.assertIsNone(routes.manifest_get(req(self.app))["summary"])
        self.assertEqual(routes.manifest_delete(req(self.app))["removed"], False)

    def test_rubric_file_is_checked_saved_and_removed(self):
        with self.assertRaises(routing.HTTPError) as ctx:
            routes.rubrics_save(req(self.app, {"rubrics": json.dumps([{"title": "No criteria"}])}))
        self.assertEqual(ctx.exception.status, 400)
        problems = ctx.exception.extra["problems"]
        self.assertTrue(any("has no criteria" in p for p in problems), problems)
        self.assertTrue(any("which assignment" in p for p in problems), problems)
        self.assertFalse(self.build.rubrics_path.exists())

        good = [{"assignment": "Final", "title": "Final rubric",
                 "criteria": [{"description": "Gameplay", "points": 10,
                               "ratings": [{"description": "Good", "points": 10}]}]}]
        out = routes.rubrics_save(req(self.app, {"rubrics": json.dumps(good)}))
        self.assertEqual(out["count"], 1)
        self.assertEqual(routes.rubrics_get(req(self.app))["rubrics"][0]["title"], "Final rubric")
        self.assertTrue(routes.rubrics_delete(req(self.app))["removed"])
        self.assertEqual(routes.rubrics_get(req(self.app))["rubrics"], [])

    def test_the_remove_routes_are_registered(self):
        have = {(r.method, r.pattern) for r in routing.ROUTER.routes}
        for pat in ("/api/build/{cid}/manifest/delete", "/api/build/{cid}/rubrics/delete",
                    "/api/build/{cid}/drafts/{id}/again"):
            self.assertIn(("POST", pat), have)


# --------------------------------------------------- 4 assignment groups
class AssignmentGroups(Base):
    def assignment(self, group):
        return self.save(kind="assignment", title="Lab 3", group=group,
                         assignment={"points": 10, "submission_types": ["online_upload"]})

    def test_a_typo_names_the_new_group_in_the_question(self):
        self.assignment("Quizes")
        first, out = self.place_confirmed({"id": "d1"})
        self.assertIn("and create a new assignment group called 'Quizes'", first["sentence"])
        self.assertTrue(first["payload"]["new_group"])
        self.assertEqual(first["payload"]["group"], "Quizes")
        self.assertIn("new assignment group", first["detail"])
        self.assertIn(("create_group", "Quizes"), self.client.writes)
        self.assertIn("created a new assignment group called 'Quizes'", out["sentence"])

    def test_an_existing_group_matches_by_name_and_keeps_its_spelling(self):
        self.assignment("  quizzes ")
        first, _ = self.place_confirmed({"id": "d1"})
        self.assertNotIn("new assignment group", first["sentence"])
        self.assertIn("in the assignment group 'Quizzes'", first["sentence"])
        self.assertFalse(first["payload"]["new_group"])
        self.assertEqual(first["payload"]["group"], "Quizzes")
        self.assertNotIn("create_group", [w[0] for w in self.client.writes])
        self.assertEqual(self.build.draft("d1")["group"], "Quizzes")

    def test_groups_that_cannot_be_read_are_said_to_be_unchecked(self):
        self.assignment("Labs")

        def broken(cid):
            raise RuntimeError("Canvas HTTP 500")
        self.client.assignment_groups = broken
        with self.assertRaises(NeedsConfirm):
            self.place({"id": "d1"})
        gate = self.app.gates[-1]
        self.assertIn("could not be checked", gate["sentence"])
        self.assertFalse(gate["payload"]["group_checked"])

    def test_a_page_never_names_a_group(self):
        self.save(group="Quizes")
        with self.assertRaises(NeedsConfirm):
            self.place({"id": "d1"})
        self.assertNotIn("group", self.app.gates[-1]["sentence"])


# ------------------------------------------------------------ 5 modules
class TypedModules(Base):
    def test_a_typed_name_matches_an_existing_module(self):
        self.save(module=" week 9")
        first, out = self.place_confirmed({"id": "d1"})
        self.assertIn("in module 'Week 9'", first["sentence"])
        self.assertNotIn("new module", first["sentence"])
        self.assertEqual(first["payload"]["module_id"], 7)
        self.assertNotIn("create_module", [w[0] for w in self.client.writes])
        self.assertEqual([w[1] for w in self.client.writes if w[0] == "add_item"], [7])

    def test_a_missing_module_is_named_then_created(self):
        self.save(module="Week 10")
        first, out = self.place_confirmed({"id": "d1"})
        self.assertIn("and create a new module called 'Week 10'", first["sentence"])
        self.assertTrue(first["payload"]["new_module"])
        self.assertEqual(first["payload"]["module_name"], "Week 10")
        made = [w for w in self.client.writes if w[0] == "create_module"]
        self.assertEqual([w[1] for w in made], ["Week 10"])
        new_id = next(m["id"] for m in self.client._modules if m["name"] == "Week 10")
        self.assertEqual([w[1] for w in self.client.writes if w[0] == "add_item"], [new_id])
        self.assertEqual(self.build.draft("d1")["module_id"], new_id)
        self.assertTrue(out["placed"]["module_created"])
        self.assertIn("created a new module called 'Week 10'", out["sentence"])

    def test_modules_that_cannot_be_read_stop_before_any_write(self):
        self.save(module="Week 10")

        def broken(cid, include_items=False):
            raise RuntimeError("Canvas HTTP 500")
        self.client.modules = broken
        with self.assertRaises(ValueError) as ctx:
            self.place({"id": "d1"}, token="yes")
        self.assertIn("could not be checked", str(ctx.exception))
        self.assertEqual(self.client.writes, [])

    def test_place_module_creates_a_typed_module_from_the_command_line_too(self):
        client = FakeClient(modules=[{"id": 7, "name": "Week 9"}])
        out = place.place(client, "https://c", "1", {"kind": "page", "title": "Week 3: Loops", "html": GOOD_HTML},
                          module_name="WEEK 9")
        self.assertFalse(out["module_created"])
        self.assertEqual(out["module_id"], 7)
        out = place.place(client, "https://c", "1", {"kind": "page", "title": "Week 3: Loops", "html": GOOD_HTML},
                          module_name="Week 11")
        self.assertTrue(out["module_created"])

    def test_the_old_sentence_is_unchanged_without_a_target(self):
        d = {"kind": "page", "title": "Week 3: Loops"}
        self.assertEqual(place.sentence(d, "Week 3", 2, False, "IMT 1213"),
                         "Create the unpublished page 'Week 3: Loops' in module 'Week 3' at position 2 in "
                         "IMT 1213. Existing content is not touched.")


# ------------------------------------------------------------- the page
class PageSource(unittest.TestCase):
    def setUp(self):
        self.js = (REPO / "courseforge" / "web" / "js" / "content.js").read_text(encoding="utf-8")

    def test_the_plug_in_list_is_read_at_open_time(self):
        self.assertIn("Studio.buildTabs = Studio.buildTabs || [];", self.js)
        opener = self.js[self.js.index("async function openBuild"):self.js.index("function buildSyncBanner")]
        self.assertIn("Studio.buildTabs.filter(", opener)
        self.assertIn("entry.open(courseId, body, rest.slice(1))", opener)
        # Drafts, the registered tabs, then Course plan file, then Rubrics.
        self.assertLess(opener.index("'Drafts'"), opener.index("ext.map("))
        self.assertLess(opener.index("ext.map("), opener.index("'Course plan file'"))
        self.assertLess(opener.index("'Course plan file'"), opener.index("'Rubrics'"))

    def test_every_opening_paints_into_its_own_body(self):
        opener = self.js[self.js.index("async function openBuild"):self.js.index("function buildSyncBanner")]
        self.assertIn("document.createElement('div')", opener)
        self.assertIn("$('#areaBody').replaceChildren(body)", opener)
        for fn in ("buildHome", "buildForm", "buildReview", "buildManifest", "buildRubrics"):
            start = self.js.index(f"async function {fn}(")
            chunk = self.js[start:start + 1600]
            with self.subTest(fn=fn):
                self.assertIn("if (!body.isConnected) return;", chunk)

    def test_buildout_back_link(self):
        self.assertIn("← The course build", self.js)
        self.assertIn("/build/course", self.js)

    def test_plain_words_on_screen(self):
        for gone in ("Dry run", "dry run done", ">Manifest<", "label: 'Manifest'", "Push manifest",
                     "Push rubrics", "nothing pushed", "draft it again to place a second copy"):
            self.assertNotIn(gone, self.js, gone)
        for word in ("Check first", "A check only. Nothing has been sent to Canvas.", "Course plan file",
                     "Choose a file…", "Remove it", "Draft it again with Claude",
                     "Keep mine, save Claude's as a new draft", "Where it goes", "Move up", "Move down",
                     "Correct answer", "Save and re-check"):
            self.assertIn(word, self.js, word)

    def test_hub_says_course_plan_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = FakeApp(tmp, FakeClient())
            BuildDir(app.course_dir(CID), CID).save_manifest(PROJECT_MANIFEST)
            hub = routes.hub_status(app, CID)
        self.assertTrue(any(line.startswith("course plan file:") for line in hub["lines"]))
        self.assertEqual([a["label"] for a in hub["actions"]],
                         ["New draft", "Build a whole course", "Course plan file"])


if __name__ == "__main__":
    unittest.main()
