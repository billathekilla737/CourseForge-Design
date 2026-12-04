"""Readable data folders: "<id> - <name>", found by the number at the front.

Covers the names and the lookup. Scratch folders only; nothing here touches the
real data/ or Canvas.
"""
import shutil
import tempfile
import unittest
from pathlib import Path

from courseforge import folders, ledger
from courseforge.store import Store


class Names(unittest.TestCase):
    def test_leading_id(self):
        self.assertEqual(folders.leading_id("734736"), "734736")
        self.assertEqual(folders.leading_id("734736 - 3D Game Engine I (Fall 2026)"), "734736")
        self.assertIsNone(folders.leading_id("a11y"))
        self.assertIsNone(folders.leading_id("734736_essay.docx"))
        self.assertIsNone(folders.leading_id("2024 notes"))
        self.assertEqual(folders.id_of(Path("x") / "16404855 - Practice 6"), "16404855")
        self.assertEqual(folders.id_of(Path("x") / "audit"), "audit")

    def test_course_label_has_title_and_term(self):
        course = {"title": "3D Game Engine I", "term_label": "Fall 2026"}
        self.assertEqual(folders.course_label(course, 734736),
                         "734736 - 3D Game Engine I (Fall 2026)")
        sandbox = {"title": "Sandbox_Z", "term_label": "Sandboxes and other"}
        self.assertEqual(folders.course_label(sandbox, 1), "1 - Sandbox_Z")
        self.assertEqual(folders.course_label(None, 5), "5")

    def test_cut_at_a_word_and_never_ending_in_punctuation(self):
        self.assertEqual(folders.label(1, "Week 1 Quiz - What Is a Game (Intro)", 30),
                         "1 - Week 1 Quiz - What Is a Game")
        self.assertEqual(folders.label(1, "Supercalifragilisticexpialidocious", 10),
                         "1 - Supercalif")

    def test_forbidden_characters_and_fallback(self):
        self.assertEqual(folders.label(7, 'Unit 2: "Sheets"?', 30), "7 - Unit 2 - Sheets")
        self.assertEqual(folders.label(7, "???", 30), "7")
        self.assertEqual(folders.label(7, "Anything", 2), "7")

    def test_room_keeps_paths_under_windows_limit(self):
        base = Path("C:/") / ("d" * 200)
        cap = folders.room(base, "16404855", 40, 30)
        self.assertLessEqual(len(str(base.absolute())) + 1 + 8 + 3 + cap + 40, folders.MAX_PATH)
        self.assertEqual(folders.room(Path("C:/data"), "1", 10, 30), 30)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-folders-"))
        self.root = self.tmp / "data"
        self.store = Store(self.root)
        folders.forget()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(folders.forget)

    def known_course(self):
        self.store.save_courses([{"id": 734736, "title": "3D Game Engine I",
                                  "term_label": "Fall 2026"}])


class Lookup(Fixture):
    def test_a_new_course_gets_a_name(self):
        self.known_course()
        cdir = self.store.course_dir(734736)
        self.assertEqual(cdir.name, "734736 - 3D Game Engine I (Fall 2026)")

    def test_an_older_bare_folder_is_still_found(self):
        (self.root / "734736").mkdir(parents=True)
        self.known_course()
        self.assertEqual(self.store.course_dir(734736), self.root / "734736")
        self.assertEqual(len(list(self.root.iterdir())), 2)    # + courses.json

    def test_a_canvas_rename_keeps_the_old_folder_working(self):
        self.known_course()
        cdir = self.store.course_dir(734736)
        self.store.save_courses([{"id": 734736, "title": "Engine One", "term_label": "Fall 2026"}])
        self.assertEqual(self.store.course_dir(734736), cdir)

    def test_find_creates_nothing(self):
        self.assertIsNone(self.store.find_course_dir(1))
        self.assertFalse((self.root / "1").exists())

    def test_ids_are_still_checked(self):
        with self.assertRaises(ValueError):
            self.store.course_dir("../x")
        with self.assertRaises(ValueError):
            self.store.course_dir("2 - name")

    def test_ledger_takes_the_id_from_a_named_folder(self):
        self.known_course()
        cdir = self.store.course_dir(734736)
        from courseforge import audit
        seen = {}
        original = audit.record
        audit.record = lambda *a, **k: seen.update(k)
        try:
            ledger.record(cdir, "a11y", "did a thing")
        finally:
            audit.record = original
        self.assertEqual(seen["course_id"], "734736")


if __name__ == "__main__":
    unittest.main()
