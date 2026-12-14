"""Follow-ups and the course board.

The app here is built on the real Store, so "creates no folder just by
listing" is tested against the real way course folders are made. Canvas is a
stand-in that fails the test on any use at all: nothing in this package may
reach it.
"""
import json
import shutil
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from courseforge import folders
from courseforge.store import Store
from courseforge.visit import board, core

REPO = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 14)


class NoCanvas:
    """Any attribute at all is a Canvas call, and a failed test."""

    def __init__(self, case):
        object.__setattr__(self, "case", case)
        object.__setattr__(self, "used", [])

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        self.used.append(name)          # kept, in case a caller swallows the failure
        self.case.fail(f"the board reached Canvas ({name})")


class App:
    def __init__(self, root, case):
        self.store = Store(Path(root))
        self.content = NoCanvas(case)
        self.client = NoCanvas(case)

    def course_dir(self, cid):
        return self.store.course_dir(cid)


class BoardBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-board-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        folders.forget()
        self.addCleanup(folders.forget)
        self.root = self.tmp / "data"
        self.app = App(self.root, self)
        self.app.store.save_courses([{"id": str(n), "name": f"Course {n}"} for n in range(100, 230)])
        p = mock.patch.object(board, "today", lambda: TODAY)
        p.start()
        self.addCleanup(p.stop)
        # ask_items reads the course's files; an empty course has no questions
        q = mock.patch.object(core, "ask_items", lambda app, cid: [])
        q.start()
        self.addCleanup(q.stop)
        # starting a visit takes a score; that is the report card's business
        f = mock.patch.object(core.score, "forecast", lambda app, cid: {})
        f.start()
        self.addCleanup(f.stop)
        self.addCleanup(self._no_canvas)

    def _no_canvas(self):
        self.assertEqual(self.app.content.used + self.app.client.used, [],
                         "something reached Canvas")

    def day(self, n):
        return (TODAY + timedelta(days=n)).isoformat()

    def add(self, cid, text, due=None):
        st = board.change(self.app, cid, {"action": "add", "text": text, "due": due})
        return next(n for n in st["notes"] if n["text"] == " ".join(text.split()))


class Status(BoardBase):
    def test_it_starts_as_not_started_and_unchosen(self):
        st = board.state(self.app, "101")
        self.assertEqual(st["status"], "Not started")
        self.assertFalse(st["chosen"])
        self.assertEqual(st["statuses"], list(board.STATUSES))

    def test_set_and_read_back(self):
        board.change(self.app, "101", {"action": "status", "status": "Waiting on the instructor"})
        st = board.state(self.app, "101")
        self.assertEqual(st["status"], "Waiting on the instructor")
        self.assertTrue(st["chosen"])
        self.assertTrue((core.vdir(self.app, "101") / "board.json").is_file())

    def test_an_unknown_status_is_refused_in_a_sentence(self):
        with self.assertRaises(ValueError) as ctx:
            board.change(self.app, "101", {"action": "status", "status": "Finished-ish"})
        self.assertIn("Pick one of", str(ctx.exception))
        self.assertEqual(board.state(self.app, "101")["status"], "Not started")

    def test_an_unknown_action_is_refused(self):
        with self.assertRaises(ValueError):
            board.change(self.app, "101", {"action": "explode"})


class Notes(BoardBase):
    def test_add_edit_done_reopen_delete(self):
        n = self.add("101", "  Send the  captioned video ", self.day(3))
        self.assertEqual(n["text"], "Send the captioned video")
        self.assertEqual(n["due"], self.day(3))
        self.assertFalse(n["done"])
        self.assertTrue(n["written_at"])

        st = board.change(self.app, "101", {"action": "edit", "id": n["id"],
                                            "text": "Send the captioned lecture video", "due": ""})
        e = st["notes"][0]
        self.assertEqual(e["text"], "Send the captioned lecture video")
        self.assertIsNone(e["due"])

        st = board.change(self.app, "101", {"action": "done", "id": n["id"]})
        self.assertTrue(st["notes"][0]["done"])
        self.assertEqual(st["open"], 0)

        st = board.change(self.app, "101", {"action": "reopen", "id": n["id"]})
        self.assertFalse(st["notes"][0]["done"])
        self.assertEqual(st["open"], 1)

        st = board.change(self.app, "101", {"action": "delete", "id": n["id"]})
        self.assertEqual(st["notes"], [])

    def test_empty_note_bad_date_and_missing_note_are_refused(self):
        with self.assertRaises(ValueError) as ctx:
            board.change(self.app, "101", {"action": "add", "text": "   "})
        self.assertIn("Type what needs following up", str(ctx.exception))
        for bad in ("next tuesday", "2026-02-30", "12/20/2026", "2026-1-5"):
            with self.assertRaises(ValueError, msg=bad):
                board.change(self.app, "101", {"action": "add", "text": "x", "due": bad})
        with self.assertRaises(ValueError):
            board.change(self.app, "101", {"action": "done", "id": "nope"})
        self.assertEqual(board.state(self.app, "101")["notes"], [])

    def test_overdue_and_due_soon_around_today(self):
        self.add("101", "yesterday", self.day(-1))
        self.add("101", "today", self.day(0))
        self.add("101", "in a week", self.day(7))
        self.add("101", "in eight days", self.day(8))
        by = {n["text"]: n for n in board.state(self.app, "101")["notes"]}
        self.assertTrue(by["yesterday"]["overdue"])
        self.assertFalse(by["today"]["overdue"])
        self.assertTrue(by["today"]["due_soon"])
        self.assertTrue(by["in a week"]["due_soon"])
        self.assertFalse(by["in eight days"]["due_soon"])
        self.assertEqual([n["text"] for n in board.state(self.app, "101")["notes"]],
                         ["yesterday", "today", "in a week", "in eight days"])

    def test_a_done_note_is_never_overdue(self):
        n = self.add("101", "old", self.day(-5))
        board.change(self.app, "101", {"action": "done", "id": n["id"]})
        self.assertEqual(board.state(self.app, "101")["overdue"], 0)


class Suggestion(BoardBase):
    def test_nothing_known_nothing_suggested(self):
        self.assertIsNone(board.state(self.app, "101")["suggestion"])

    def test_a_visit_in_progress_suggests_in_progress(self):
        core.start_session(self.app, "101")
        sug = board.state(self.app, "101")["suggestion"]
        self.assertEqual(sug["status"], "In progress")
        self.assertIn("visit is in progress", sug["why"])

    def test_an_ended_visit_with_open_questions_suggests_waiting(self):
        core.start_session(self.app, "101")
        core.end_session(self.app, "101")
        self.assertIsNone(board.state(self.app, "101")["suggestion"])
        with mock.patch.object(core, "ask_items", lambda app, cid: [{"open": True}, {"open": False}]):
            sug = board.state(self.app, "101")["suggestion"]
        self.assertEqual(sug["status"], "Waiting on the instructor")
        self.assertIn("1 question", sug["why"])

    def test_a_chosen_status_is_never_changed_by_the_suggestion(self):
        board.change(self.app, "101", {"action": "status", "status": "Done"})
        core.start_session(self.app, "101")
        st = board.state(self.app, "101")
        self.assertEqual(st["status"], "Done")
        self.assertEqual(st["suggestion"]["status"], "In progress")
        board.change(self.app, "101", {"action": "status", "status": "In progress"})
        self.assertIsNone(board.state(self.app, "101")["suggestion"])


class AcrossCourses(BoardBase):
    def test_only_courses_with_something_to_show(self):
        board.change(self.app, "101", {"action": "status", "status": "In progress"})
        self.add("102", "Ask about the lab manual")
        core.start_session(self.app, "103")
        board.change(self.app, "104", {"action": "status", "status": "Not started"})
        self.app.course_dir("105")                          # a folder, nothing on it
        core._write(core.vdir(self.app, "106") / "prep.json", {"at": "2026-12-01T10:00:00+00:00"})
        out = board.across(self.app)
        ids = [r["course_id"] for r in out["courses"]]
        self.assertEqual(sorted(ids), ["101", "102", "103"])
        by = {r["course_id"]: r for r in out["courses"]}
        self.assertEqual(by["101"]["status"], "In progress")
        self.assertEqual(by["101"]["name"], "Course 101")
        self.assertEqual(by["102"]["open"], 1)
        self.assertTrue(by["103"]["visit_live"])
        self.assertTrue(by["103"]["visited_at"])
        self.assertEqual(by["103"]["href"], "#/c/103/visit")
        self.assertEqual(out["counts"]["In progress"], 1)
        self.assertEqual(out["counts"]["Not started"], 2)

    def test_overdue_is_flagged_around_today(self):
        self.add("110", "late", self.day(-1))
        self.add("111", "today", self.day(0))
        self.add("112", "next week", self.day(7))
        self.add("113", "later", self.day(30))
        out = board.across(self.app)
        by = {r["course_id"]: r for r in out["courses"]}
        self.assertTrue(by["110"]["overdue"])
        self.assertEqual(by["110"]["overdue_count"], 1)
        self.assertFalse(by["111"]["overdue"])
        self.assertEqual(by["111"]["next_due"], self.day(0))
        self.assertEqual([(s["course_id"], s["overdue"]) for s in out["soon"]],
                         [("110", True), ("111", False), ("112", False)])
        self.assertEqual(out["today"], TODAY.isoformat())

    def test_prepared_at_comes_through(self):
        self.add("120", "x")
        core._write(core.vdir(self.app, "120") / "prep.json", {"at": "2026-12-01T10:00:00+00:00"})
        row = board.across(self.app)["courses"][0]
        self.assertEqual(row["prepared_at"], "2026-12-01T10:00:00+00:00")

    def test_a_done_note_leaves_the_due_list_and_a_deleted_board_leaves_the_list(self):
        n = self.add("130", "late", self.day(-2))
        board.change(self.app, "130", {"action": "done", "id": n["id"]})
        out = board.across(self.app)
        self.assertEqual(out["soon"], [])
        self.assertFalse(out["courses"][0]["overdue"])
        board.change(self.app, "130", {"action": "delete", "id": n["id"]})
        self.assertEqual(board.across(self.app)["courses"], [])

    def test_listing_creates_no_folder(self):
        self.add("101", "x")
        before = sorted(p.name for p in self.root.iterdir())
        out = board.across(self.app)
        self.assertEqual(len(out["courses"]), 1)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), before)
        self.assertEqual([p.name for p in folders.children(self.root)], ["101 - Course 101"])

    def test_listing_with_nothing_at_all(self):
        out = board.across(self.app)
        self.assertEqual(out["courses"], [])
        self.assertEqual(out["soon"], [])
        self.assertEqual(folders.children(self.root), [])
        self.assertFalse((self.root / board.INDEX).exists())

    def test_a_lost_index_is_rebuilt_from_the_boards(self):
        board.change(self.app, "140", {"action": "status", "status": "Done"})
        (self.root / board.INDEX).unlink()
        out = board.across(self.app)
        self.assertEqual([r["status"] for r in out["courses"]], ["Done"])
        self.assertTrue((self.root / board.INDEX).is_file())

    def test_a_hundred_courses_read_quickly(self):
        import time
        for n in range(100, 230):
            if n % 2:
                self.add(str(n), "follow up", self.day(n % 9 - 3))
            else:
                core.start_session(self.app, str(n))
        t0 = time.perf_counter()
        out = board.across(self.app)
        self.assertEqual(len(out["courses"]), 130)
        self.assertLess(time.perf_counter() - t0, 2.0)

    def test_the_index_sits_beside_the_course_folders(self):
        self.add("150", "x", self.day(1))
        idx = json.loads((core.history_path(self.app, "150").parent / board.INDEX)
                         .read_text(encoding="utf-8"))
        self.assertEqual(idx["courses"]["150"]["dated"][0]["due"], self.day(1))


class Hooks(BoardBase):
    def test_summary_lists_the_open_follow_ups(self):
        self.assertIsNone(board.summary_extra(self.app, "101", {}))
        self.add("101", "Send the captioned video", "2026-12-20")
        self.add("101", "Check the quiz images")
        n = self.add("101", "Already done")
        board.change(self.app, "101", {"action": "done", "id": n["id"]})
        got = board.summary_extra(self.app, "101", {})
        self.assertEqual(got["title"], "Follow-ups")
        self.assertEqual(got["lines"], ["Send the captioned video (by December 20, 2026)",
                                        "Check the quiz images"])

    def test_the_hooks_are_registered_and_reach_the_summary(self):
        self.assertIn(board.summary_extra, core.SUMMARY_EXTRAS)
        self.assertIn(board.card_extra, core.CARD_EXTRAS)

    def test_card_says_start_here_only_when_overdue(self):
        self.add("101", "Soon", self.day(2))
        self.assertEqual(board.card_extra(self.app, "101")["first"], [])
        self.add("101", "Send the syllabus draft", self.day(-3))
        first = board.card_extra(self.app, "101")["first"]
        self.assertEqual(len(first), 1)
        self.assertIn("overdue", first[0]["text"])
        self.assertIn("Send the syllabus draft", first[0]["text"])
        self.assertEqual(first[0]["href"], "#/c/101/visit")
        self.add("101", "Another", self.day(-1))
        first = board.card_extra(self.app, "101")["first"]
        self.assertIn("2 follow-ups are overdue", first[0]["text"])


class Routes(BoardBase):
    def _req(self, cid=None, body=None):
        from courseforge.routing import Request
        return Request(app=self.app, handler=None, method="POST" if body else "GET",
                       path="", params={"cid": cid} if cid else {}, body=body or {})

    def test_the_routes_exist_and_refuse_in_sentences(self):
        from courseforge import routing
        hit = routing.ROUTER.match("GET", "/api/visit/board")
        self.assertIs(hit[0].fn, board.board_all)
        self.assertIs(routing.ROUTER.match("GET", "/api/visit/101/board")[0].fn, board.board_get)
        self.assertIs(routing.ROUTER.match("POST", "/api/visit/101/board")[0].fn, board.board_post)
        with self.assertRaises(routing.HTTPError) as ctx:
            board.board_post(self._req("101", {"action": "add", "text": "x", "due": "soon"}))
        self.assertEqual(ctx.exception.status, 400)
        st = board.board_post(self._req("101", {"action": "add", "text": "x"}))
        self.assertEqual(st["open"], 1)
        self.assertEqual(board.board_get(self._req("101"))["open"], 1)
        self.assertEqual(len(board.board_all(self._req())["courses"]), 1)


class NoCanvasAnywhere(BoardBase):
    def test_every_path_runs_without_touching_canvas(self):
        n = self.add("101", "x", self.day(-1))
        board.change(self.app, "101", {"action": "edit", "id": n["id"], "text": "y"})
        board.change(self.app, "101", {"action": "status", "status": "Done"})
        board.state(self.app, "101")
        board.across(self.app)
        board.card_extra(self.app, "101")
        board.summary_extra(self.app, "101", {})
        # NoCanvas fails the test on any use; reaching here means none.

    def test_the_source_names_no_canvas_client(self):
        src = (REPO / "courseforge" / "visit" / "board.py").read_text(encoding="utf-8")
        for word in (".content", ".client", "_gate(", "canvas_policy", "from ..canvas",
                     "import canvas", "ledger.record"):
            self.assertNotIn(word, src, word)


class ThePageIsWiredIn(unittest.TestCase):
    def setUp(self):
        web = REPO / "courseforge" / "web"
        self.js = (web / "js" / "visit_board.js").read_text(encoding="utf-8")
        self.html = (web / "index.html").read_text(encoding="utf-8")

    def test_loaded_and_painting_where_it_should(self):
        self.assertIn('src="js/visit_board.js', self.html)
        self.assertIn('id="pickerBoard"', self.html)
        self.assertIn("'studio:picker'", self.js)
        self.assertIn("pickerBoard", self.js)
        self.assertIn("EXT = (Studio.visit = Studio.visit || {})", self.js)
        self.assertIn("EXT.cardExtras.push(cardExtra)", self.js)

    def test_the_page_calls_only_routes_that_exist(self):
        import re
        from courseforge import routing
        have = {r.pattern for r in routing.ROUTER.routes}
        self.assertIn("/api/visit/board", have)
        for tail in re.findall(r"base\(cid\) \+ '(/[a-z/]+)", self.js):
            self.assertIn("/api/visit/{cid}" + tail, have, tail)


if __name__ == "__main__":
    unittest.main(verbosity=2)
