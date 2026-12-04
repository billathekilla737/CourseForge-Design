"""StateSyncer: the Canvas user-files copy of a designer's saved work."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from courseforge import statesync


class FakeClient:
    def __init__(self):
        self.files = {}
        self.quota = {"quota": 10_000_000, "quota_used": 100}

    def user_folder_files(self, folder="canvas-grader"):
        out = []
        for (fold, name), blob in self.files.items():
            if fold == folder:
                out.append({"display_name": name, "filename": name,
                            "url": f"mem://{fold}/{name}", "id": 1})
        return out

    def read_file_bytes(self, url: str) -> bytes:
        _, _, rest = url.partition("mem://")
        folder, _, name = rest.rpartition("/")
        return self.files[(folder, name)]

    def upload_user_file(self, name, payload, folder="canvas-grader",
                         content_type="application/octet-stream"):
        self.files[(folder, name)] = payload
        return {"id": 99, "display_name": name, "folder": folder}

    def user_quota(self):
        return dict(self.quota)

    def read_user_named(self, name, folder="courseforge-design/state"):
        return self.files.get((folder, name))

    def quota_headroom(self, need=0):
        cap = int(self.quota.get("quota") or 0)
        used = int(self.quota.get("quota_used") or 0)
        return {"quota": cap, "quota_used": used,
                "ok": True if not cap else (used + int(need) <= cap)}


def _app(tmp: Path):
    cfg = SimpleNamespace(
        data=tmp, state_to_canvas=True, allow_canvas_writes=True, state_sync_s=90,
    )
    app = SimpleNamespace(cfg=cfg, machine={"id": "aa", "name": "pc-a"},
                          client=FakeClient())
    app.state_sync = statesync.StateSyncer(app)
    return app


class StateSyncerTests(unittest.TestCase):
    def test_each_course_gets_its_own_folder(self):
        self.assertEqual(statesync.folder_for("build-9.json"), "courseforge-design/courses/9")
        self.assertEqual(statesync.folder_for(statesync.assistant_key(12)),
                         "courseforge-design/courses/12")
        self.assertEqual(statesync.folder_for("settings.json"), "courseforge-design/state")
        self.assertEqual(statesync.folder_for("build-x.json"), "courseforge-design/state")

    def test_status_without_a_key_is_a_summary(self):
        """/api/health asks with no key. That must not raise: it is the first
        call the page makes, and an error there reads as "server down"."""
        a = _app(Path(tempfile.mkdtemp()))
        out = a.state_sync.status()
        self.assertEqual(out["folder"], "courseforge-design/courses")
        self.assertEqual(out["waiting"], [])
        a.state_sync.mark(statesync.build_key(9))
        self.assertEqual(a.state_sync.status()["waiting"], ["build-9.json"])

    def test_seed_then_pickup(self):
        tmp = Path(tempfile.mkdtemp())
        a = _app(tmp / "a")
        b = _app(tmp / "b")
        b.client = a.client
        key = statesync.build_key(9)
        seeded = a.state_sync.hydrate(key, {"v": 1})
        self.assertIn(seeded["did"], ("seeded", "sent"))
        self.assertIn(("courseforge-design/courses/9", key), a.client.files)

        got = []
        picked = b.state_sync.hydrate(key, {}, apply=got.append)
        self.assertEqual(picked["did"], "picked_up")
        self.assertEqual(got, [{"v": 1}])

    def _two_machines_that_both_moved(self):
        tmp = Path(tempfile.mkdtemp())
        a = _app(tmp / "a")
        b = _app(tmp / "b")
        b.client = a.client
        key = statesync.build_key(9)
        a.state_sync.hydrate(key, {"v": 1})
        b.state_sync.hydrate(key, {})
        self.assertEqual(b.state_sync.hydrate(key, {"v": 2})["did"], "sent")
        return a, key

    def test_diverge_does_not_clobber(self):
        a, key = self._two_machines_that_both_moved()
        applied = []
        out = a.state_sync.hydrate(key, {"v": 3}, apply=applied.append)
        self.assertEqual(out["did"], "diverged")
        self.assertEqual(applied, [], "a diverged key must not overwrite local work")

    def test_resolve_remote(self):
        a, key = self._two_machines_that_both_moved()
        a.state_sync.hydrate(key, {"v": 3})
        applied = []
        a.state_sync.resolve(key, "remote", apply=applied.append)
        self.assertEqual(applied, [{"v": 2}])

    def test_assistant_chat_seeds_then_picks_up(self):
        from courseforge.assistant import sync as asst_sync
        tmp = Path(tempfile.mkdtemp())
        a = _app(tmp / "a")
        b = _app(tmp / "b")
        b.client = a.client
        b.machine = {"id": "bb", "name": "pc-b"}
        a_dir = a.cfg.data / "9" / "assistant"
        a_dir.mkdir(parents=True)
        (a_dir / "conversation.txt").write_text("[You] hello from A\n", encoding="utf-8")
        (a_dir / "mode.json").write_text(json.dumps({"mode": "plan"}), encoding="utf-8")
        (a_dir / "session.json").write_text(json.dumps({
            "session_id": "11111111-1111-1111-1111-111111111111",
            "started": "now",
        }), encoding="utf-8")
        (a_dir / "settings.json").write_text(json.dumps({"hooks": "this-pc"}), encoding="utf-8")
        payload = asst_sync.pack(a_dir, "9", "aa")
        self.assertIn("hello from A", payload["files"]["conversation.txt"])
        self.assertEqual(payload["files"]["mode.json"]["mode"], "plan")
        self.assertNotIn("settings.json", payload["files"])
        same = tmp / "same-pc"
        same.mkdir()
        asst_sync.apply(same, payload, "aa")
        self.assertTrue((same / "session.json").is_file(),
                        "the same PC should keep the Claude session id")
        seeded = a.state_sync.hydrate(statesync.assistant_key("9"), payload)
        self.assertIn(seeded["did"], ("seeded", "sent", "push"))

        b_dir = b.cfg.data / "9" / "assistant"
        picked = b.state_sync.hydrate(
            statesync.assistant_key("9"),
            asst_sync.pack(b_dir, "9", "bb"),
            apply=lambda body: asst_sync.apply(b_dir, body, "bb"),
        )
        self.assertEqual(picked["did"], "picked_up")
        self.assertIn("hello from A", (b_dir / "conversation.txt").read_text(encoding="utf-8"))
        self.assertEqual(json.loads((b_dir / "mode.json").read_text(encoding="utf-8"))["mode"], "plan")
        self.assertFalse((b_dir / "session.json").is_file(),
                         "a Claude session id from another PC must not resume here")
        self.assertFalse((b_dir / "settings.json").is_file())

    def test_assistant_skip_pull_while_session_alive(self):
        from courseforge.assistant import sync as asst_sync
        tmp = Path(tempfile.mkdtemp())
        a = _app(tmp / "a")
        b = _app(tmp / "b")
        b.client = a.client
        a_dir = a.cfg.data / "9" / "assistant"
        a_dir.mkdir(parents=True)
        (a_dir / "conversation.txt").write_text("[You] from A\n", encoding="utf-8")
        a.state_sync.hydrate(statesync.assistant_key("9"), asst_sync.pack(a_dir, "9", "aa"))

        b_dir = b.cfg.data / "9" / "assistant"
        b_dir.mkdir(parents=True)
        (b_dir / "conversation.txt").write_text("[You] live on B\n", encoding="utf-8")
        out = b.state_sync.hydrate(
            statesync.assistant_key("9"),
            asst_sync.pack(b_dir, "9", "aa"),
            apply=lambda body: asst_sync.apply(b_dir, body, "aa"),
            skip_pull=True,
        )
        self.assertEqual(out["did"], "skipped_pull")
        self.assertIn("live on B", (b_dir / "conversation.txt").read_text(encoding="utf-8"))

    def test_build_drafts_seed_then_pick_up(self):
        from courseforge.content.paths import BuildDir
        from courseforge.content import sync as build_sync
        tmp = Path(tempfile.mkdtemp())
        a = _app(tmp / "a")
        b = _app(tmp / "b")
        b.client = a.client
        build_a = BuildDir(a.cfg.data / "9", "9")
        build_a.save_draft({
            "id": "d1", "title": "Week 1", "kind": "page",
            "html": "<p>hello</p>", "placed": None,
        })
        (build_a.backups_dir / "syllabus.html").parent.mkdir(parents=True, exist_ok=True)
        (build_a.backups_dir / "syllabus.html").write_text("<p>old</p>", encoding="utf-8")
        payload = build_sync.pack(build_a, "aa")
        self.assertIn("d1", payload["files"]["drafts"])
        self.assertNotIn("backups", payload["files"])
        a.state_sync.hydrate(statesync.build_key("9"), payload)

        build_b = BuildDir(b.cfg.data / "9", "9")
        picked = b.state_sync.hydrate(
            statesync.build_key("9"),
            build_sync.pack(build_b, "bb"),
            apply=lambda body: build_sync.apply(build_b, body),
        )
        self.assertEqual(picked["did"], "picked_up")
        got = build_b.draft("d1")
        self.assertIsNotNone(got)
        self.assertEqual(got["title"], "Week 1")
        self.assertFalse((build_b.backups_dir / "syllabus.html").is_file())


if __name__ == "__main__":
    unittest.main()
