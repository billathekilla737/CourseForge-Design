"""Taking a build-out back out of Canvas (content/unsend.py).

unittest, no network, no model call. Uses the fixtures of test_buildout.

    python -m unittest tests.test_unsend -v
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from courseforge import ledger  # noqa: E402
from courseforge.content import buildout, generate, state as statemod, unsend  # noqa: E402
from courseforge.routing import HTTPError  # noqa: E402
from tests.test_buildout import REPO, Base, Canvas  # noqa: E402

DELETES = ("delete_module", "delete_item", "delete_page", "delete_assignment",
           "delete_discussion", "delete_quiz")


class DeletingCanvas(Canvas):
    """The fake Canvas, with the deletes, and pages that say whether they are published."""

    # Real Canvas always says when a page or an assignment was last changed.
    # This fake says "long ago" unless a test sets a time, or sets NO_TIME to
    # play a Canvas that left it out.
    LONG_AGO = "2020-01-01T00:00:00Z"
    NO_TIME = object()

    def _when(self, row):
        t = row.get("updated_at", self.LONG_AGO)
        return {} if t is self.NO_TIME else {"updated_at": t or self.LONG_AGO}

    def pages(self, cid):
        return [{"url": u, "title": p.get("title"), "page_id": p.get("page_id"),
                 "published": bool(p.get("published")), "front_page": bool(p.get("front_page")),
                 **self._when(p)}
                for u, p in self._pages.items()]

    def assignments_content(self, cid):
        """With the assignment Canvas keeps behind every marked quiz, and a time on each."""
        rows = [dict(a) for a in super().assignments_content(cid)]
        have = {a.get("quiz_id") for a in rows}
        for q in self._quizzes:
            if q["id"] not in have:
                rows.append({"id": 900000 + int(q["id"]), "name": q.get("title"), "quiz_id": q["id"],
                             "published": bool(q.get("published")),
                             **({"updated_at": q["assignment_updated_at"]} if q.get("assignment_updated_at") else {})})
        out = []
        for a in rows:
            t = self._when(a)
            a.pop("updated_at", None)
            out.append({**a, **t})
        return out

    def create_discussion(self, cid, title, message, published=False, assignment=None, **extra):
        d = super().create_discussion(cid, title, message, published, assignment, **extra)
        if d.get("assignment"):                   # Canvas lists a graded discussion's assignment too
            self._assignments.append({"id": d["assignment"]["id"], "name": title, "published": published,
                                      "discussion_topic": {"id": d["id"]}})
        return d

    def delete_page(self, cid, slug):
        self._pages.pop(slug)
        self.writes.append(("delete_page", slug))

    def delete_assignment(self, cid, aid):
        self._assignments = [a for a in self._assignments if a["id"] != aid]
        self.writes.append(("delete_assignment", aid))

    def delete_discussion(self, cid, tid):
        self._discussions = [d for d in self._discussions if d["id"] != tid]
        self.writes.append(("delete_discussion", tid))

    def delete_quiz(self, cid, qid):
        self._quizzes = [q for q in self._quizzes if q["id"] != qid]
        self._assignments = [a for a in self._assignments if a.get("quiz_id") != qid]
        self.writes.append(("delete_quiz", qid))

    def delete_module(self, cid, mid):
        super().delete_module(cid, mid)
        self._items.pop(mid, None)

    def delete_module_item(self, cid, mid, iid):
        self._items[mid] = [i for i in self._items.get(mid, []) if i["id"] != iid]
        self.writes.append(("delete_item", mid, iid))

    def published(self, kind, title):
        """Mark one item published, as if someone did it in Canvas."""
        if kind == "page":
            next(p for p in self._pages.values() if p.get("title") == title)["published"] = True
        else:
            rows = {"quiz": self._quizzes, "assignment": self._assignments, "discussion": self._discussions}[kind]
            next(r for r in rows if (r.get("title") or r.get("name")) == title)["published"] = True

    def handed_in(self, quiz_title):
        """Work handed in to a quiz: Canvas marks its assignment, nothing else is read."""
        q = next(x for x in self._quizzes if x.get("title") == quiz_title)
        self._assignments.append({"id": self._id(), "name": quiz_title, "quiz_id": q["id"], "published": False,
                                  "has_submitted_submissions": True})


class UnsendBase(Base):
    def setUp(self):
        super().setUp()
        self.canvas = self.app.content = DeletingCanvas()
        self.gates = []
        self.app._gate = self._gate
        self.app.cfg.base_url = "https://canvas.example.edu"

    def _gate(self, kind, payload, sentence, token, detail="", what=""):
        self.gates.append({"kind": kind, "sentence": sentence, "token": token, "detail": detail,
                           "writes_before": len(self.canvas.writes)})

    def send(self, **kw):
        return buildout.send(self.app, 101, self.gate, None, client=self.canvas, **kw)

    def take_back(self, send_id=None):
        return unsend.unsend(self.app, 101, send_id, self.gate, None, client=self.canvas)

    def skeleton(self):
        self.plan()
        self.write()
        return self.send()

    def deletes(self):
        return [w for w in self.canvas.writes if w[0] in DELETES]

    def entries(self):
        return unsend.sends(self.build)


class TakingItBack(UnsendBase):
    def test_a_skeleton_sent_and_taken_back_leaves_the_course_as_it_was(self):
        before = {"pages": dict(self.canvas._pages), "syllabus": self.canvas.syllabus}
        out = self.skeleton()
        self.assertEqual(len(self.canvas.modules(101)), 17)
        self.canvas.writes.clear()
        back = self.take_back(out["send_id"])
        self.assertTrue(back["applied"])
        self.assertTrue(back["undone"])
        self.assertEqual(back["failures"], [])
        self.assertEqual(back["left"], [])
        self.assertNotIn("problems", back)
        self.assertEqual(self.canvas.modules(101), [])
        self.assertEqual(self.canvas._pages, before["pages"])
        self.assertEqual(self.canvas._quizzes, [])
        self.assertEqual(self.canvas.syllabus, before["syllabus"])      # empty, as it was
        # Module items and modules before the content they point at.
        kinds = [w[0] for w in self.deletes()]
        last_module = max(i for i, k in enumerate(kinds) if k in ("delete_module", "delete_item"))
        first_content = min(i for i, k in enumerate(kinds) if k not in ("delete_module", "delete_item"))
        self.assertLess(last_module, first_content)
        self.assertEqual(kinds.count("delete_module"), 17)
        # This computer agrees with Canvas.
        plan = buildout.load(self.build)
        self.assertEqual(plan["sent"], {})
        self.assertTrue(all(not d.get("placed") for d in self.build.drafts()))
        st = statemod.load(self.build)
        self.assertEqual((st["pages"], st["quizzes"], st["buildout_modules"], st["buildout_syllabus"]),
                         ({}, {}, {}, False))
        counts = buildout.status(self.app, 101)["counts"]
        self.assertEqual((counts["in_canvas"], counts["written"]), (0, 3))
        self.assertTrue(self.entries()[-1]["undone_at"])
        # The pieces stay written: nothing on this computer was deleted.
        self.assertEqual(len(self.build.drafts()), 3)
        self.assertTrue(list(self.build.backups_dir.glob("syllabus-*.html")))
        # And it can go in again.
        self.canvas.writes.clear()
        again = self.send()
        self.assertTrue(again["applied"])
        self.assertEqual(len(self.canvas.modules(101)), 17)

    def test_the_sentence_says_what_goes_what_stays_and_that_the_instructors_work_is_not_touched(self):
        out = self.skeleton()
        p = unsend.unsend_plan(self.app, 101, out["send_id"], self.canvas)
        s = p["sentence"]
        self.assertIn("delete 1 page and 1 quiz it created, each still unpublished with nothing handed in", s)
        self.assertIn("delete 17 modules it created", s)
        self.assertIn("empty the syllabus it wrote into a course that had none", s)
        self.assertIn("Nothing the instructor made is", s)
        self.assertNotIn("_syllabus_body", unsend.public(p))

    def test_a_published_item_and_one_with_work_handed_in_are_left_and_named(self):
        out = self.skeleton()
        self.canvas.published("page", "Start Here")
        self.canvas.handed_in("Syllabus Quiz")
        back = self.take_back(out["send_id"])
        left = {x["title"]: x["reason"] for x in back["left"] if x["kind"] != "module"}
        self.assertIn("published", left["Start Here"])
        self.assertIn("handed in", left["Syllabus Quiz"])
        self.assertIn("start-here", self.canvas._pages)
        self.assertEqual(len(self.canvas._quizzes), 1)
        # Their module keeps them, so it stays and is named; the empty weeks go.
        names = [m["name"] for m in self.canvas.modules(101)]
        self.assertEqual(names, ["Start Here"])
        self.assertIn("still holds 2 items", next(x["reason"] for x in back["left"] if x["kind"] == "module"))
        self.assertTrue(back["problems"])                   # not a clean success
        self.assertFalse(any(w[0] == "delete_item" for w in self.canvas.writes))
        # What stays is still marked as in Canvas here.
        sent = buildout.load(self.build)["sent"]
        self.assertIn("start-here", sent)
        self.assertIn("syllabus-quiz", sent)
        self.assertNotIn("syllabus", sent)

    def test_something_changed_in_canvas_since_is_left(self):
        out = self.skeleton()
        self.canvas._pages["start-here"]["updated_at"] = "2999-01-01T00:00:00Z"
        p = unsend.unsend_plan(self.app, 101, out["send_id"], self.canvas)
        row = next(r for r in p["rows"] if r["key"] == "start-here")
        self.assertEqual(row["action"], "leave")
        self.assertIn("changed in Canvas", row["reason"])

    def test_a_replaced_item_is_left(self):
        self.skeleton()
        d = next(x for x in self.build.drafts() if x["buildout"]["key"] == "start-here")
        generate.update_draft(self.build, d["id"], {"html": d["html"].replace("Why loops", "Welcome")})
        second = self.send()
        entry = self.entries()[-1]
        self.assertEqual([(i["key"], i["action"]) for i in entry["items"]], [("start-here", "replace")])
        self.canvas.writes.clear()
        back = self.take_back(second["send_id"])
        self.assertEqual(self.deletes(), [])
        self.assertIn("start-here", self.canvas._pages)
        why = next(x["reason"] for x in back["left"] if x["title"] == "Start Here")
        self.assertIn("earlier version was not kept", why)
        self.assertTrue(back["undone"])
        # Now the first can be taken back, and that one created the page.
        back = self.take_back(self.entries()[0]["id"])
        self.assertNotIn("start-here", self.canvas._pages)

    def test_a_module_with_something_of_the_instructors_keeps_it_and_only_this_sends_items_come_out(self):
        out = self.skeleton()
        start = next(m for m in self.canvas.modules(101) if m["name"] == "Start Here")
        theirs = {"id": 5, "type": "Page", "page_url": "their-own-page", "title": "Their page"}
        self.canvas._items[start["id"]].append(theirs)
        ours = [i["id"] for i in self.canvas._items[start["id"]] if i is not theirs]
        back = self.take_back(out["send_id"])
        self.assertEqual([m["name"] for m in self.canvas.modules(101)], ["Start Here"])
        self.assertEqual(self.canvas._items[start["id"]], [theirs])
        self.assertEqual(sorted(w[2] for w in self.canvas.writes if w[0] == "delete_item"), sorted(ours))
        self.assertIn("did not put there", next(x["reason"] for x in back["left"] if x["kind"] == "module"))
        self.assertNotIn(("delete_module", start["id"]), self.canvas.writes)
        self.assertNotIn("start-here", self.canvas._pages)
        # The module that stays is still known here as the build-out's.
        self.assertIn("start", statemod.load(self.build)["buildout_modules"])

    def test_a_renamed_module_gets_its_name_back_and_an_older_send_under_it_is_refused(self):
        first = self.skeleton()
        self.plan(topics="Variables")
        self.write()
        second = self.send()
        week1 = next(m for m in self.canvas.modules(101) if m["name"].startswith("Week 1"))
        self.assertEqual(week1["name"], "Week 1 (Aug 24 - 28): Variables")
        # The first send is under the second: refused, with nothing read or written.
        self.canvas.writes.clear()
        with self.assertRaises(ValueError) as ctx:
            self.take_back(first["send_id"])
        self.assertIn("Take the later one back first", str(ctx.exception))
        self.assertEqual(self.canvas.writes, [])
        back = self.take_back(second["send_id"])
        self.assertIn(("update_module", week1["id"], "Week 1 (Aug 24 - 28)"), self.canvas.writes)
        self.assertEqual(self.deletes(), [])
        self.assertTrue(back["undone"])
        self.assertEqual(next(m for m in self.canvas.modules(101) if m["id"] == week1["id"])["name"],
                         "Week 1 (Aug 24 - 28)")
        # Now the first one can go.
        self.take_back(first["send_id"])
        self.assertEqual(self.canvas.modules(101), [])

    def test_the_syllabus_is_restored_from_its_copy(self):
        self.canvas.syllabus = "<p>" + "The instructor's own full syllabus sentence. " * 10 + "</p>"
        theirs = self.canvas.syllabus
        self.plan()
        self.write()
        out = self.send(replace_syllabus=True)
        self.assertNotEqual(self.canvas.syllabus, theirs)
        self.assertTrue(self.entries()[-1]["syllabus"]["replaced"])
        self.take_back(out["send_id"])
        self.assertEqual(self.canvas.syllabus, theirs)

    def test_the_syllabus_is_left_when_its_copy_is_gone(self):
        self.canvas.syllabus = "<p>" + "The instructor's own full syllabus sentence. " * 10 + "</p>"
        self.plan()
        self.write()
        out = self.send(replace_syllabus=True)
        for f in self.build.backups_dir.glob("syllabus-*.html"):
            f.unlink()
        back = self.take_back(out["send_id"])
        self.assertIn("no longer on this computer",
                      next(x["reason"] for x in back["left"] if x["kind"] == "syllabus"))
        self.assertFalse(any(w[0] == "update_course" for w in self.canvas.writes[-5:]))

    def test_the_syllabus_is_cleared_when_it_was_written_into_an_empty_course(self):
        self.canvas.syllabus = ""
        out = self.skeleton()
        self.assertTrue(self.canvas.syllabus)
        p = unsend.unsend_plan(self.app, 101, out["send_id"], self.canvas)
        self.assertEqual(p["syllabus"]["action"], "clear")
        self.assertIn("empty the syllabus", p["sentence"])
        self.take_back(out["send_id"])
        self.assertEqual(self.canvas.syllabus, "")
        self.assertFalse(statemod.load(self.build)["buildout_syllabus"])

    def test_the_syllabus_changed_in_canvas_since_is_left(self):
        out = self.skeleton()
        self.canvas.syllabus = "<p>The instructor rewrote it in Canvas.</p>"
        back = self.take_back(out["send_id"])
        self.assertEqual(self.canvas.syllabus, "<p>The instructor rewrote it in Canvas.</p>")
        self.assertIn("changed in Canvas", next(x["reason"] for x in back["left"] if x["kind"] == "syllabus"))


class WorkedOnSince(UnsendBase):
    """Found in review: Canvas's quiz and discussion lists carry no "last
    changed" time, so an instructor's edits to one were invisible and it was
    deleted. The assignment behind it answers now, and no time at all means it
    stays."""

    def test_a_quiz_the_instructor_worked_on_after_it_went_in_is_kept(self):
        out = self.skeleton()
        self.canvas._quizzes[0]["assignment_updated_at"] = "2999-01-01T00:00:00Z"   # questions added later
        p = unsend.unsend_plan(self.app, 101, out["send_id"], self.canvas)
        row = next(r for r in p["rows"] if r["kind"] == "quiz")
        self.assertEqual(row["action"], "leave")
        self.assertIn("changed in Canvas after it went in", row["reason"])
        self.assertIn(row["title"], p["sentence"])                    # and the confirmation names it
        self.take_back(out["send_id"])
        self.assertEqual(len(self.canvas._quizzes), 1)
        self.assertNotIn("delete_quiz", [w[0] for w in self.canvas.writes])

    def test_an_item_canvas_gives_no_time_for_is_kept(self):
        out = self.skeleton()
        for page in self.canvas._pages.values():
            page["updated_at"] = DeletingCanvas.NO_TIME
        p = unsend.unsend_plan(self.app, 101, out["send_id"], self.canvas)
        pages = [r for r in p["rows"] if r["kind"] == "page"]
        self.assertTrue(pages)
        self.assertTrue(all(r["action"] == "leave" and r["reason"] == unsend.NO_TIME for r in pages), pages)

    def test_a_send_stays_open_when_canvas_did_not_answer_fully(self):
        """Left for a reason that may pass must not close the send for good."""
        out = self.skeleton()
        full = self.canvas.pages
        self.canvas.pages = lambda cid: [{k: v for k, v in pg.items() if k != "published"} for pg in full(cid)]
        back = self.take_back(out["send_id"])
        self.assertFalse(back["undone"])
        self.assertFalse(self.entries()[-1].get("undone_at"))
        self.assertTrue(any(x["reason"] == unsend.NOT_SAID for x in back["left"]))
        self.canvas.pages = full                                      # Canvas answers properly the next time
        again = self.take_back(out["send_id"])
        self.assertTrue(again["undone"])
        self.assertTrue(self.entries()[-1].get("undone_at"))


class TheGuards(UnsendBase):
    def test_the_gate_is_asked_before_anything_is_deleted(self):
        out = self.skeleton()
        self.canvas.writes.clear()

        def refuse(payload, sentence, detail):
            raise PermissionError(sentence)
        with self.assertRaises(PermissionError) as ctx:
            unsend.unsend(self.app, 101, out["send_id"], refuse, None, client=self.canvas)
        self.assertEqual(self.canvas.writes, [])
        self.assertIn("Take the build-out of", str(ctx.exception))
        self.assertFalse(self.entries()[-1].get("undone_at"))
        self.assertTrue(buildout.load(self.build)["sent"])

    def test_a_second_undo_of_the_same_send_is_refused(self):
        out = self.skeleton()
        self.take_back(out["send_id"])
        self.canvas.writes.clear()
        with self.assertRaises(ValueError) as ctx:
            self.take_back(out["send_id"])
        self.assertIn("already taken back", str(ctx.exception))
        self.assertEqual(self.canvas.writes, [])

    def test_a_send_with_no_record_is_refused(self):
        self.skeleton()
        with self.assertRaises(ValueError) as ctx:
            self.take_back("nosuchsend")
        self.assertIn("no record", str(ctx.exception))

    def test_the_check_changes_nothing(self):
        out = self.skeleton()
        self.canvas.writes.clear()
        before = (json.dumps(self.entries()), json.dumps(statemod.load(self.build), sort_keys=True),
                  json.dumps(buildout.load(self.build)["sent"], sort_keys=True))
        p = unsend.unsend_plan(self.app, 101, out["send_id"], self.canvas)
        self.assertEqual(p["counts"]["delete"], 2)
        self.assertEqual(self.canvas.writes, [])
        after = (json.dumps(self.entries()), json.dumps(statemod.load(self.build), sort_keys=True),
                 json.dumps(buildout.load(self.build)["sent"], sort_keys=True))
        self.assertEqual(before, after)

    def test_a_failure_is_named_and_the_send_stays_open_to_try_again(self):
        out = self.skeleton()
        real = self.canvas.delete_quiz

        def broken(cid, qid):
            raise RuntimeError("Canvas answered 500")
        self.canvas.delete_quiz = broken
        back = self.take_back(out["send_id"])
        self.assertEqual(back["failures"][0]["title"], "Syllabus Quiz")
        self.assertIn("Canvas answered 500", back["failures"][0]["reason"])
        self.assertFalse(back["undone"])
        self.assertNotIn("Syllabus Quiz", [x["title"] for x in back["removed"]])
        self.assertIn("syllabus-quiz", buildout.load(self.build)["sent"])    # still in Canvas, still marked
        self.canvas.delete_quiz = real
        again = self.take_back(out["send_id"])
        self.assertEqual(self.canvas._quizzes, [])
        self.assertTrue(again["undone"])


class TheRoute(UnsendBase):
    def req(self, body, confirm=None):
        return SimpleNamespace(app=self.app, params={"cid": "101"}, body=body, confirm=confirm,
                               job=lambda kind, fn: fn(lambda *a, **k: None))

    def test_the_check_is_a_read_and_the_apply_is_gated_and_written_down(self):
        out = self.skeleton()
        self.canvas.writes.clear()
        got = unsend.unsend_route(self.req({"send": out["send_id"]}))
        self.assertFalse(got["applied"])
        self.assertEqual(self.canvas.writes, [])
        self.assertEqual(self.gates, [])
        got = unsend.unsend_route(self.req({"send": out["send_id"], "apply": True}, confirm="tok"))
        self.assertTrue(got["applied"])
        self.assertEqual(self.gates[0]["kind"], "build.course.unsend")
        self.assertEqual(self.gates[0]["writes_before"], 0)
        self.assertEqual(self.gates[0]["token"], "tok")
        row = ledger.read(self.app.course_dir(101))[0]
        self.assertEqual(row["kind"], "buildout.unsend")
        self.assertIsNone(row["undo"])
        self.assertTrue(row["sentence"].startswith("Took the build-out of"))
        with self.assertRaises(HTTPError):
            unsend.unsend_route(self.req({"send": out["send_id"], "apply": True}))

    def test_the_ledger_undo_of_a_send_points_at_this_route(self):
        routes = (REPO / "courseforge/content/buildout_routes.py").read_text(encoding="utf-8")
        self.assertIn('"route": f"/build/{cid}/course/unsend"', routes)
        self.assertEqual(unsend.ROUTE, "/api/build/{cid}/course/unsend")
        src = (REPO / "courseforge/content/unsend.py").read_text(encoding="utf-8")
        for word in ("submissions(", "enrollments", "students(", "unlink(", "rmtree", "canvas_policy"):
            self.assertNotIn(word, src)


if __name__ == "__main__":
    unittest.main()
