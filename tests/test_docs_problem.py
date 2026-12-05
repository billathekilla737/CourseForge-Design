"""The Problem column on the Word and PowerPoint tabs.

Real files, built here with python-pptx and python-docx and run through the
real scans, so the column is tested against what a scan actually reports
rather than against a hand-written report.
"""
import io
import shutil
import tempfile
import unittest
from pathlib import Path

from courseforge.docs import gateway

WEB = Path(__file__).resolve().parent.parent / "courseforge" / "web"


def _png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), (200, 120, 40)).save(buf, "PNG")
    return buf.getvalue()


class OfficeProblem(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-docs-problem-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _scan(self, module, path):
        import importlib
        work = self.tmp / ("work-" + path.stem)
        work.mkdir()
        return importlib.import_module("courseforge.docs." + module).scan_report(str(path), str(work))

    def test_a_deck_ranks_missing_alt_text_worst(self):
        from pptx import Presentation
        from pptx.util import Inches
        prs = Presentation()
        blank = prs.slide_layouts[6]                 # no title placeholder
        s1 = prs.slides.add_slide(blank)
        s1.shapes.add_picture(io.BytesIO(_png()), Inches(1), Inches(1))
        s2 = prs.slides.add_slide(blank)
        s2.shapes.add_table(2, 2, Inches(1), Inches(1), Inches(4), Inches(1)).table.first_row = False
        path = self.tmp / "deck.pptx"
        prs.save(str(path))
        p = gateway.office_problem(self._scan("pptx", path))
        self.assertEqual(p["label"], "Missing alt text")
        self.assertEqual(p["severity"], 3)
        self.assertIn("1 picture with no usable description", p["why"])
        self.assertIn("2 slides with no title", p["why"])
        self.assertIn("1 table with no header row", p["why"])

    def test_a_long_document_with_no_headings(self):
        import docx
        d = docx.Document()
        for _ in range(12):
            d.add_paragraph("This paragraph explains the policy on late work in some detail. " * 2)
        path = self.tmp / "syllabus.docx"
        d.save(str(path))
        p = gateway.office_problem(self._scan("docx", path))
        self.assertEqual(p["label"], "No headings")
        self.assertEqual(p["severity"], 3)

    def test_a_clean_file_says_so(self):
        import docx
        d = docx.Document()
        d.add_heading("Week 1", level=1)
        d.add_paragraph("Read chapter one.")
        path = self.tmp / "clean.docx"
        d.save(str(path))
        p = gateway.office_problem(self._scan("docx", path))
        self.assertEqual((p["label"], p["severity"]), ("No problems found", 0))

    def test_an_old_format_is_flagged_before_any_download(self):
        """A .ppt cannot be scanned at all; its name is enough to say so."""
        kind = gateway.KINDS["pptx"]
        it = gateway.Item(meta={"id": "9", "display_name": "Week 3.ppt", "ext": ".ppt"},
                          dir=self.tmp / "9", kind=kind)
        row = it.row()
        self.assertEqual(row["problem"]["label"], "Old format")
        self.assertEqual(row["problem"]["severity"], 3)

    def test_not_scanned_has_no_problem_yet(self):
        kind = gateway.KINDS["docx"]
        it = gateway.Item(meta={"id": "8", "display_name": "Notes.docx", "ext": ".docx"},
                          dir=self.tmp / "8", kind=kind)
        self.assertIsNone(it.row()["problem"])

    def test_find_and_replace_kinds_judge_nothing(self):
        for kid in ("pdf-text", "office-text"):
            self.assertIsNone(gateway.KINDS[kid].adapter.problem({"issues": []}), kid)


class ProblemColumnOnScreen(unittest.TestCase):
    """The page side, read off the source: there is no JavaScript runner here."""

    def test_word_and_powerpoint_show_it_and_sort_worst_first(self):
        docs = (WEB / "js" / "docs.js").read_text(encoding="utf-8")
        self.assertIn("label: 'Problem', key: 'problem'", docs)
        self.assertIn("kind.alt ? [{ label: 'Problem'", docs, "only the a11y kinds get it")
        self.assertIn("defaultSort: kind.alt ? 'issues'", docs)
        comp = (WEB / "js" / "components.js").read_text(encoding="utf-8")
        self.assertIn("label: 'Worst first'", comp)
        self.assertIn("spec.defaultSort", comp)



class UploadCountsOnlyWhatCanGo(unittest.TestCase):
    """Ticking an old .ppt that had never been fetched showed "Upload 1" next
    to a Review that said nothing had been scanned. Upload now counts only
    what the server's push would send, and Review names why a ticked file
    is missing from it."""

    def setUp(self):
        self.docs = (WEB / "js" / "docs.js").read_text(encoding="utf-8")

    def test_the_rule_matches_the_server(self):
        # docs/gateway.py plan(): the source copy is here and scanned, it is not
        # an old format left unconverted, and it has something to send (fixes,
        # or the conversion itself). Already-sent rows are not sent again.
        self.assertIn("const docsCanUpload = it => !!it.scanned && !!it.has_fixes", self.docs)
        self.assertIn("!['unsupported', 'pushed', 'replaced'].includes(it.state)", self.docs)
        src = (Path(gateway.__file__)).read_text(encoding="utf-8")
        self.assertIn("(not it.legacy or it.converts)", src)
        self.assertIn("it.report is not None and it.has_changes()", src)

    def test_both_the_button_and_its_count_use_it(self):
        self.assertIn("canApply: docsCanUpload", self.docs)
        self.assertIn("docsCanUpload(it)).length", self.docs)

    def test_review_says_why_a_ticked_file_is_missing(self):
        self.assertIn("could not be converted", self.docs)
        self.assertIn("r.convert_error", self.docs, "the converter's own reason is shown")
        self.assertIn("not scanned yet", self.docs)
        self.assertIn("r.scanned && r.state !== 'unsupported'", self.docs,
                      "an old format with a report must not be offered for review")
        comp = (WEB / "js" / "components.js").read_text(encoding="utf-8")
        self.assertIn("old format: cannot be checked here", comp)


if __name__ == "__main__":
    unittest.main(verbosity=2)
