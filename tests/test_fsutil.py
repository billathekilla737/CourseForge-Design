"""A state file is swapped into place; on Windows the swap can be refused for
a moment while something else has the old file open. That is waited out."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from courseforge import fsutil  # noqa: E402


class TheSwap(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-fsutil-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src, self.dst = self.tmp / "a.json.tmp", self.tmp / "a.json"
        self.src.write_text("new", encoding="utf-8")
        self.dst.write_text("old", encoding="utf-8")

    def refusing(self, times, exc=PermissionError(13, "Access is denied")):
        import os
        real, calls = os.replace, []

        def replace(src, dst):
            calls.append(1)
            if len(calls) <= times:
                raise exc
            return real(src, dst)
        return mock.patch.object(fsutil.os, "replace", replace), calls

    def test_it_swaps(self):
        fsutil.replace(self.src, self.dst)
        self.assertEqual(self.dst.read_text(encoding="utf-8"), "new")
        self.assertFalse(self.src.exists())

    def test_a_file_in_use_for_a_moment_is_waited_out(self):
        patch, calls = self.refusing(3)
        with patch, mock.patch.object(fsutil.time, "sleep") as sleep:
            fsutil.replace(self.src, self.dst)
        self.assertEqual(len(calls), 4)
        self.assertEqual(sleep.call_count, 3)
        self.assertEqual(self.dst.read_text(encoding="utf-8"), "new")

    def test_one_that_never_clears_is_raised_and_the_old_file_is_whole(self):
        patch, calls = self.refusing(99)
        with patch, mock.patch.object(fsutil.time, "sleep"):
            with self.assertRaises(PermissionError):
                fsutil.replace(self.src, self.dst)
        self.assertEqual(len(calls), fsutil.TRIES)
        self.assertEqual(self.dst.read_text(encoding="utf-8"), "old")

    def test_any_other_error_is_raised_at_once(self):
        patch, calls = self.refusing(99, FileNotFoundError(2, "gone"))
        with patch, mock.patch.object(fsutil.time, "sleep") as sleep:
            with self.assertRaises(FileNotFoundError):
                fsutil.replace(self.src, self.dst)
        self.assertEqual((len(calls), sleep.call_count), (1, 0))

    def test_the_state_writers_use_it(self):
        for rel in ("docs/gateway.py", "pdf/course_pdfs.py", "a11y/workdir.py", "content/paths.py",
                    "content/sync.py", "courseops/common.py", "store.py", "visit/core.py"):
            src = (REPO / "courseforge" / rel).read_text(encoding="utf-8")
            self.assertIn("fsutil.replace(tmp, path)", src, rel)


if __name__ == "__main__":
    unittest.main()
