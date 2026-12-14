"""Time estimates: "about 12 minutes" before a long job, from this computer's
own record of how long getting a course ready has taken."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from courseforge.visit import core, estimate as est
from tests.test_visit_sections import App, COURSES, REPO


class NoCanvas:
    def __getattr__(self, name):
        raise AssertionError(f"the estimate called Canvas: {name}")


def run(seconds, counts, fix_pdfs=True, ok=True, steps=None):
    """One history line, shaped as core._remember_timing writes it."""
    if steps is None:
        steps = {"reading the pages": 0, "PowerPoint files": 0, "Word files": 0, "PDFs": 0,
                 "the syllabus statements": 0}
    return {"at": "2026-12-01T10:00:00+00:00", "course_id": "9", "seconds": seconds,
            "fix_pdfs": fix_pdfs, "counts": counts, "ok": ok,
            "steps": [{"what": k, "seconds": v, "ok": True} for k, v in steps.items()]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-estimate-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = App(self.tmp / "data", NoCanvas(), COURSES)

    def history(self, lines):
        path = core.history_path(self.app, "101")
        path.write_text("".join(json.dumps(x) + "\n" for x in lines) + "not json\n", encoding="utf-8")

    def lists(self, cid, pptx=None, docx=None, pdf=None):
        root = Path(self.app.course_dir(cid))
        for kind_id, n in (("pptx", pptx), ("docx", docx)):
            if n is not None:
                core._write(root / "docs" / kind_id / "files.json",
                            {"at": "2026-12-01", "files": [{"id": i} for i in range(n)]})
        if pdf is not None:
            core._write(root / "pdf" / "files.json", {"at": "2026-12-01", "files": [{"id": i} for i in range(pdf)]})


class NoHistory(Base):
    def test_an_honest_first_guess(self):
        out = est.estimate(self.app, ["101"], fix_pdfs=True)
        self.assertEqual(out["text"], "Probably 5 to 15 minutes; this computer has not done one yet, "
                                      "so that is a first guess.")
        self.assertEqual(out["basis"]["method"], "first_guess")
        self.assertEqual(out["basis"]["runs"], 0)

    def test_a_first_guess_still_uses_the_file_counts(self):
        self.lists("101", pptx=0, docx=0, pdf=0)
        out = est.estimate(self.app, ["101"])
        self.assertTrue(out["text"].startswith("Probably"), out["text"])
        self.assertLess(out["seconds"], 300)


class HistoryButNoLists(Base):
    def test_the_typical_time_per_course_failed_runs_and_outliers_left_out(self):
        good = [run(s, {"pages": 10, "pptx": 5, "docx": 5, "pdf": 5}) for s in (600, 620, 580, 610, 590)]
        slept = run(9000, {"pages": 10, "pptx": 5, "docx": 5, "pdf": 5})        # a laptop that slept
        failed = run(30, {"pages": 0, "pptx": 0, "docx": 0, "pdf": 0}, ok=False)
        self.history(good + [slept, failed])
        out = est.estimate(self.app, ["101"])
        self.assertEqual(out["basis"]["courses"][0]["how"], "typical")
        self.assertAlmostEqual(out["seconds"], 600, delta=15)
        self.assertEqual(out["text"], "About 10 minutes, going by the last 6 times on this computer.")

    def test_several_courses_add_up(self):
        self.history([run(600, {}) for _ in range(4)])
        out = est.estimate(self.app, ["101", "102", "103"])
        self.assertEqual(out["text"], "About 30 minutes for the 3 courses, going by the last 4 times "
                                      "on this computer.")

    def test_one_run_is_said_to_be_one(self):
        self.history([run(240, {})])
        self.assertEqual(est.estimate(self.app, ["101"])["text"],
                         "Roughly 4 minutes, going by the one time on this computer.")


class HistoryAndLists(Base):
    def steps(self, pages, pptx, docx, pdf, syl=5):
        return {"reading the pages": pages, "PowerPoint files": pptx, "Word files": docx,
                "PDFs": pdf, "the syllabus statements": syl}

    def test_counts_times_the_learned_rates(self):
        # 6 s per deck, 4 s per document; PDFs 30 s each with repair, 2 s without.
        lines = []
        for k in range(4):
            lines.append(run(0, {"pages": 20, "pptx": 10, "docx": 5, "pdf": 4}, fix_pdfs=True,
                             steps=self.steps(20, 60, 20, 120)))
            lines.append(run(0, {"pages": 20, "pptx": 10, "docx": 5, "pdf": 4}, fix_pdfs=False,
                             steps=self.steps(20, 60, 20, 8)))
        for line in lines:
            line["seconds"] = sum(s["seconds"] for s in line["steps"])
        # A failed run with absurd times, and one outlier rate, change nothing.
        lines.append(run(5000, {"pages": 1, "pptx": 1, "docx": 1, "pdf": 1}, ok=False,
                         steps=self.steps(1000, 1000, 1000, 1000)))
        out_rate = run(1, {"pages": 20, "pptx": 1, "docx": 5, "pdf": 4}, fix_pdfs=True,
                       steps=self.steps(20, 900, 20, 120))
        out_rate["seconds"] = 1065
        lines.append(out_rate)
        self.history(lines)
        self.lists("201", pptx=20, docx=0, pdf=10)
        # pages unknown: the typical pages step (20 s); 20 decks x 6; no documents; 10 PDFs.
        with_fix = est.estimate(self.app, ["201"], fix_pdfs=True)
        self.assertEqual(with_fix["basis"]["courses"][0]["how"], "files")
        self.assertAlmostEqual(with_fix["seconds"], 5 + 20 + 120 + 0 + 300, delta=1)
        self.assertEqual(with_fix["text"], "About 7 minutes, going by the last 9 times on this computer.")
        without = est.estimate(self.app, ["201"], fix_pdfs=False)
        self.assertAlmostEqual(without["seconds"], 5 + 20 + 120 + 0 + 20, delta=1)

    def test_pages_already_read_cost_nothing(self):
        self.history([run(100, {"pages": 50, "pptx": 0, "docx": 0, "pdf": 0},
                          steps=self.steps(90, 1, 1, 1, 7)) for _ in range(3)])
        self.lists("201", pptx=0, docx=0, pdf=0)
        before = est.estimate(self.app, ["201"])["seconds"]
        from unittest import mock
        with mock.patch.object(est, "load_manifest", return_value={"items": [1]}):
            after = est.estimate(self.app, ["201"])["seconds"]
        self.assertAlmostEqual(before - after, 90, delta=1)


class Words(unittest.TestCase):
    def test_rounding(self):
        cases = {5: "a few seconds", 44: "40 seconds", 104: "100 seconds", 125: "2 minutes",
                 7 * 60 + 40: "8 minutes", 14 * 60 + 20: "15 minutes", 80 * 60: "1 hour 20 minutes",
                 120 * 60 + 200: "2 hours"}
        for secs, text in cases.items():
            self.assertEqual(est.say(secs), text, secs)
        self.assertEqual(est.say_range(300, 900), "5 to 15 minutes")
        self.assertEqual(est.say_range(600, 610), "10 minutes")

    def test_robust_median(self):
        self.assertAlmostEqual(est.robust_median([10, 11, 12, 1000]), 11, delta=0.6)
        self.assertEqual(est.robust_median([]), None)
        self.assertEqual(est.robust_median([7]), 7)

    def test_failed_runs_are_not_learned_from(self):
        runs = est.good_runs([run(100, {}), run(5, {}, ok=False), run(0, {})])
        self.assertEqual([r["seconds"] for r in runs], [100])


class TheRouteAndTheScript(Base):
    def test_route(self):
        from courseforge import routing
        from courseforge.visit import routes  # noqa: F401
        self.assertIn("/api/visit/estimate", {r.pattern for r in routing.ROUTER.routes})
        with self.assertRaises(ValueError):
            est.estimate(self.app, [])

    def test_the_script_returns_text_or_nothing(self):
        js = (REPO / "courseforge" / "web" / "js" / "visit_estimate.js").read_text(encoding="utf-8")
        self.assertIn("EXT.estimate = async", js)
        self.assertIn("api('/visit/estimate'", js)
        self.assertIn("return '';", js)


if __name__ == "__main__":
    unittest.main(verbosity=2)
