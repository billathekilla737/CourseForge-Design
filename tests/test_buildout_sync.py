"""The Build replica carries "Build a whole course" to another PC.

Two fake PCs share one fake Canvas user-files store (as in test_statesync).
No network, no threads: the coalescing timer and the file watcher are off and
the tests tick them by hand (sync.check, sync.flush).
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from courseforge import statesync
from courseforge.content import buildout, existing, paths
from courseforge.content import sync as build_sync
from courseforge.content.paths import BuildDir
from tests.test_statesync import FakeClient

CID = "9"
KEY = statesync.build_key(CID)
FOLDER = statesync.folder_for(KEY)


class CountingClient(FakeClient):
    def __init__(self):
        super().__init__()
        self.uploads = 0

    def upload_user_file(self, name, payload, folder="canvas-grader",
                         content_type="application/octet-stream"):
        self.uploads += 1
        return super().upload_user_file(name, payload, folder, content_type)


def _pc(root: Path, client, mid: str):
    root.mkdir(parents=True, exist_ok=True)
    cfg = SimpleNamespace(data=root, state_to_canvas=True, allow_canvas_writes=True)
    app = SimpleNamespace(cfg=cfg, machine={"id": mid, "name": f"pc-{mid}"}, client=client,
                          course_dir=lambda cid, _r=root: _r / str(cid))
    app.state_sync = statesync.StateSyncer(app)
    return app


def _plan(**extra) -> dict:
    plan = {"course_id": CID, "weeks": [{"n": 1, "kind": "teach", "topic": "Start"}],
            "material": [], "items": {}, "mode": "build_on"}
    plan.update(extra)
    return plan


RECORD = {"at": "2026-12-01T10:00:00+00:00",
          "items": {"page_intro": {"kind": "page", "title": "Intro", "words": 3},
                    "quiz_7": {"kind": "quiz", "title": "Old quiz", "words": 2}},
          "files": [], "syllabus_words": 0, "modules": []}


class BuildoutSyncTests(unittest.TestCase):
    def setUp(self):
        self._saved = (build_sync.BACKGROUND, build_sync.TEXT_BUDGET, paths.on_change)
        build_sync.BACKGROUND = False
        build_sync._PENDING.clear()
        build_sync._WATCHED.clear()
        tmp = Path(tempfile.mkdtemp())
        self.client = CountingClient()
        self.a = _pc(tmp / "a", self.client, "aa")
        self.b = _pc(tmp / "b", self.client, "bb")
        self.ba = BuildDir(self.a.course_dir(CID), CID)
        self.bb = BuildDir(self.b.course_dir(CID), CID)

    def tearDown(self):
        build_sync.BACKGROUND, build_sync.TEXT_BUDGET, paths.on_change = self._saved
        build_sync._PENDING.clear()
        build_sync._WATCHED.clear()

    # ------------------------------------------------------------ helpers
    def _course_on_a(self):
        """A plan with one written piece, two files of material, a record of
        what was in the course and one send."""
        buildout.save(self.ba, _plan())
        m1 = buildout.add_material(self.ba, "old-syllabus.txt", text="Week 1: rhetoric.\nWeek 2: logic.")
        m2 = buildout.add_material(self.ba, "chapter list", text="Chapter 1 Argument")
        self.ba.save_draft({"id": "d1", "kind": "page", "title": "Week 1 Lesson", "html": "<p>x</p>",
                            "buildout": {"key": "w01-lesson", "week": 1, "role": "lesson"}})
        plan = buildout.load(self.ba)
        plan["items"] = {"w01-lesson": {"draft_id": "d1", "written_at": "now", "error": ""}}
        buildout.save(self.ba, plan)
        self.ba.write_json(existing.record_path(self.ba), RECORD)
        existing._text_path(self.ba, "page_intro").parent.mkdir(parents=True, exist_ok=True)
        existing._text_path(self.ba, "page_intro").write_text("Hello the class", encoding="utf-8")
        existing._text_path(self.ba, "quiz_7").write_text("Old quiz", encoding="utf-8")
        self.ba.write_json(buildout.sends_path(self.ba), [{"id": "s1", "items": [], "modules": []}])
        return m1, m2

    def _remote(self) -> dict:
        return statesync.unwrap(self.client.files[(FOLDER, KEY)])["payload"]

    # -------------------------------------------------------------- tests
    def test_layout_matches_buildout_and_existing(self):
        self.assertEqual(build_sync._bo(self.ba), buildout.folder(self.ba))
        self.assertEqual(build_sync._bo(self.ba) / "plan.json", buildout.plan_path(self.ba))
        self.assertEqual(build_sync._bo(self.ba) / "sends.json", buildout.sends_path(self.ba))
        self.assertEqual(build_sync._bo(self.ba) / "existing.json", existing.record_path(self.ba))
        for k in ("page_intro", "page_a b/c", "file_12"):
            self.assertEqual(existing._text_path(self.ba, k).stem, build_sync._safe_stem(k))
            self.assertEqual(existing._text_path(self.ba, k).parent.name, build_sync.EXISTING)

    def test_plan_made_on_a_is_on_b_with_its_texts_and_pieces(self):
        m1, m2 = self._course_on_a()
        seeded = build_sync.hydrate(self.a, CID)
        self.assertEqual(seeded["did"], "seeded")
        self.assertNotIn("payload", seeded, "the page must not be sent megabytes it does not read")

        picked = build_sync.hydrate(self.b, CID)
        self.assertEqual(picked["did"], "picked_up")
        self.assertNotIn("buildout_left_out", picked)
        plan_b = buildout.load(self.bb)
        self.assertEqual(plan_b, buildout.load(self.ba))
        texts = dict(buildout.material_texts(self.bb, plan_b))
        self.assertIn("Week 2: logic.", texts["old-syllabus.txt"])
        self.assertIn("Chapter 1 Argument", texts["chapter list"])
        self.assertEqual(existing.load(self.bb), RECORD)
        self.assertEqual(existing._text_path(self.bb, "page_intro").read_text(encoding="utf-8"),
                         "Hello the class")
        self.assertEqual(json.loads(buildout.sends_path(self.bb).read_text(encoding="utf-8"))[0]["id"], "s1")
        # The written piece is tied to the plan again.
        for slot in plan_b["items"].values():
            d = self.bb.draft(slot["draft_id"])
            self.assertIsNotNone(d)
            self.assertEqual(d["buildout"]["key"], "w01-lesson")

        # Nobody changed anything: neither PC is "dirty", nothing is re-sent.
        before = self.client.uploads
        self.assertEqual(build_sync.hydrate(self.b, CID)["did"], "in_sync")
        self.assertEqual(build_sync.hydrate(self.a, CID)["did"], "in_sync")
        self.assertEqual(self.client.uploads, before)

    def test_plan_edits_reach_the_replica_in_one_upload(self):
        self._course_on_a()
        build_sync.hydrate(self.a, CID)
        before = self.client.uploads
        for i in range(6):                       # the outline page saving on every edit
            plan = buildout.load(self.ba)
            plan["weeks"][0]["topic"] = "Rhetoric " + "x" * i
            buildout.save(self.ba, plan)
            build_sync.check(self.a, CID)        # one tick of the watcher
        self.assertTrue(build_sync.pending(CID))
        self.assertEqual(self.client.uploads, before, "no upload per edit")
        build_sync.flush(CID)
        self.assertEqual(self.client.uploads, before + 1)
        self.assertEqual(self._remote()["files"]["buildout"]["plan.json"]["weeks"][0]["topic"],
                         "Rhetoric xxxxx")
        # A tick with nothing new asks for nothing.
        self.assertFalse(build_sync.check(self.a, CID))
        self.assertFalse(build_sync.pending(CID))

        # Draft saves (writing a whole course) coalesce the same way.
        paths.on_change = lambda cid: build_sync.push(self.a, cid)
        for i in range(4):
            self.ba.save_draft({"id": f"p{i}", "kind": "page", "title": f"Piece {i}", "html": "<p>y</p>"})
        self.assertEqual(self.client.uploads, before + 1)
        build_sync.flush(CID)
        self.assertEqual(self.client.uploads, before + 2)
        self.assertEqual(sorted(k for k in self._remote()["files"]["drafts"] if k.startswith("p")),
                         ["p0", "p1", "p2", "p3"])
        self.assertEqual(build_sync.hydrate(self.b, CID)["did"], "picked_up")
        self.assertEqual(buildout.load(self.bb)["weeks"][0]["topic"], "Rhetoric xxxxx")

    def test_budget_keeps_the_plan_drops_the_largest_and_names_it(self):
        buildout.save(self.ba, _plan())
        buildout.add_material(self.ba, "small.txt", text="a" * 100)
        big = buildout.add_material(self.ba, "big-textbook.txt", text="b" * 5000)
        buildout.add_material(self.ba, "medium.txt", text="c" * 200)
        self.ba.write_json(existing.record_path(self.ba), RECORD)
        existing._text_path(self.ba, "page_intro").parent.mkdir(parents=True, exist_ok=True)
        existing._text_path(self.ba, "page_intro").write_text("d" * 50, encoding="utf-8")
        existing._text_path(self.ba, "quiz_7").write_text("e" * 8000, encoding="utf-8")
        build_sync.TEXT_BUDGET = 1000

        section = build_sync.pack(self.ba)["files"]["buildout"]
        self.assertIsNotNone(section["plan.json"])
        self.assertEqual(len(section["plan.json"]["material"]), 3)
        self.assertEqual(sorted(len(t) for t in section["material"].values()), [100, 200])
        self.assertEqual(list(section["existing"]), ["page_intro"])
        self.assertEqual([r["name"] for r in section["left_out"]["material"]], ["big-textbook.txt"])
        self.assertEqual(section["left_out"]["material"][0]["id"], big["id"])
        self.assertEqual([r["file"] for r in section["left_out"]["existing"]], ["quiz_7"])

        self.assertNotIn("buildout_left_out", build_sync.hydrate(self.a, CID))
        got = build_sync.hydrate(self.b, CID)
        self.assertEqual(got["did"], "picked_up")
        note = got["buildout_left_out"]
        self.assertEqual(note["material"], ["big-textbook.txt"])
        self.assertEqual(note["existing"], ["Old quiz (quiz)"])
        self.assertIn("1 of the instructor's 3 files was not carried over", note["sentence"])
        self.assertIn("add them again here", note["sentence"])

        # B sending its copy back must not cost A the file B never had.
        plan = buildout.load(self.bb)
        plan["weeks"][0]["topic"] = "Edited on B"
        buildout.save(self.bb, plan)
        self.assertEqual(build_sync.hydrate(self.b, CID)["did"], "sent")
        self.assertEqual(build_sync.hydrate(self.a, CID)["did"], "picked_up")
        self.assertEqual(buildout.load(self.ba)["weeks"][0]["topic"], "Edited on B")
        self.assertTrue((buildout.folder(self.ba) / "material" / f"{big['id']}.txt").is_file())
        self.assertTrue(existing._text_path(self.ba, "quiz_7").is_file())

    def _both_moved(self):
        self._course_on_a()
        build_sync.hydrate(self.a, CID)
        build_sync.hydrate(self.b, CID)
        plan = buildout.load(self.ba)
        plan["weeks"][0]["topic"] = "From A"
        buildout.save(self.ba, plan)
        self.assertEqual(build_sync.push_now(self.a, CID)["did"], "sent")
        plan = buildout.load(self.bb)
        plan["weeks"][0]["topic"] = "From B"
        buildout.save(self.bb, plan)
        self.bb.save_draft({"id": "onlyb", "kind": "page", "title": "B only", "html": "<p>b</p>"})

    def test_diverged_asks_once_and_take_remote_is_consistent(self):
        self._both_moved()
        out = build_sync.hydrate(self.b, CID)
        self.assertEqual(out["did"], "diverged")
        self.assertEqual(out["remote_machine"], "pc-aa")
        self.assertEqual(buildout.load(self.bb)["weeks"][0]["topic"], "From B", "nothing overwritten")
        self.assertIsNotNone(self.bb.draft("onlyb"))

        build_sync.resolve(self.b, CID, "remote")
        plan = buildout.load(self.bb)
        self.assertEqual(plan["weeks"][0]["topic"], "From A")
        for slot in plan["items"].values():
            self.assertIsNotNone(self.bb.draft(slot["draft_id"]))
        self.assertEqual(len(buildout.material_texts(self.bb, plan)), 2 + 2)
        self.assertEqual(build_sync.hydrate(self.b, CID)["did"], "in_sync")
        self.assertEqual(build_sync.hydrate(self.a, CID)["did"], "in_sync")

    def test_diverged_take_local_reaches_the_other_pc(self):
        self._both_moved()
        self.assertEqual(build_sync.hydrate(self.b, CID)["did"], "diverged")
        self.assertEqual(build_sync.resolve(self.b, CID, "local")["did"], "sent")
        self.assertEqual(build_sync.hydrate(self.a, CID)["did"], "picked_up")
        self.assertEqual(buildout.load(self.ba)["weeks"][0]["topic"], "From B")
        self.assertIsNotNone(self.ba.draft("onlyb"))
        self.assertEqual(build_sync.hydrate(self.a, CID)["did"], "in_sync")
        self.assertEqual(build_sync.hydrate(self.b, CID)["did"], "in_sync")

    def test_start_over_on_a_reaches_b_and_does_not_come_back(self):
        m1, _ = self._course_on_a()
        build_sync.hydrate(self.a, CID)
        build_sync.hydrate(self.b, CID)
        self.assertIsNotNone(buildout.load(self.bb))

        buildout.discard(self.ba)
        self.assertTrue(build_sync.check(self.a, CID))
        build_sync.flush(CID)
        self.assertIsNone(self._remote()["files"]["buildout"]["plan.json"])

        self.assertEqual(build_sync.hydrate(self.b, CID)["did"], "picked_up")
        self.assertIsNone(buildout.load(self.bb))
        self.assertFalse((buildout.folder(self.bb) / "material" / f"{m1['id']}.txt").exists())
        self.assertIsNotNone(self.bb.draft("d1"), "Start over keeps the drafts, on both PCs")
        self.assertEqual(build_sync.hydrate(self.b, CID)["did"], "in_sync")
        self.assertEqual(build_sync.hydrate(self.a, CID)["did"], "in_sync")
        self.assertIsNone(buildout.load(self.ba), "the plan must not come back to A")

    def test_start_over_that_empties_everything_is_not_undone_by_the_next_open(self):
        buildout.save(self.ba, _plan())
        buildout.add_material(self.ba, "notes.txt", text="notes")
        self.ba.save_draft({"id": "d1", "kind": "page", "title": "W1", "html": "<p>x</p>",
                            "buildout": {"key": "w01-lesson"}})
        build_sync.hydrate(self.a, CID)
        build_sync.hydrate(self.b, CID)
        buildout.discard(self.ba, drafts_too=True)
        # The page reloads at once, before any timer: the hydrate must send the
        # removal, not read the empty folder as a new PC and pull the plan back.
        build_sync.hydrate(self.a, CID)
        self.assertIsNone(buildout.load(self.ba))
        self.assertEqual(self.ba.drafts(), [])
        self.assertEqual(build_sync.hydrate(self.b, CID)["did"], "picked_up")
        self.assertIsNone(buildout.load(self.bb))
        self.assertEqual(self.bb.drafts(), [])

    def test_manifest_and_rubrics_deletion_travels(self):
        self.ba.save_manifest({"course": {"id": CID}, "pages": []})
        self.ba.save_rubrics([{"title": "R"}])
        build_sync.hydrate(self.a, CID)
        build_sync.hydrate(self.b, CID)
        self.assertIsNotNone(self.bb.manifest())
        self.ba.manifest_path.unlink()
        self.assertEqual(build_sync.hydrate(self.a, CID)["did"], "sent")
        self.assertEqual(build_sync.hydrate(self.b, CID)["did"], "picked_up")
        self.assertIsNone(self.bb.manifest())
        self.assertEqual(self.bb.rubrics(), [{"title": "R"}])
        self.assertEqual(build_sync.hydrate(self.a, CID)["did"], "in_sync")
        self.assertIsNone(self.ba.manifest(), "a removed manifest must not come back")

    def test_an_older_replica_without_the_keys_removes_nothing(self):
        self.bb.save_manifest({"course": {"id": CID}})
        buildout.save(self.bb, _plan())
        build_sync.apply(self.bb, {"files": {"drafts": {}, "state.json": {"course_id": CID}}})
        self.assertIsNotNone(self.bb.manifest())
        self.assertIsNotNone(buildout.load(self.bb))

    def test_work_never_sent_from_b_is_not_overwritten(self):
        self._course_on_a()
        build_sync.hydrate(self.a, CID)
        self.bb.save_draft({"id": "bwork", "kind": "page", "title": "B's own", "html": "<p>b</p>"})
        self.assertEqual(build_sync.hydrate(self.b, CID)["did"], "diverged")
        self.assertIsNotNone(self.bb.draft("bwork"))

    def test_backups_and_last_push_are_never_in_the_replica(self):
        self._course_on_a()
        self.ba.backups_dir.mkdir(parents=True, exist_ok=True)
        (self.ba.backups_dir / "syllabus-old.html").write_text("<p>OLD-SYLLABUS-BODY</p>", encoding="utf-8")
        self.ba.save_last_push({"result": "LAST-PUSH-MARK"})
        build_sync.hydrate(self.a, CID)
        blob = self.client.files[(FOLDER, KEY)].decode("utf-8")
        self.assertNotIn("OLD-SYLLABUS-BODY", blob)
        self.assertNotIn("LAST-PUSH-MARK", blob)
        self.assertNotIn("backups", json.loads(blob)["payload"]["files"])
        build_sync.hydrate(self.b, CID)
        self.assertFalse(self.bb.backups_dir.exists() and any(self.bb.backups_dir.iterdir()))
        self.assertIsNone(self.bb.last_push())


if __name__ == "__main__":
    unittest.main()
