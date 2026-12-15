"""Sign-off and undo: the instructor approves by name, and a visit's changes
can be put back through each change's own undo route.

Uses the fake Canvas and fake app from test_visit. What is "waiting" is set
directly (the card's file sections and the restyle plan are patched), so these
tests are about what this feature does with it.
"""
import json
import re
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from courseforge import audit, ledger
from courseforge.visit import core, safety

from tests.test_visit import REPO, FakeApp

REAL_SECTIONS, REAL_RESTYLED = safety._sections, safety._restyled
WRITE_WORDS = ("update", "create", "delete", "upload", "write", "add_", "set_", "put", "post",
               "remove", "hide", "publish")


class NoWritesCanvas:
    """Any call that looks like a write fails the test; reads answer empty."""

    def __init__(self, test):
        self.test = test

    def course_detail(self, cid, include=None):
        return {"id": cid, "name": "CPT 1113 Intro to Programming"}

    def whoami(self):
        return {"id": 9, "name": "Dana Designer"}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if name.startswith(WRITE_WORDS) or name in ("put", "post", "delete"):
            def boom(*a, **k):
                self.test.fail(f"wrote to Canvas: {name}")
            return boom
        return lambda *a, **k: []


def sections(pptx=0, docx=0, pdf=0):
    return [{"id": "pptx", "label": "PowerPoint", "waiting_upload": pptx},
            {"id": "docx", "label": "Word", "waiting_upload": docx},
            {"id": "pdf", "label": "PDFs", "waiting_upload": pdf}]


def pages(*keys):
    if not keys:
        return []
    return [{"id": "pages:page", "text": f"{len(keys)} restyled page" + ("s" if len(keys) != 1 else ""),
             "count": len(keys), "keys": sorted(keys)}]


class SafetyBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-safety-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.canvas = NoWritesCanvas(self)
        self.app = FakeApp(self.tmp / "data", self.canvas)
        self.cd = self.app.course_dir("101")
        audit.forget_actor()
        audit.set_actor_source(self.canvas.whoami, {"name": "test"})
        self.addCleanup(audit.forget_actor)
        self.addCleanup(audit.set_actor_source, lambda: {}, {})
        self.wait(sections())
        self.page_keys(())

    def wait(self, secs):
        p = mock.patch.object(safety, "_sections", lambda app, cid: secs)
        p.start()
        self.addCleanup(p.stop)

    def page_keys(self, keys):
        p = mock.patch.object(safety, "_restyled", lambda app, cid: pages(*keys))
        p.start()
        self.addCleanup(p.stop)


class SignOff(SafetyBase):
    def test_signing_records_who_when_course_and_what_was_waiting(self):
        self.wait(sections(pptx=4, pdf=1))
        self.page_keys(("page_a", "page_b"))
        core.start_session(self.app, "101", instructor="Sam Rivers")
        st = safety.signoff_state(self.app, "101")
        self.assertEqual(st["instructor"], "Sam Rivers")
        self.assertEqual([w["text"] for w in st["waiting"]],
                         ["4 fixed PowerPoint files", "1 fixed PDF", "2 restyled pages"])
        self.assertFalse(st["covered"])

        out = safety.sign(self.app, "101", "  Sam   Rivers ", True, note="Leave week 3 alone")
        self.assertEqual(out["signed"]["name"], "Sam Rivers")
        self.assertEqual(out["signed"]["designer"], "Dana Designer")
        self.assertEqual(out["signed"]["what"],
                         ["4 fixed PowerPoint files", "1 fixed PDF", "2 restyled pages"])
        stored = core._read(core.vdir(self.app, "101") / safety.SIGNOFFS)
        self.assertEqual(len(stored), 1)
        rec = stored[0]
        self.assertEqual(rec["course_id"], "101")
        self.assertTrue(rec["at"])
        self.assertEqual(rec["note"], "Leave week 3 alone")
        self.assertEqual([w["count"] for w in rec["waiting"]], [4, 1, 2])
        self.assertTrue(out["state"]["covered"])
        self.assertEqual(out["state"]["latest"]["name"], "Sam Rivers")

        # And it is in the tamper-evident record, which still verifies.
        rows = audit.read(self.cd, area="visit")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action"], "signoff")
        self.assertEqual(rows[0]["course_id"], "101")
        self.assertIn("Sam Rivers approved", rows[0]["sentence"])
        self.assertIn("4 fixed PowerPoint files", rows[0]["sentence"])
        self.assertEqual(rows[0]["detail"]["designer"], "Dana Designer")
        self.assertEqual(rows[0]["actor"]["name"], "Dana Designer")
        self.assertTrue(audit.verify(self.cd)["ok"])
        # It is not a Canvas write.
        self.assertEqual(ledger.read(self.cd), [])

    def test_an_empty_name_or_no_agreement_is_refused(self):
        for name, agreed in (("", True), ("   ", True), ("Sam", False), ("Sam", None), ("Sam", "yes")):
            with self.assertRaises(ValueError) as ctx:
                safety.sign(self.app, "101", name, agreed)
            self.assertTrue(ctx.exception.args[0].endswith("."), ctx.exception.args[0])
        self.assertEqual(safety.signoffs(self.app, "101"), [])
        self.assertEqual(audit.read(self.cd, area="visit"), [])

    def test_changes_prepared_after_a_sign_off_are_not_covered(self):
        core.start_session(self.app, "101", "Sam")
        self.wait(sections(pptx=2))
        self.page_keys(("page_a",))
        safety.sign(self.app, "101", "Sam", True)
        self.assertTrue(safety.signoff_state(self.app, "101")["covered"])

        # One file uploaded since: fewer waiting is still covered.
        self.wait(sections(pptx=1))
        self.assertTrue(safety.signoff_state(self.app, "101")["covered"])

        # More PowerPoints, a Word file and a different page: none covered.
        self.wait(sections(pptx=3, docx=1))
        self.page_keys(("page_a", "page_z"))
        st = safety.signoff_state(self.app, "101")
        self.assertFalse(st["covered"])
        self.assertEqual([w["text"] for w in st["not_covered"]],
                         ["3 fixed PowerPoint files", "1 fixed Word file", "2 restyled pages"])
        self.assertEqual(st["latest"]["name"], "Sam")

        # Signing again covers them, and the first is kept as an earlier one.
        st = safety.sign(self.app, "101", "Sam", True)["state"]
        self.assertTrue(st["covered"])
        self.assertEqual(len(st["earlier"]), 1)

    def test_a_sign_off_from_an_earlier_visit_does_not_cover_this_one(self):
        self.wait(sections(pptx=2))
        core.start_session(self.app, "101", "Sam")
        safety.sign(self.app, "101", "Sam", True)
        time.sleep(1.1)
        core.start_session(self.app, "101", "Sam")
        self.assertFalse(safety.signoff_state(self.app, "101")["covered"])


class Hooks(SafetyBase):
    def test_card_says_start_here_only_during_a_visit_with_nothing_signed(self):
        self.wait(sections(pptx=2))
        self.assertNotIn("first", safety.card_extra(self.app, "101"))     # no visit
        core.start_session(self.app, "101", "Sam")
        got = safety.card_extra(self.app, "101")
        self.assertEqual(got["first"], [{"text": "Changes are waiting and the instructor has not signed off",
                                         "href": "#/c/101/visit/signoff"}])
        self.assertEqual(got["signoff"]["waiting"], 2)
        safety.sign(self.app, "101", "Sam", True)
        got = safety.card_extra(self.app, "101")
        self.assertNotIn("first", got)
        self.assertTrue(got["signoff"]["covered"])
        self.wait(sections(pptx=5))
        self.assertIn("after the instructor signed off", safety.card_extra(self.app, "101")["first"][0]["text"])
        core.end_session(self.app, "101")
        self.assertNotIn("first", safety.card_extra(self.app, "101"))

    def test_nothing_waiting_means_no_line(self):
        core.start_session(self.app, "101", "Sam")
        self.assertNotIn("first", safety.card_extra(self.app, "101"))

    def test_the_hooks_are_registered_and_the_card_still_builds(self):
        self.assertIn(safety.card_extra, core.CARD_EXTRAS)
        self.assertIn(safety.summary_extra, core.SUMMARY_EXTRAS)

    def test_summary_lists_approvals_in_the_period(self):
        self.assertIsNone(safety.summary_extra(self.app, "101", {"since": ""}))
        self.wait(sections(pptx=4))
        safety.sign(self.app, "101", "Sam Rivers", True)
        got = safety.summary_extra(self.app, "101", {"since": ""})
        self.assertEqual(got["title"], "Approval")
        self.assertEqual(len(got["lines"]), 1)
        self.assertRegex(got["lines"][0], r"^Approved by Sam Rivers on [A-Z][a-z]+ \d{1,2}, \d{4}: "
                                          r"4 fixed PowerPoint files$")
        self.assertIsNone(safety.summary_extra(self.app, "101", {"since": "2999-01-01T00:00:00+00:00"}))


class Undo(SafetyBase):
    def record(self, sentence, undo=None, **kw):
        return ledger.record(self.cd, kw.pop("area", "docs"), sentence, undo=undo, **kw)

    def test_only_this_visit_newest_first_flags_and_remembers(self):
        self.record("Before the visit", undo={"route": "/a11y/101/pptx/restore", "body": {"file_ids": ["1"]}})
        time.sleep(1.1)
        core.start_session(self.app, "101", "Sam")
        self.record("Uploaded 2 fixed PowerPoint files",
                    undo={"route": "/a11y/101/pptx/restore", "body": {"file_ids": ["5", "6"]}}, kind="pptx")
        self.record("Added a page", area="content", kind="page")
        self.record("Uploaded 1 fixed PDF", area="pdf",
                    undo={"route": "/pdf/101/rollback", "body": {"file_ids": ["9"], "apply": True}})
        self.record("Odd one", undo={"route": "/somewhere/else", "body": {}})
        self.record("Other course", undo={"route": "/a11y/202/pptx/restore", "body": {}})

        st = safety.undo_list(self.app, "101")
        self.assertEqual(st["covers"], "this visit")
        sentences = [r["sentence"] for r in st["rows"]]
        self.assertEqual(sentences, ["Other course", "Odd one", "Uploaded 1 fixed PDF",
                                     "Added a page", "Uploaded 2 fixed PowerPoint files"])
        by = {r["sentence"]: r for r in st["rows"]}
        self.assertTrue(by["Uploaded 2 fixed PowerPoint files"]["can_undo"])
        self.assertEqual(by["Uploaded 2 fixed PowerPoint files"]["route"], "/a11y/101/pptx/restore")
        self.assertEqual(by["Uploaded 2 fixed PowerPoint files"]["body"]["file_ids"], ["5", "6"])
        self.assertTrue(by["Uploaded 1 fixed PDF"]["can_undo"])
        for s in ("Added a page", "Odd one", "Other course"):
            self.assertFalse(by[s]["can_undo"], s)
            self.assertTrue(by[s]["why_not"].endswith("."), s)
            self.assertEqual(by[s]["route"], "", s)
        self.assertIn("no way to put this back", by["Added a page"]["why_not"])
        self.assertEqual(st["counts"], {"total": 5, "undoable": 2, "undone": 0, "not_here": 3})

        self.assertEqual(len(safety.undo_list(self.app, "101", "all")["rows"]), 6)

        key = by["Uploaded 1 fixed PDF"]["key"]
        safety.mark_undone(self.app, "101", key)
        again = {r["key"]: r for r in safety.undo_list(self.app, "101")["rows"]}
        self.assertTrue(again[key]["undone"])
        self.assertTrue(again[key]["undone_at"])
        self.assertFalse(again[by["Uploaded 2 fixed PowerPoint files"]["key"]]["undone"])
        self.assertEqual(safety.undo_list(self.app, "101")["counts"]["undoable"], 1)
        with self.assertRaises(ValueError):
            safety.mark_undone(self.app, "101", "not-a-key")

    def test_the_pages_restore_is_asked_for_in_so_many_words_and_only_for_the_newest(self):
        core.start_session(self.app, "101")
        self.record("Restyled 3 pages", area="a11y", undo={"route": "/a11y/101/html/restore", "body": {}})
        self.record("Restyled 2 pages", area="a11y", undo={"route": "/a11y/101/html/restore", "body": {}})
        rows = safety.undo_list(self.app, "101")["rows"]
        self.assertTrue(rows[0]["can_undo"])
        self.assertEqual(rows[0]["body"], {"apply": True})
        self.assertFalse(rows[1]["can_undo"])
        self.assertIn("most recent", rows[1]["why_not"])

    def test_an_undo_is_itself_named_as_one(self):
        core.start_session(self.app, "101")
        self.record("Put 2 original PowerPoint files back over the fixed copies", kind="pptx")
        row = safety.undo_list(self.app, "101")["rows"][0]
        self.assertFalse(row["can_undo"])
        self.assertIn("itself an undo", row["why_not"])

    def test_identical_entries_keep_separate_keys(self):
        core.start_session(self.app, "101")
        undo = {"route": "/a11y/101/docx/restore", "body": {"file_ids": ["1"]}}
        self.record("Same", undo=undo)
        self.record("Same", undo=undo)
        rows = safety.undo_list(self.app, "101")["rows"]
        self.assertEqual(len({r["key"] for r in rows}), 2)
        safety.mark_undone(self.app, "101", rows[0]["key"])
        rows = safety.undo_list(self.app, "101")["rows"]
        self.assertEqual([r["undone"] for r in rows], [True, False])


class NothingWritesToCanvas(SafetyBase):
    def test_every_function_runs_against_a_client_that_refuses_writes(self):
        core.start_session(self.app, "101", "Sam")
        self.wait(sections(pptx=1))
        ledger.record(self.cd, "docs", "Uploaded 1 fixed Word file",
                      undo={"route": "/a11y/101/docx/restore", "body": {"file_ids": ["3"]}})
        safety.signoff_state(self.app, "101")
        safety.sign(self.app, "101", "Sam", True)
        st = safety.undo_list(self.app, "101")
        safety.mark_undone(self.app, "101", st["rows"][0]["key"])
        safety.card_extra(self.app, "101")
        safety.summary_extra(self.app, "101", {"since": ""})
        # And the real waiting list, unpatched, from an empty course.
        with mock.patch.object(safety, "_sections", REAL_SECTIONS), \
                mock.patch.object(safety, "_restyled", REAL_RESTYLED):
            self.assertEqual(safety.waiting(self.app, "101"), [])
            c = core.card(self.app, "101")
        self.assertIn("signoff", c["extras"])
        self.assertFalse([e for e in c["errors"] if "safety" in e], c["errors"])

    def test_the_source_never_calls_a_canvas_write_or_the_gate(self):
        src = (REPO / "courseforge" / "visit" / "safety.py").read_text(encoding="utf-8")
        for call in ("upload_course_file", "write_content_body", "update_", "_gate(",
                     "add_module_item", "set_file_hidden", "push.push(", "ledger.record(",
                     "app.content.", "req.job("):
            self.assertNotIn(call, src, call)


class BuildOut(SafetyBase):
    """Build a whole course: its written pieces are waiting, its sends can be undone here."""

    def setUp(self):
        super().setUp()
        from courseforge.content import buildout
        from courseforge.content.paths import BuildDir
        self.bo = buildout
        self.build = BuildDir(self.cd, "101")

    def lay_out(self, sent=()):
        """A plan with three course-wide pieces written; `sent` of them in Canvas."""
        plan = {"weeks": [], "options": {"syllabus": True, "start_page": True, "syllabus_quiz": True},
                "points": {}, "items": {}, "sent": {}}
        for key in ("syllabus", "start-here", "syllabus-quiz"):
            d = {"id": "d" + key.replace("-", ""), "title": key, "html": f"<p>{key}</p>",
                 "findings": {"ok": True}, "buildout": {"key": key}}
            self.build.save_draft(d)
            plan["items"][key] = {"draft_id": d["id"]}
            if key in sent:
                plan["sent"][key] = {"at": "2026-12-01T00:00:00+00:00", "hash": self.bo.content_hash(d)}
        self.bo.save(self.build, plan)

    def edit(self, key, html):
        d = self.build.draft("d" + key.replace("-", ""))
        d["html"] = html
        self.build.save_draft(d)

    def test_written_pieces_are_waiting_and_sign_off_covers_them_until_one_changes(self):
        self.lay_out(sent=("syllabus",))
        st = safety.signoff_state(self.app, "101")
        self.assertEqual([w["text"] for w in st["waiting"]], ["2 pieces of the course build"])
        self.assertFalse(st["covered"])
        core.start_session(self.app, "101", "Sam")
        safety.sign(self.app, "101", "Sam", True)
        self.assertTrue(safety.signoff_state(self.app, "101")["covered"])
        # The syllabus changed after it went in: a third piece, not covered.
        self.edit("syllabus", "<p>A new syllabus</p>")
        st = safety.signoff_state(self.app, "101")
        self.assertEqual(st["waiting"][0]["text"], "3 pieces of the course build (1 changed since it went in)")
        self.assertFalse(st["covered"])
        safety.sign(self.app, "101", "Sam", True)
        # The same number, but one edited since the sign-off: not covered either.
        self.edit("start-here", "<p>Welcome, edited after the sign-off</p>")
        st = safety.signoff_state(self.app, "101")
        self.assertEqual(st["waiting_total"], 3)
        self.assertFalse(st["covered"])
        self.assertEqual([w["id"] for w in st["not_covered"]], ["buildout"])

    def test_nothing_in_the_build_means_nothing_waiting_and_no_card_line(self):
        self.assertEqual(safety._buildout(self.app, "101"), [])
        self.assertEqual(safety.buildout_card_extra(self.app, "101"), {})
        self.lay_out(sent=("syllabus", "start-here", "syllabus-quiz"))
        self.assertEqual(safety._buildout(self.app, "101"), [])
        self.assertEqual(safety.buildout_card_extra(self.app, "101"), {})

    def test_the_report_card_says_a_build_out_is_under_way(self):
        self.lay_out(sent=("syllabus",))
        got = safety.buildout_card_extra(self.app, "101")
        self.assertEqual(got["first"], [{"text": "2 pieces of the course build are written and not in Canvas yet",
                                         "href": "#/c/101/build/course/canvas"}])
        self.assertIn(safety.buildout_card_extra, core.CARD_EXTRAS)

    def sends(self, rows):
        self.bo.folder(self.build).mkdir(parents=True, exist_ok=True)
        self.build.write_json(self.bo.sends_path(self.build), rows)

    def test_the_undo_list_offers_taking_a_build_out_back(self):
        core.start_session(self.app, "101", "Sam")
        week = {"key": "w01", "id": 7, "name": "Week 1", "action": "created", "added_ids": []}
        self.sends([{"id": "s1", "at": "2026-12-14T10:00:00+00:00", "items": [], "modules": [week],
                     "syllabus": {"replaced": False, "backup": ""}},
                    {"id": "s2", "at": "2026-12-14T11:00:00+00:00", "items": [],
                     "modules": [dict(week, action="renamed", was="Week 1")],
                     "syllabus": {"replaced": False, "backup": ""}}])
        for sid in ("s1", "s2"):
            ledger.record(self.cd, "build", f"Built out the course ({sid})", kind="buildout",
                          undo={"route": "/build/101/course/unsend", "body": {"send": sid, "apply": True}})
        ledger.record(self.cd, "build", "Built out the course (no record)", kind="buildout",
                      undo={"route": "/build/101/course/unsend", "body": {"send": "gone", "apply": True}})
        rows = {r["sentence"]: r for r in safety.undo_list(self.app, "101")["rows"]}
        newest = rows["Built out the course (s2)"]
        self.assertTrue(newest["can_undo"])
        self.assertEqual(newest["route"], "/build/101/course/unsend")
        self.assertEqual(newest["body"], {"send": "s2", "apply": True})
        older = rows["Built out the course (s1)"]
        self.assertFalse(older["can_undo"])
        self.assertIn("Take the later one back first", older["why_not"])
        self.assertFalse(rows["Built out the course (no record)"]["can_undo"])
        self.assertIn("no record", rows["Built out the course (no record)"]["why_not"])
        # Taken back (here or on the build-out page): s2 shows as undone, s1 is offered.
        data = self.build.read_json(self.bo.sends_path(self.build))
        data[1]["undone_at"] = "2026-12-14T12:00:00+00:00"
        self.sends(data)
        rows = {r["sentence"]: r for r in safety.undo_list(self.app, "101")["rows"]}
        self.assertTrue(rows["Built out the course (s2)"]["undone"])
        self.assertTrue(rows["Built out the course (s1)"]["can_undo"])
        # The take-back itself is named as an undo, not as a change with no way back.
        ledger.record(self.cd, "build", "Took the build-out of December 14 back out of the course: deleted 1 module.",
                      kind="buildout.unsend")
        row = safety.undo_list(self.app, "101")["rows"][0]
        self.assertTrue(row["is_undo"])

    def test_the_page_says_what_a_take_back_left_in_canvas(self):
        js = (REPO / "courseforge" / "web" / "js" / "visit_safety.js").read_text(encoding="utf-8")
        self.assertIn("function troubleText(result)", js)
        self.assertIn("left in Canvas on purpose", js)
        self.assertIn("result.undone === true", js)


class TheScreenIsWiredIn(unittest.TestCase):
    def setUp(self):
        web = REPO / "courseforge" / "web"
        self.js = (web / "js" / "visit_safety.js").read_text(encoding="utf-8")
        self.css = (web / "css" / "visit_safety.css").read_text(encoding="utf-8")

    def test_the_tab_is_registered(self):
        self.assertIn("id: 'signoff', label: 'Sign-off and undo'", self.js)

    def test_every_route_the_page_calls_exists(self):
        from courseforge import routing
        from courseforge.visit import routes  # noqa: F401
        have = {r.pattern for r in routing.ROUTER.routes}
        tails = set(re.findall(r"base\(cid\) \+ '(/[a-z/]+)", self.js))
        self.assertEqual(tails, {"/signoff", "/undo", "/undo/mark"})
        for tail in tails:
            self.assertIn("/api/visit/{cid}" + tail, have, tail)

    def test_undo_goes_through_the_confirmation_and_the_entrys_own_route(self):
        self.assertIn("runJobConfirmed(", self.js)
        self.assertIn("api(row.route, { body: { ...(row.body || {}), confirm: token } })", self.js)
        self.assertNotIn("runJob(", self.js.replace("runJobConfirmed(", ""))

    def test_the_agreement_wording_and_no_new_colours(self):
        self.assertIn("I have seen these changes and agree to them being made to my course",
                      safety.AGREEMENT)
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b", self.css))
        self.assertIsNone(re.search(r"rgba?\(", self.css))


if __name__ == "__main__":
    unittest.main(verbosity=2)
