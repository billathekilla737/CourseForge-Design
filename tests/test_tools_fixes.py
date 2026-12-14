"""Tests for the Tools audit fixes. Standard library only, no network.

Run:  python -m unittest tests.test_tools_fixes

  - rolling back due dates puts every item back exactly, clearing the date on
    an item that had none, and the undo sentence says so
  - every tool that counts failures also names each item, what was tried and why
  - a quiz backup keeps question groups ("pick 5 of 20"), and when a group
    cannot be recreated says so instead of "copied and checked"
  - the course-menu result never shows an internal tab id
  - export asks first, from the page and from the Assistant
  - the policy lets a quiz's question groups through and nothing else called
    "groups"
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from courseforge import canvas_policy, confirm, ledger  # noqa: E402
from courseforge.courseops import due_dates, export_import, nav, quiz_backup  # noqa: E402
from courseforge.courseops import routes as tool_routes  # noqa: E402
from courseforge.routing import Request  # noqa: E402

from tests.test_courseops import FakeApp, FakeContent, allowing_gate  # noqa: E402


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)


# ================================================================ due dates
class DatesClient(FakeContent):
    """Stores due dates so a read back answers truthfully."""

    def __init__(self, dates, fail=(), **kw):
        super().__init__(**kw)
        self.dates = dict(dates)
        self.fail = set(fail)

    def update_assignment_content(self, course_id, assignment_id, **fields):
        if str(assignment_id) in self.fail:
            raise RuntimeError("Canvas said the assignment is locked for editing.")
        self.writes.append(("assignment", assignment_id, fields))
        # A form body: an empty value is how Canvas is told "no date".
        self.dates[str(assignment_id)] = fields["due_at"] or None
        return {"id": assignment_id}

    def get(self, path, **params):
        aid = path.rstrip("/").split("/")[-1]
        return {"id": aid, "due_at": self.dates.get(aid)}

    def update_quiz_content(self, course_id, quiz_id, **fields):
        if str(quiz_id) in self.fail:
            raise RuntimeError("Canvas said the quiz could not be saved.")
        self.writes.append(("quiz", quiz_id, fields))
        self.dates["q" + str(quiz_id)] = fields["due_at"]
        return {"id": quiz_id, "published": False, "due_at": fields["due_at"]}


def _rows(items, due="2026-09-01T04:59:00Z"):
    return [{"week": 1, "due_utc": due, "items": items}]


class DueDateUndoTest(_Base):
    def test_the_undo_clears_a_date_that_was_not_there_and_restores_one_that_was(self):
        client = DatesClient({"1": None, "2": "2026-08-20T04:59:00Z"})
        app = FakeApp(client, self.tmp.name)
        out = due_dates.apply(app, 101, _rows([
            {"kind": "assignment", "id": "1", "name": "Essay", "current": None},
            {"kind": "assignment", "id": "2", "name": "Lab", "current": "2026-08-20T04:59:00Z"},
            {"kind": "quiz", "id": "7", "name": "Quiz 1", "current": None},
        ]), allowing_gate([]))
        self.assertEqual(out["written"], 3)
        entry = ledger.read(app.course_dir(101))[0]
        body = entry["undo"]["body"]
        self.assertTrue(body["rollback"])
        items = {it["id"]: it for r in body["rows"] for it in r["items"]}
        self.assertEqual(set(items), {"1", "2", "7"})
        self.assertTrue(items["1"]["clear"])
        self.assertIsNone(items["1"]["to"])
        self.assertTrue(items["7"]["clear"])
        self.assertEqual(items["2"]["to"], "2026-08-20T04:59:00Z")

        # Replay the stored body alone, the way Roll back does.
        seen = []
        back = due_dates.apply(app, 101, body["rows"], allowing_gate(seen),
                               rollback=body["rollback"])
        self.assertEqual(back["written"], 3)
        self.assertIsNone(client.dates["1"])
        self.assertIsNone(client.dates["q7"])
        self.assertEqual(client.dates["2"], "2026-08-20T04:59:00Z")
        sentence = seen[0]["sentence"]
        self.assertIn("clear the due date on 2 items", sentence)
        self.assertIn("move 1 back", sentence)
        # Canvas is told "no date" in the shape each endpoint understands.
        self.assertIn(("assignment", "1", {"due_at": ""}), client.writes)
        self.assertIn(("quiz", "7", {"due_at": None}), client.writes)

    def test_a_clear_row_for_an_item_that_already_has_no_date_writes_nothing(self):
        writes = due_dates.build_writes(_rows([
            {"kind": "assignment", "id": "1", "current": None, "to": None, "clear": True}]))
        self.assertEqual(writes, [])

    def test_the_forward_sentence_says_items_without_a_date_come_back_too(self):
        client = DatesClient({"1": None})
        app = FakeApp(client, self.tmp.name)
        seen = []
        due_dates.apply(app, 101, _rows([{"kind": "assignment", "id": "1", "name": "Essay",
                                          "current": None}]), allowing_gate(seen))
        self.assertIn("rolled back", seen[0]["sentence"])
        self.assertIn("no due date", seen[0]["detail"][0]["from"])

    def test_a_failed_date_is_named_with_what_was_tried_and_why(self):
        client = DatesClient({"1": None, "2": None}, fail={"2"})
        app = FakeApp(client, self.tmp.name)
        out = due_dates.apply(app, 101, _rows([
            {"kind": "assignment", "id": "1", "name": "Essay", "current": None},
            {"kind": "assignment", "id": "2", "name": "Lab", "current": None},
        ]), allowing_gate([]))
        self.assertEqual(out["failed"], 1)
        self.assertEqual(len(out["failures"]), 1)
        f = out["failures"][0]
        self.assertIn("Lab", f["title"])
        self.assertIn("set the due date", f["attempted"])
        self.assertIn("locked for editing", f["reason"])
        self.assertNotIn("RuntimeError", f["reason"])
        # Only what changed is in the undo.
        body = ledger.read(app.course_dir(101))[0]["undo"]["body"]
        ids = [it["id"] for r in body["rows"] for it in r["items"]]
        self.assertEqual(ids, ["1"])


# ===================================================================== nav
class NavClient(FakeContent):
    def __init__(self, fail=(), **kw):
        super().__init__(**kw)
        self.fail = set(fail)

    def update_tab(self, course_id, tab_id, hidden=None, position=None):
        if tab_id in self.fail:
            raise RuntimeError("Canvas refused to change that tab.")
        return super().update_tab(course_id, tab_id, hidden, position)


TABS = [
    {"id": "home", "label": "Home", "position": 1, "hidden": False},
    {"id": "modules", "label": "Modules", "position": 2, "hidden": False},
    {"id": "context_external_tool_999", "label": "Zoom", "position": 3, "hidden": False},
    {"id": "context_external_tool_555", "position": 4, "hidden": False},
    {"id": "settings", "label": "Settings", "position": 9, "hidden": False},
]


def _screen_text(out) -> str:
    """Every string the page puts on screen from a nav result."""
    bits = [*out.get("visible_after", []), *out.get("visible_now", []),
            *out.get("dropped_labels", []), *(out.get("visible_after_live") or [])]
    for r in out.get("rows", []) + out.get("results", []):
        bits += [r.get("label") or "", r.get("note") or ""]
    for f in out.get("failures") or []:
        bits += [f["title"], f["attempted"], f["reason"]]
    return " | ".join(bits)


class NavFixesTest(_Base):
    def test_no_internal_tab_id_reaches_the_screen(self):
        client = NavClient(tabs=[dict(t) for t in TABS])
        app = FakeApp(client, self.tmp.name)
        keep = ["home", "context_external_tool_382357", "announcements", "modules"]
        plan = nav.read_plan(app, 101, keep)
        text = _screen_text(plan) + nav.sentence_for(plan, "Test course")
        self.assertNotIn("context_external_tool", text)
        self.assertIn("an added tool", plan["dropped_labels"])
        self.assertIn("Announcements", plan["dropped_labels"])
        # The ids stay in the data.
        self.assertIn("context_external_tool_382357", plan["dropped"])
        labels = {r["id"]: r["label"] for r in plan["rows"]}
        self.assertEqual(labels["context_external_tool_999"], "Zoom")
        self.assertEqual(labels["context_external_tool_555"], "an added tool")

        out = nav.apply(app, 101, keep, allowing_gate([]))
        self.assertNotIn("context_external_tool", _screen_text(out))
        self.assertNotIn("context_external_tool", ledger.read(app.course_dir(101))[0]["sentence"])

    def test_a_tab_that_did_not_change_is_named_with_the_reason(self):
        client = NavClient(fail={"context_external_tool_999"}, tabs=[dict(t) for t in TABS])
        app = FakeApp(client, self.tmp.name)
        out = nav.apply(app, 101, ["home", "modules"], allowing_gate([]))
        self.assertEqual(out["failed"], 1)
        f = out["failures"][0]
        self.assertEqual(f["title"], "Zoom (an added tool)")
        self.assertEqual(f["attempted"], "hide it")
        self.assertIn("refused to change that tab", f["reason"])
        self.assertNotIn("context_external_tool", _screen_text(out))


# ============================================================= quiz backup
class GroupClient(FakeContent):
    """Classic Quiz groups: quiz_group_id on questions, one GET per group."""

    def __init__(self, groups, fail_groups=False, fail_question=None, **kw):
        super().__init__(**kw)
        self.groups = {str(k): dict(v) for k, v in groups.items()}
        self.fail_groups = fail_groups
        self.fail_question = fail_question
        self.created_groups = []

    def quiz_group(self, course_id, quiz_id, group_id):
        g = self.groups.get(str(group_id))
        if g is None:
            raise RuntimeError("Canvas could not find that question group.")
        return dict(g)

    def create_quiz_group(self, course_id, quiz_id, name, pick_count, question_points=None):
        if self.fail_groups:
            raise RuntimeError("Canvas would not create the question group.")
        gid = 5000 + len(self.created_groups)
        g = {"id": gid, "quiz_id": quiz_id, "name": name, "pick_count": pick_count,
             "question_points": question_points}
        self.created_groups.append(g)
        self.groups[str(gid)] = g
        return dict(g)

    def create_quiz_question(self, course_id, quiz_id, question):
        if self.fail_question and question.get("question_name") == self.fail_question:
            raise RuntimeError("Canvas rejected the answer list.")
        return super().create_quiz_question(course_id, quiz_id, question)


def _grouped_quiz():
    qs = [{"id": i, "question_name": f"Pool {i}", "question_type": "true_false_question",
           "points_possible": 2, "quiz_group_id": 77,
           "answers": [{"text": "True", "weight": 100}, {"text": "False", "weight": 0}]}
          for i in range(1, 21)]
    qs.append({"id": 99, "question_name": "Essay", "question_type": "essay_question",
               "points_possible": 10})
    return {"quizzes": [{"id": 50, "title": "Midterm", "published": True, "points_possible": 20}],
            "questions": {"50": qs}}


class QuizGroupTest(_Base):
    def test_groups_are_recreated_and_their_questions_go_inside_them(self):
        client = GroupClient({77: {"id": 77, "name": "Pool", "pick_count": 5, "question_points": 2}},
                             **_grouped_quiz())
        app = FakeApp(client, self.tmp.name)
        seen = []
        entry = quiz_backup.backup(app, 101, 50, allowing_gate(seen))
        self.assertEqual(len(client.created_groups), 1)
        made = client.created_groups[0]
        self.assertEqual((made["name"], made["pick_count"], made["question_points"]), ("Pool", 5, 2))
        grouped = [q for q in client.created_questions if q.get("quiz_group_id") == made["id"]]
        self.assertEqual(len(grouped), 20)
        essay = [q for q in client.created_questions if q.get("question_name") == "Essay"][0]
        self.assertNotIn("quiz_group_id", essay)
        self.assertEqual(entry["groups_source"], 1)
        self.assertEqual(entry["groups_copy"], 1)
        self.assertEqual(entry["points_source"], 20)      # 5 x 2 + 10
        self.assertEqual(entry["points_copy"], 20)
        self.assertTrue(entry["ok"], entry["warnings"])
        self.assertIn("pick 5 of 20", seen[0]["sentence"])
        self.assertIn("1 question group kept", ledger.read(app.course_dir(101))[0]["sentence"])

    def test_a_group_that_cannot_be_recreated_is_reported_never_checked(self):
        client = GroupClient({77: {"id": 77, "name": "Pool", "pick_count": 5, "question_points": 2}},
                             fail_groups=True, **_grouped_quiz())
        app = FakeApp(client, self.tmp.name)
        entry = quiz_backup.backup(app, 101, 50, allowing_gate([]))
        self.assertFalse(entry["ok"])
        self.assertEqual(entry["groups_flattened"], 1)
        text = " ".join(entry["warnings"])
        self.assertIn("1 question group was copied as fixed questions", text)
        self.assertIn("asks all 20 where the original picks 5", text)
        self.assertTrue(any("Pool" in f["title"] and "would not create" in f["reason"]
                            for f in entry["failures"]))
        sentence = ledger.read(app.course_dir(101))[0]["sentence"]
        self.assertIn("copied as fixed questions", sentence)
        self.assertNotIn("checked", sentence)

    def test_a_group_whose_pick_count_differs_in_the_copy_is_caught(self):
        class Drift(GroupClient):
            def create_quiz_group(self, *a, **kw):
                g = super().create_quiz_group(*a, **kw)
                self.groups[str(g["id"])]["pick_count"] = 20
                return g
        client = Drift({77: {"id": 77, "name": "Pool", "pick_count": 5, "question_points": 2}},
                       **_grouped_quiz())
        entry = quiz_backup.backup(FakeApp(client, self.tmp.name), 101, 50, allowing_gate([]))
        self.assertFalse(entry["ok"])
        self.assertTrue(any("picks 20 in the copy, 5 in the original" in w for w in entry["warnings"]))

    def test_a_question_that_did_not_copy_is_named_with_the_reason(self):
        client = GroupClient({77: {"id": 77, "name": "Pool", "pick_count": 5, "question_points": 2}},
                             fail_question="Essay", **_grouped_quiz())
        entry = quiz_backup.backup(FakeApp(client, self.tmp.name), 101, 50, allowing_gate([]))
        self.assertFalse(entry["ok"])
        f = [f for f in entry["failures"] if "Essay" in f["title"]][0]
        self.assertIn("copy it into the backup", f["attempted"])
        self.assertIn("rejected the answer list", f["reason"])


# ========================================================== import, clone
class ImportClient(FakeContent):
    """Course 555 holds 5 pages and 2 quizzes; course 101 is empty until the
    copy runs, then holds what `landed` says."""

    def __init__(self, landed, issues=(), **kw):
        super().__init__(**kw)
        self.landed = landed
        self.issues = list(issues)
        self.copies = 0

    def course_counts(self, course_id):
        if str(course_id) == "555":
            return {"pages": 5, "quizzes": 2}
        return dict(self.landed) if self.copies else {"pages": 0, "quizzes": 0}

    def start_course_copy(self, dest_id, source_id):
        self.copies += 1
        return {"id": 31}

    def wait_migration(self, dest_id, mig_id, timeout_s=0, progress=None):
        return {"workflow_state": "completed"}

    def migration_issues(self, dest_id, mig_id):
        return list(self.issues)


class ImportFailuresTest(_Base):
    def test_what_did_not_come_across_is_named(self):
        client = ImportClient({"pages": 3, "quizzes": 2},
                              issues=[{"issue_type": "error", "description": "Quiz Midterm",
                                       "error_message": "The quiz could not be converted."},
                                      {"issue_type": "warning", "description": "A link"}])
        app = FakeApp(client, self.tmp.name)
        out = export_import.import_course(app, 101, source_course_id=555, apply=True,
                                          gate=allowing_gate([]))
        failures = out["result"]["failures"]
        titles = [f["title"] for f in failures]
        self.assertIn("Quiz Midterm", titles)
        self.assertIn("Pages", titles)
        self.assertNotIn("Quizzes", titles)
        pages = [f for f in failures if f["title"] == "Pages"][0]
        self.assertIn("copy 5 pages", pages["attempted"])
        self.assertIn("Only 3 arrived", pages["reason"])
        self.assertNotIn("A link", titles)                # a warning is not a failure
        self.assertIn("did not come across", ledger.read(app.course_dir(101))[0]["sentence"])

    def test_a_clean_import_lists_nothing(self):
        client = ImportClient({"pages": 5, "quizzes": 2})
        out = export_import.import_course(FakeApp(client, self.tmp.name), 101, source_course_id=555,
                                          apply=True, gate=allowing_gate([]))
        self.assertEqual(out["result"]["failures"], [])


# =================================================================== export
class ExportClient(FakeContent):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.started = 0

    def start_export(self, course_id, export_type):
        self.started += 1
        return {"id": 8, "workflow_state": "created"}

    def wait_export(self, course_id, export_id, timeout_s=0, progress=None):
        return {"id": export_id, "workflow_state": "exported"}

    def download_export(self, info, dest):
        Path(dest).write_bytes(b"x" * 2048)
        return Path(dest)


class _Store:
    def courses(self):
        return [{"id": 101, "name": "Test course"}]


class ExportApp(FakeApp):
    def __init__(self, client, root):
        super().__init__(client, root)
        self.confirm = confirm.ConfirmGate()
        self.store = _Store()

    def _gate(self, kind, payload, summary, token, detail="", what="this"):
        self.confirm.require(kind, payload, summary, token, detail)


class ExportGateTest(_Base):
    def _req(self, app, body):
        return Request(app=app, handler=None, method="POST", path="/api/tools/101/export",
                       params={"cid": "101"}, query={}, body=body)

    def test_export_refuses_without_a_confirm_and_runs_with_one(self):
        client = ExportClient()
        app = ExportApp(client, self.tmp.name)
        start = tool_routes.export(self._req(app, {"type": "common_cartridge"}))
        with self.assertRaises(confirm.ConfirmRequired) as cm:
            start.fn(lambda *a, **k: None)
        self.assertEqual(client.started, 0)
        asked = cm.exception
        self.assertIn("Ask Canvas to package a copy of Test course and save it on this computer.",
                      asked.summary)
        self.assertIn("Nothing in the course changes.", asked.summary)

        start = tool_routes.export(self._req(app, {"type": "common_cartridge",
                                                   "confirm": asked.token}))
        out = start.fn(lambda *a, **k: None)
        self.assertEqual(client.started, 1)
        self.assertTrue(out["export"]["name"].endswith(".imscc"))
        # Not a change to the course, so not in the ledger of changes.
        self.assertEqual(ledger.read(app.course_dir(101)), [])

    def test_the_module_will_not_export_without_a_gate(self):
        app = FakeApp(ExportClient(), self.tmp.name)
        with self.assertRaises(ValueError):
            export_import.export_course(app, 101)

    def test_the_assistant_asks_before_an_export_and_lets_the_check_run(self):
        from courseforge.assistant import gate
        asked = gate.classify("Bash", {"command": "python -m courseforge course export --course 101 --apply"},
                              self.tmp.name)
        self.assertEqual(asked["decision"], "ask")
        blob = json.dumps(asked)
        self.assertIn("package a copy of course 101", blob)
        self.assertIn("Nothing in the course changes", blob)
        free = gate.classify("Bash", {"command": "python -m courseforge course export --course 101"},
                             self.tmp.name)
        self.assertEqual(free["decision"], "allow")


# =================================================================== policy
class QuizGroupPolicyTest(unittest.TestCase):
    def ok(self, method, path):
        canvas_policy.check_scope("content", method, "https://x.instructure.com/api/v1" + path)

    def refused(self, method, path):
        with self.assertRaises(canvas_policy.PolicyDenied):
            canvas_policy.check_scope("content", method, "https://x.instructure.com/api/v1" + path)

    def test_a_quiz_question_group_is_reachable(self):
        self.ok("GET", "/courses/1/quizzes/2/groups/3")
        self.ok("POST", "/courses/1/quizzes/2/groups")

    def test_student_groups_are_still_refused(self):
        for path in ("/courses/1/groups", "/groups/5/users", "/groups/5", "/groups/5/memberships",
                     "/courses/1/group_categories", "/group_categories/4/groups",
                     "/courses/1/quizzes/2/groups/3/users", "/courses/1/quizzes/2/groups/3/memberships",
                     "/courses/1/quizzes/2/groups/3/reorder", "/users/self/groups",
                     "/courses/1/quizzes/2/groups?include[]=users",
                     "/courses/1/quizzes/2/groups/3?per_page=100",
                     "/courses/1/quizzes/%32/groups/3/users",
                     "/courses/x/quizzes/2/groups", "/accounts/1/groups"):
            self.refused("GET", path)

    def test_a_question_group_cannot_be_changed_or_deleted_through_the_rule(self):
        self.refused("PUT", "/courses/1/quizzes/2/groups/3")
        self.refused("DELETE", "/courses/1/quizzes/2/groups/3")


if __name__ == "__main__":
    unittest.main()
