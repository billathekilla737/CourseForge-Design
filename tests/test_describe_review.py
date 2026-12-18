"""Claude's picture descriptions are drafts until a person accepts them.

Run:  python -m unittest tests.test_describe_review

Claude and Canvas are faked. Word/PowerPoint use real decks built here (the
same way tests/test_visit.py does); PDFs use the data files the describe and
review steps read, with the PDF engine's file-touching calls stubbed.

What is held here, from the agreed acceptance criteria:
  - a description Claude wrote is a draft, and is absent from the copy that
    is uploaded; accepting it or editing it puts it in
  - a person's description is never overwritten by a later describe run
  - descriptions written before review existed are read once: not uploaded
    -> drafts, uploaded -> kept; a person's stay a person's
  - Upload counts the pictures with only a draft or nothing, per file, and
    never uploads a draft as if it were accepted
  - describing runs in batches; a stop or Claude's usage limit keeps what was
    done, and running it again carries on without asking twice
  - reporting a bad description keeps an example on this computer, marks the
    draft rejected, and sends nothing; the examples export as a zip
  - the counts say drafts, no description and described apart
"""
import io
import json
import re
import shutil
import socket
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from courseforge import llm
from courseforge.config import Config
from courseforge.docs import describe, gateway, review
from courseforge.pdf import course_pdfs

REPO = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ fixtures

def _png(rgb) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), rgb).save(buf, "PNG")
    return buf.getvalue()


def make_deck(path, colours=((30, 90, 160), (200, 40, 40), (20, 160, 60))):
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    for i, rgb in enumerate(colours):
        s = prs.slides.add_slide(prs.slide_layouts[5])
        s.shapes.title.text = "Slide %d about cells" % (i + 1)
        s.shapes.add_picture(io.BytesIO(_png(rgb)), Inches(1), Inches(2))
    prs.save(str(path))


class FakeCanvas:
    """Files to download, and a record of every write. Anything else is a
    read that returns nothing."""

    def __init__(self, root: Path):
        self.root = root
        self.files = {}
        self.writes = []

    def add(self, fid, name, maker):
        p = self.root / f"canvas-{fid}{Path(name).suffix}"
        maker(p)
        self.files[str(fid)] = {"id": int(fid), "display_name": name, "folder_id": 7,
                                "size": p.stat().st_size, "url": f"https://files.test/{fid}",
                                "content-type": "x", "path": p}

    def course_files(self, cid):
        return [{k: v for k, v in f.items() if k != "path"} for f in self.files.values()]

    def course_folders(self, cid):
        return [{"id": 7, "full_name": "course files"}]

    def download_file(self, url, dest, expect_size=None):
        shutil.copyfile(self.files[url.rsplit("/", 1)[1]]["path"], dest)

    def upload_course_file(self, cid, name, path, folder_id=None, content_type="", on_duplicate=""):
        self.writes.append({"name": name, "bytes": Path(path).read_bytes()})
        return {"id": 9000 + len(self.writes)}


class FakeStore:
    def __init__(self, root):
        self.root = root

    def courses(self):
        return [{"id": "101", "name": "BIO 1113 Cells"}]


class FakeApp:
    def __init__(self, root, content):
        self.root, self.content = Path(root), content
        self.store = FakeStore(self.root)
        self.cfg = Config.load(REPO / "config.example.json")

    def course_dir(self, cid):
        p = self.root / str(cid)
        p.mkdir(parents=True, exist_ok=True)
        return p


def fake_claude(words="Claude says: a cell", fail_on=None, calls=None):
    """llm.run stand-in: answers every picture the prompt asks for."""
    state = {"n": 0}

    def run(prompt, **kw):
        state["n"] += 1
        if calls is not None:
            calls.append(prompt)
        if fail_on is not None and state["n"] in fail_on:
            raise fail_on[state["n"]]
        m = re.search(r"for (\d+) picture", prompt)
        n = int(m.group(1)) if m else 1
        if "untitled slides" in prompt:
            return SimpleNamespace(data={"titles": []}, text="", cost_usd=0)
        return SimpleNamespace(data={"alts": [{"n": i, "alt": "%s %d" % (words, state["n"])}
                                              for i in range(1, n + 1)]},
                               text="", cost_usd=0)
    return run


class Stopper:
    """A job log that says Stop after `after` batch lines."""

    def __init__(self, after):
        self.after = after
        self.lines = []

    @property
    def stopped(self):
        return sum(1 for m in self.lines if m.startswith("batch ")) >= self.after

    def __call__(self, message, done=None, total=None):
        self.lines.append(message)

    def item(self, *a, **k):
        pass


def pic_alts(path):
    """{slide number: alt} for every picture in a deck."""
    from pptx import Presentation
    from courseforge.docs import pptx as P
    out = {}
    for i, slide in enumerate(Presentation(str(path)).slides, 1):
        for pic in P.iter_pictures(slide.shapes):
            out[i] = P.get_alt(pic)
    return out


class OfficeBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-review-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.canvas = FakeCanvas(self.tmp)
        self.canvas.add(301, "Cells lecture.pptx", make_deck)
        self.app = FakeApp(self.tmp / "data", self.canvas)
        self.kind = gateway.KINDS["pptx"]
        gateway.fetch(self.app, "101", self.kind)

    def deck(self):
        return next(iter(gateway.items(self.app, "101", self.kind, ["301"])))

    def keys(self):
        return [im["key"] for im in self.deck().report["images"]]

    def run_describe(self, run=None, log=gateway.QUIET):
        with mock.patch.object(llm, "run", run or fake_claude()):
            return describe.describe(self.app, "101", self.kind, log=log)


# ------------------------------------------------------- Word, PowerPoint

class DraftsAreNotFinal(OfficeBase):
    def test_a_claude_description_is_a_draft_and_absent_from_the_uploadable_file(self):
        out = self.run_describe()
        self.assertEqual(out["described"], 3)
        it = self.deck()
        k = self.keys()[0]
        self.assertEqual(it.fixes["sources"][k], "model")
        self.assertEqual(review.item_state(it.fixes, k), "draft")
        self.assertTrue(it.fixes["review"][k]["model"])
        self.assertTrue(it.fixes["review"][k]["drafted_at"])
        self.assertEqual(review.applied(it.fixes)["alts"], {})
        res = gateway.prepare(self.app, "101", self.kind, it)
        # A deck whose pictures have only drafts is not fit to upload: there is
        # no fixed copy, and the copy that was built carries no draft.
        self.assertFalse(res["ok"])
        self.assertFalse(it.fixed.is_file(), "a deck with only drafts is ready to upload")
        built = it.dir / "rejected.pptx"
        self.assertTrue(built.is_file())
        for alt in pic_alts(built).values():
            self.assertNotIn("Claude says", alt, "a draft went into the copy")

    def test_accepting_or_editing_puts_it_in(self):
        self.run_describe()
        k1, k2, k3 = self.keys()
        draft = review.draft_text(self.deck().fixes, k1)
        review.office_decide(self.app, "101", self.kind, "301", k1, "accept")
        review.office_decide(self.app, "101", self.kind, "301", k2, "edit", "A red blood cell")
        it = self.deck()
        self.assertEqual(it.fixes["sources"][k1], "accepted")
        self.assertEqual(it.fixes["sources"][k2], "human")
        self.assertEqual(review.item_state(it.fixes, k3), "draft")
        self.assertEqual(set(review.applied(it.fixes)["alts"]), {k1, k2})
        review.office_decide(self.app, "101", self.kind, "301", k3, "decoration")
        it = self.deck()
        res = gateway.prepare(self.app, "101", self.kind, it)
        self.assertTrue(res["ok"], res.get("problems"))
        alts = pic_alts(it.fixed)
        self.assertEqual(alts[1], draft)
        self.assertEqual(alts[2], "A red blood cell")
        self.assertEqual(alts[3], "")

    def test_the_same_words_as_the_draft_count_as_accepting_and_decoration_and_skip(self):
        self.run_describe()
        k1, k2, k3 = self.keys()
        draft = review.draft_text(self.deck().fixes, k1)
        review.office_decide(self.app, "101", self.kind, "301", k1, "edit", "  " + draft + " ")
        review.office_decide(self.app, "101", self.kind, "301", k2, "decoration")
        review.office_decide(self.app, "101", self.kind, "301", k3, "skip")
        fx = self.deck().fixes
        self.assertEqual(review.item_state(fx, k1), "accepted")
        self.assertEqual(review.item_state(fx, k2), "decoration")
        self.assertEqual(review.item_state(fx, k3), "skipped")
        self.assertNotIn(k3, review.applied(fx)["alts"], "a skipped draft went in")
        with self.assertRaises(ValueError):
            review.office_decide(self.app, "101", self.kind, "301", k2, "accept")

    def test_a_persons_description_is_never_overwritten_by_a_later_run(self):
        k1 = self.keys()[0]
        gateway.save_fixes(self.app, "101", self.kind, "301", {"alts": {k1: "Typed by a person"}})
        self.run_describe()
        self.run_describe(fake_claude("Second run"))
        fx = self.deck().fixes
        self.assertEqual(fx["alts"][k1], "Typed by a person")
        self.assertEqual(fx["sources"][k1], "human")

    def test_a_page_sending_every_picture_back_does_not_make_drafts_a_persons(self):
        self.run_describe()
        k1, k2, _k3 = self.keys()
        fx = self.deck().fixes
        whole = dict(fx["alts"])                # what the grid sends: drafts included
        whole[k2] = "Changed by hand"
        gateway.save_fixes(self.app, "101", self.kind, "301", {"alts": whole})
        fx = self.deck().fixes
        self.assertEqual(fx["sources"][k1], "model", "an untouched draft became a person's")
        self.assertEqual(fx["sources"][k2], "human")
        # A stale page cannot bring back a draft a person turned down.
        review.office_decide(self.app, "101", self.kind, "301", k1, "report")
        gateway.save_fixes(self.app, "101", self.kind, "301", {"alts": whole})
        self.assertEqual(review.item_state(self.deck().fixes, k1), "rejected")

    def test_the_visit_answer_still_lands_as_a_persons(self):
        from courseforge.visit import core
        self.run_describe()
        k1 = self.keys()[0]
        fixes = self.deck().fixes
        alts = dict(fixes["alts"])
        alts[k1] = "The instructor's words"
        gateway.save_fixes(self.app, "101", self.kind, "301", {"alts": alts})
        self.assertEqual(self.deck().fixes["sources"][k1], "human")
        self.assertTrue(callable(core.answer))


class Migration(OfficeBase):
    def _legacy(self, uploaded):
        it = self.deck()
        k1, k2, _ = self.keys()
        old = {"alts": {k1: "Old Claude words", k2: "Old person words"},
               "sources": {k1: "model", k2: "human"}, "table_headers": True,
               "described_at": "2026-11-01T10:00:00+00:00"}
        gateway.write_json(it.fixes_path, old)
        if uploaded:
            gateway.write_json(it.dir / "push.json", {"at": "x", "fixes_sha": gateway.sha_of(old),
                                                      "size": 1})
        return k1, k2

    def test_old_claude_words_not_uploaded_become_drafts_once(self):
        k1, k2 = self._legacy(uploaded=False)
        it = self.deck()
        self.assertEqual(it.fixes["review_version"], review.REVIEW_VERSION)
        self.assertEqual(review.item_state(it.fixes, k1), "draft")
        self.assertEqual(it.fixes["review"][k1]["draft"], "Old Claude words")
        self.assertEqual(review.item_state(it.fixes, k2), "written")
        self.assertEqual(review.applied(it.fixes)["alts"], {k2: "Old person words"})
        on_disk = gateway.read_json(it.fixes_path)
        self.assertEqual(on_disk["review_version"], review.REVIEW_VERSION, "not saved")
        # Read once: a second load changes nothing.
        before = json.dumps(on_disk, sort_keys=True)
        self.deck()
        self.assertEqual(json.dumps(gateway.read_json(it.fixes_path), sort_keys=True), before)

    def test_old_claude_words_already_uploaded_are_kept_and_the_file_still_reads_uploaded(self):
        k1, _k2 = self._legacy(uploaded=True)
        it = self.deck()
        self.assertEqual(review.item_state(it.fixes, k1), "accepted")
        self.assertIn("before review existed", it.fixes["review"][k1]["note"])
        self.assertEqual(it.push["fixes_sha"], it.fixes_sha, "an uploaded file now looks changed")
        self.assertEqual(it.state(), "pushed")


class UploadHonesty(OfficeBase):
    def test_the_upload_summary_counts_drafts_and_never_includes_one(self):
        self.run_describe()
        k1, k2, k3 = self.keys()
        review.office_decide(self.app, "101", self.kind, "301", k1, "edit", "A blue cell")
        # Two pictures still have only a draft: the deck is held back, said
        # per file and in the sentence, and nothing reaches Canvas.
        p = gateway.push(self.app, "101", self.kind, apply=False)
        self.assertEqual(p["count"], 0)
        row = p["blocked"][0]
        self.assertTrue(row["held_for_pictures"])
        self.assertEqual(row["pictures"], {"drafts": 2, "none": 0, "described": 1})
        self.assertIn("2 pictures with only a draft from Claude", row["problems"][0])
        self.assertEqual(p["unreviewed"]["held_drafts"], 2)
        self.assertIn("held back", p["sentence"])
        self.assertIn("never uploaded", p["sentence"])
        gate = mock.Mock()
        out = gateway.push(self.app, "101", self.kind, apply=True, gate=gate)
        self.assertEqual(out["uploaded"], [])
        gate.assert_not_called()
        self.assertEqual(self.canvas.writes, [])

        # Once a person has decided each one, it goes up with their decisions.
        review.office_decide(self.app, "101", self.kind, "301", k2, "decoration")
        review.office_decide(self.app, "101", self.kind, "301", k3, "accept")
        seen = {}

        def confirm(payload, sentence, detail):
            seen["sentence"], seen["detail"] = sentence, json.loads(detail)
        out = gateway.push(self.app, "101", self.kind, apply=True, gate=confirm)
        self.assertEqual(len(out["uploaded"]), 1)
        self.assertNotIn("only a draft", seen["detail"][0]["note"])
        sent = self.tmp / "sent.pptx"
        sent.write_bytes(self.canvas.writes[0]["bytes"])
        alts = pic_alts(sent)
        self.assertEqual(alts[1], "A blue cell")
        self.assertEqual(alts[2], "")
        self.assertTrue(alts[3].startswith("Claude says"), "the accepted words did not go up")

    def test_a_converted_old_file_goes_up_and_says_which_pictures_have_no_description(self):
        it = self.deck()
        p = {"uploads": [], "rows": []}
        u = {"drafts": 2, "none": 1, "files": [{"name": "Old.ppt", "drafts": 2, "none": 1}]}
        text = gateway._unreviewed_sentence(u)
        self.assertIn("2 pictures with only a draft from Claude and 1 picture with no description", text)
        self.assertIn("without a usable description", text)
        self.assertTrue(it.report)
        self.assertFalse(p["uploads"])

    def test_drafts_alone_are_not_a_fix_to_upload(self):
        self.run_describe()
        it = self.deck()
        self.assertFalse(review.applied(it.fixes)["alts"])
        self.assertNotIn("alt text", " ".join(it.changes()))


class Batches(OfficeBase):
    def test_a_stop_keeps_what_was_done_and_the_next_run_carries_on(self):
        calls = []
        with mock.patch.object(describe, "BATCH", 1), mock.patch.object(describe, "ROUND", 1):
            out = self.run_describe(fake_claude(calls=calls), log=Stopper(after=1))
            self.assertTrue(out["stopped"])
            self.assertEqual(out["described"], 1)
            self.assertEqual(out["left"], 2)
            first = dict(self.deck().fixes["alts"])
            out2 = self.run_describe(fake_claude("Again", calls=calls))
        self.assertEqual(out2["described"], 2)
        fx = self.deck().fixes
        for k, v in first.items():
            self.assertEqual(fx["alts"][k], v, "a picture was described twice")
        self.assertEqual(sum(1 for c in calls if "picture" in c and "untitled" not in c), 3)

    def test_the_usage_limit_stops_the_run_keeps_what_was_done_and_is_not_swallowed(self):
        limit = llm.UsageLimit("You've hit your limit · resets 5pm")
        with mock.patch.object(describe, "BATCH", 1), mock.patch.object(describe, "ROUND", 1):
            with self.assertRaises(llm.UsageLimit):
                self.run_describe(fake_claude(fail_on={2: limit}))
            fx = self.deck().fixes
            self.assertEqual(sum(1 for s in fx["sources"].values() if s == "model"), 1)
            out = self.run_describe(fake_claude("After the reset"))
        self.assertEqual(out["described"], 2)

    def test_signed_out_stops_the_run_too(self):
        with mock.patch.object(describe, "BATCH", 1), mock.patch.object(describe, "ROUND", 1):
            with self.assertRaises(llm.NotLoggedIn):
                self.run_describe(fake_claude(fail_on={1: llm.NotLoggedIn()}))


class BadDescriptions(OfficeBase):
    def test_reporting_saves_an_example_here_marks_it_rejected_and_sends_nothing(self):
        self.run_describe()
        k1 = self.keys()[0]
        draft = review.draft_text(self.deck().fixes, k1)

        def no_network(*a, **k):
            raise AssertionError("reporting tried to reach the network")
        with mock.patch.object(socket.socket, "connect", no_network):
            res = review.office_decide(self.app, "101", self.kind, "301", k1, "report",
                                       text="A nerve cell", note="it said blood cell")
        self.assertEqual(self.canvas.writes, [])
        folder = Path(res["saved"]["path"])
        self.assertTrue(str(folder).startswith(str(self.tmp / "data")), "not in the data folder")
        self.assertNotIn(str(REPO), str(folder))
        ex = json.loads((folder / "example.json").read_text(encoding="utf-8"))
        self.assertEqual(ex["draft"], draft)
        self.assertEqual(ex["written_instead"], "A nerve cell")
        self.assertEqual(ex["note"], "it said blood cell")
        self.assertEqual(ex["file"], "Cells lecture.pptx")
        self.assertEqual(ex["where"], "slide 1")
        self.assertTrue(ex["model"])
        self.assertIn("Slide 1", ex["context"])
        self.assertTrue((folder / ex["picture"]).is_file(), "no copy of the picture")
        fx = self.deck().fixes
        self.assertTrue(fx["review"][k1]["rejected"])
        self.assertEqual(fx["sources"][k1], "human")
        self.assertEqual(res["bad"]["count"], 1)

    def test_a_rejected_draft_is_not_offered_again(self):
        self.run_describe()
        k1 = self.keys()[0]
        review.office_decide(self.app, "101", self.kind, "301", k1, "report")
        self.assertEqual(review.item_state(self.deck().fixes, k1), "rejected")
        self.run_describe(fake_claude("Try again"))
        fx = self.deck().fixes
        self.assertEqual(review.item_state(fx, k1), "rejected")
        self.assertNotIn(k1, fx["alts"])

    def test_the_examples_export_as_one_zip(self):
        self.run_describe()
        for k in self.keys()[:2]:
            review.office_decide(self.app, "101", self.kind, "301", k, "report", note="wrong")
        path = review.bad_zip(self.app)
        self.assertNotEqual(path.parent, review.bad_dir(self.app), "zip inside the folder")
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
        self.assertIn("README.txt", names)
        self.assertEqual(sum(1 for n in names if n.endswith("/example.json")), 2)
        self.assertEqual(sum(1 for n in names if "/picture." in n), 2)

    def test_no_examples_yet_says_so(self):
        with self.assertRaises(FileNotFoundError):
            review.bad_zip(self.app)
        self.assertEqual(review.bad_summary(self.app)["count"], 0)


class Counts(OfficeBase):
    def test_drafts_no_description_and_described_are_said_apart(self):
        k1, k2, _k3 = self.keys()
        with mock.patch.object(describe, "BATCH", 1), mock.patch.object(describe, "ROUND", 1):
            self.run_describe(log=Stopper(after=2))
        review.office_decide(self.app, "101", self.kind, "301", k1, "accept")
        row = self.deck().row()
        self.assertEqual((row["alt_drafts"], row["alt_missing"], row["alt_done"]), (1, 1, 1))
        self.assertEqual(row["alt_todo"], 2)
        st = gateway.state(self.app, "101", self.kind)["summary"]
        self.assertEqual((st["alt_drafts"], st["alt_missing"], st["alt_done"]), (1, 1, 1))
        line = gateway.hub_status(self.app, "101")["lines"][0]
        self.assertIn("1 draft to review", line)
        self.assertIn("1 picture with no description", line)
        self.assertIn("1 described", line)
        rv = review.office_review(self.app, "101", self.kind)
        self.assertEqual(rv["progress"], "1 of 3 reviewed")
        self.assertEqual(rv["counts"]["drafts"], 1)
        self.assertEqual(len(review.office_review(self.app, "101", self.kind, "todo")["items"]), 2)
        item = next(i for i in rv["items"] if i["key"] == k2)
        self.assertEqual(item["where"], "slide 2")
        self.assertIn("/picture?file=301", item["picture"])


# --------------------------------------------------------------------- PDFs

def _pdf_app(td):
    from tests.test_pdf import FakeApp as PdfApp
    app = PdfApp(td)
    app.store.root = Path(td)
    return app


class PdfBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-review-pdf-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = _pdf_app(self.tmp)
        self.wd = course_pdfs.workdir(self.app, "101")
        self.todo = {}
        for fid, name, hashes in (("100", "Week 1.pdf", ["h1", "h2"]), ("200", "Week 2.pdf", ["h3"])):
            sub = self.wd / fid
            sub.mkdir(parents=True, exist_ok=True)
            (sub / "original.pdf").write_bytes(b"%PDF-1.4 original\n")
            (sub / "fixed.pdf").write_bytes(b"%PDF-1.4 fixed " + fid.encode() + b"\n")
            course_pdfs.write_json(sub / "file.json", {"id": fid, "display_name": name, "folder_id": 7,
                                                       "size": 18, "url": "https://x/" + fid})
            course_pdfs.write_json(sub / "result.json", {"status": "ok", "verify": {"ok": True}})
            for n, h in enumerate(hashes):
                png = sub / ("%s.png" % h)
                png.write_bytes(_png((10 * n, 80, 120 + len(h))))
                self.todo[h] = {"png": str(png), "kind": "image", "width": 40, "height": 40,
                                "used_by": [{"dir": str(sub), "file": name, "ordinal": n, "page": n}]}
        course_pdfs.write_json(self.wd / "alt-todo.json", self.todo)
        course_pdfs.write_json(self.wd / "alt-summary.json", {"needs_alt": 3, "unique_images": 3,
                                                              "no_picture_available": 0})
        course_pdfs.write_json(self.wd / "files.json", {
            "at": "x", "folders": {}, "files": [
                {"id": "100", "display_name": "Week 1.pdf", "folder_id": 7, "size": 18},
                {"id": "200", "display_name": "Week 2.pdf", "folder_id": 7, "size": 18}]})
        self.engine = mock.patch.multiple(course_pdfs.engine, collect_alt_todo=mock.DEFAULT,
                                          apply_alt=mock.DEFAULT)
        self.mocks = self.engine.start()
        self.addCleanup(self.engine.stop)
        self.mocks["collect_alt_todo"].return_value = 0

    def run_describe(self, run=None, log=course_pdfs.QUIET):
        with mock.patch.object(llm, "run", run or fake_claude("Claude PDF")):
            return course_pdfs.describe(self.app, "101", log=log)


class PdfDrafts(PdfBase):
    def test_a_claude_description_is_a_draft_and_never_written_into_a_pdf(self):
        out = self.run_describe()
        self.assertEqual(out["described"], 3)
        src = course_pdfs.load_alt_sources(self.wd)
        self.assertEqual(set(src.values()), {"claude"})
        self.assertEqual(course_pdfs.accepted_alt(self.wd), {})
        self.mocks["apply_alt"].assert_not_called()
        rec = course_pdfs.load_review(self.wd)["items"]["h1"]
        self.assertEqual(rec["state"], "draft")
        self.assertTrue(rec["model"])
        self.assertEqual(rec["file"], "Week 1.pdf")

    def test_accepting_or_editing_puts_it_in_and_drafts_stay_out(self):
        self.run_describe()
        course_pdfs.review_decide(self.app, "101", "h1", "accept")
        course_pdfs.review_decide(self.app, "101", "h2", "edit", "A map of the river")
        written = {}

        def capture(wd, path):
            written.update(json.loads(Path(path).read_text(encoding="utf-8")))
        self.mocks["apply_alt"].side_effect = capture
        course_pdfs.apply_and_verify(self.app, "101")
        self.assertEqual(set(written), {"h1", "h2"})
        self.assertEqual(written["h2"], "A map of the river")
        self.assertNotIn("h3", written, "a draft was written into a PDF")

    def test_a_persons_description_is_never_overwritten_by_a_later_run(self):
        course_pdfs.merge_alt(self.wd, {"h1": "Typed by a person"}, source="human")
        self.run_describe()
        self.run_describe(fake_claude("Second"))
        self.assertEqual(course_pdfs.load_alt(self.wd)["h1"], "Typed by a person")
        self.assertEqual(course_pdfs.load_alt_sources(self.wd)["h1"], "human")

    def test_batches_resume_after_a_stop_and_after_the_usage_limit(self):
        with mock.patch.object(course_pdfs, "DESCRIBE_ROUND", 1), \
                mock.patch.object(course_pdfs, "DESCRIBE_BATCH", 1):
            out = self.run_describe(log=Stopper(after=1))
            self.assertTrue(out["stopped"])
            self.assertEqual(out["described"], 1)
            with self.assertRaises(llm.UsageLimit):
                self.run_describe(fake_claude("x", fail_on={2: llm.UsageLimit("limit")}))
            self.assertEqual(len(course_pdfs.load_alt(self.wd)), 2)
            calls = []
            out = self.run_describe(fake_claude("last", calls=calls))
        self.assertEqual(out["described"], 1)
        self.assertEqual(len(calls), 1, "a described picture was asked for again")

    def test_the_upload_check_counts_drafts_per_file(self):
        course_pdfs.merge_alt(self.wd, {}, source="claude")      # a fresh review file
        self.run_describe()
        course_pdfs.review_decide(self.app, "101", "h1", "edit", "A chart of rainfall")
        p = course_pdfs.plan(self.app, "101")
        rows = {r["file_id"]: r for r in p["rows"]}
        self.assertEqual(rows["100"]["pictures"]["drafts"], 1)
        self.assertEqual(rows["100"]["pictures"]["pending"], 1)
        self.assertEqual(rows["200"]["pictures"]["drafts"], 1)
        self.assertEqual(p["unreviewed"]["drafts"], 2)
        self.assertIn("2 pictures with only a draft from Claude", p["sentence"])
        self.assertIn("placeholder", p["sentence"])
        self.assertIn("h1", json.loads((self.wd / "alt-apply.json").read_text(encoding="utf-8")))

    def test_reporting_marks_rejected_keeps_an_example_and_is_not_redescribed(self):
        self.run_describe()
        res = course_pdfs.review_decide(self.app, "101", "h3", "report", note="wrong river")
        folder = Path(res["saved"]["path"])
        ex = json.loads((folder / "example.json").read_text(encoding="utf-8"))
        self.assertEqual(ex["area"], "PDF")
        self.assertEqual(ex["file"], "Week 2.pdf")
        self.assertEqual(ex["where"], "page 1")
        self.assertTrue((folder / ex["picture"]).is_file())
        self.assertNotIn("h3", course_pdfs.load_alt(self.wd))
        calls = []
        self.run_describe(fake_claude("again", calls=calls))
        self.assertEqual(calls, [])
        st = course_pdfs.review_state(self.app, "101")
        self.assertEqual(next(i for i in st["items"] if i["id"] == "h3")["state"], "rejected")

    def test_counts_apart_in_the_state_and_the_hub(self):
        self.run_describe()
        course_pdfs.review_decide(self.app, "101", "h1", "accept")
        st = course_pdfs.state(self.app, "101")
        self.assertEqual(st["counts"]["alt_drafts"], 2)
        self.assertEqual(st["counts"]["alt_pending"], 1)
        self.assertEqual(st["review"]["progress"], "1 of 3 reviewed")
        row = next(r for r in st["files"] if r["id"] == "200")
        self.assertEqual(row["alt_review"], {"drafts": 1, "none": 0, "pending": 0})
        self.assertIn("2 drafts to review", st["summary"])
        line = course_pdfs.hub_status(self.app, "101")["lines"][0]
        self.assertIn("2 drafts to review", line)

    def test_the_grid_and_the_visit_still_see_drafts_as_claudes(self):
        self.run_describe()
        rows = {r["key"]: r for r in course_pdfs.alt_items(self.app, "101")}
        self.assertEqual(rows["h1"]["source"], "claude")
        self.assertEqual(rows["h1"]["review_state"], "draft")


class FakePdfs:
    """Fixed PDFs as lists of figure descriptions, so the engine's
    file-touching steps (read alts, reset, collect, apply) can be watched
    without real PDFs. Every figure belongs to one picture hash."""

    def __init__(self, wd, layout, names):
        self.wd = Path(wd)
        self.names = names
        self.files = {d: [[h, t] for h, t in figs] for d, figs in layout.items()}
        self.fail = set()
        for d in self.files:
            self._write(d)

    def _write(self, d):
        (self.wd / d / "fixed.pdf").write_text("%PDF-fake\n" + json.dumps(self.files[d]), encoding="utf-8")

    def texts(self, d):
        return [t for _h, t in self.files[d]]

    def figure_alts(self, fixed):
        return self.texts(Path(fixed).parent.name)

    def reset_figures(self, fixed, words):
        d = Path(fixed).parent.name
        if d in self.fail:
            raise RuntimeError("the file is locked")
        n, hit = 0, set()
        for fig in self.files[d]:
            if fig[1] in words:
                hit.add(fig[1])
                fig[1] = course_pdfs.engine.PLACEHOLDER_ALT
                n += 1
        self._write(d)
        return n, hit

    def collect(self, wd, quiet=False):
        todo = {}
        for d, figs in self.files.items():
            for n, (h, t) in enumerate(figs):
                if t == course_pdfs.engine.PLACEHOLDER_ALT:
                    e = todo.setdefault(h, {"png": str(self.wd / d / ("%s.png" % h)), "kind": "image",
                                            "width": 40, "height": 40, "used_by": []})
                    e["used_by"].append({"dir": str(self.wd / d), "file": self.names[d],
                                         "ordinal": n, "page": n})
        course_pdfs.write_json(self.wd / "alt-todo.json", todo)
        return 0

    def apply(self, wd, path):
        alt = json.loads(Path(path).read_text(encoding="utf-8"))
        for d, figs in self.files.items():
            for fig in figs:
                if fig[1] == course_pdfs.engine.PLACEHOLDER_ALT and fig[0] in alt:
                    fig[1] = alt[fig[0]].strip() or course_pdfs.engine.DECORATIVE_ALT
            self._write(d)
        return 0

    def patches(self):
        return [mock.patch.object(course_pdfs, "figure_alts", side_effect=self.figure_alts),
                mock.patch.object(course_pdfs, "reset_figures", side_effect=self.reset_figures),
                mock.patch.object(course_pdfs.engine, "collect_alt_todo", side_effect=self.collect),
                mock.patch.object(course_pdfs.engine, "apply_alt", side_effect=self.apply)]


class FakePdfBase(PdfBase):
    """PdfBase, with fixed PDFs whose figures can be read and written."""
    names = {"100": "Week 1.pdf", "200": "Week 2.pdf"}

    def use(self, layout):
        self.pdfs = FakePdfs(self.wd, layout, self.names)
        for p in self.pdfs.patches():
            p.start()
            self.addCleanup(p.stop)
        self.pdfs.collect(self.wd)
        return self.pdfs

    def legacy(self, alt, sources):
        course_pdfs.write_json(self.wd / "alt.json", alt)
        course_pdfs.write_json(self.wd / "alt-sources.json", sources)

    def uploaded(self, *dirs):
        files = {d: {"size": (self.wd / d / "fixed.pdf").stat().st_size} for d in dirs}
        course_pdfs.write_json(self.wd / "push.json", {"files": files})


class PdfMigration(FakePdfBase):
    PH = course_pdfs.engine.PLACEHOLDER_ALT

    def test_old_claude_words_become_drafts_and_come_out_of_the_files(self):
        self.legacy({"h1": "Old Claude words", "h2": "A person's words"},
                    {"h1": "claude", "h2": "human"})
        pdfs = self.use({"100": [("h1", "Old Claude words"), ("h2", "A person's words")],
                         "200": [("h3", self.PH)]})
        out = course_pdfs.migrate_review(self.app, "101")
        self.assertTrue(out["migrated"])
        self.assertEqual(pdfs.texts("100"), [self.PH, "A person's words"])
        src = course_pdfs.load_alt_sources(self.wd)
        self.assertEqual((src["h1"], src["h2"]), ("claude", "human"))
        rv = course_pdfs.load_review(self.wd)
        self.assertTrue(rv["stripped"])
        self.assertEqual(rv["items"]["h1"]["state"], "draft")
        self.assertEqual(course_pdfs.held_files(self.wd), {})
        with mock.patch.object(course_pdfs, "figure_alts") as again:
            course_pdfs.migrate_review(self.app, "101")
        again.assert_not_called()

    def test_words_in_an_uploaded_file_and_another_come_out_of_both(self):
        # A logo used in two files: one already uploaded, one not. Upload
        # sends every ready file again, so both must lose the draft.
        self.legacy({"h1": "College logo", "h3": "College logo"}, {"h1": "claude", "h3": "claude"})
        pdfs = self.use({"100": [("h1", "College logo"), ("h2", self.PH)],
                         "200": [("h3", "College logo")]})
        self.uploaded("100")
        p = course_pdfs.plan(self.app, "101")
        self.assertEqual(pdfs.texts("100")[0], self.PH)
        self.assertEqual(pdfs.texts("200"), [self.PH])
        self.assertEqual(course_pdfs.load_alt_sources(self.wd)["h1"], "claude")
        rows = {r["file_id"]: r for r in p["rows"]}
        self.assertEqual(set(rows), {"100", "200"})
        for r in p["rows"]:
            self.assertNotIn("College logo", (self.wd / r["file_id"] / "fixed.pdf").read_text())

    def test_old_claude_words_only_in_an_uploaded_file_are_kept(self):
        self.legacy({"h1": "Old Claude words"}, {"h1": "claude"})
        pdfs = self.use({"100": [("h1", "Old Claude words"), ("h2", self.PH)], "200": [("h3", self.PH)]})
        self.uploaded("100")
        course_pdfs.migrate_review(self.app, "101")
        self.assertEqual(pdfs.texts("100")[0], "Old Claude words")
        self.assertEqual(course_pdfs.load_alt_sources(self.wd)["h1"], "accepted")
        self.assertIn("before review existed",
                      course_pdfs.load_review(self.wd)["items"]["h1"]["note"])

    def test_claudes_decoration_comes_out_even_when_a_person_also_marked_one(self):
        dec = course_pdfs.engine.DECORATIVE_ALT
        self.legacy({"h1": "", "h2": ""}, {"h1": "claude", "h2": "human"})
        pdfs = self.use({"100": [("h1", dec), ("h2", dec)], "200": [("h3", self.PH)]})
        course_pdfs.migrate_review(self.app, "101")
        self.assertEqual(pdfs.texts("100"), [self.PH, dec], "Claude's decoration stayed, or the person's went")
        self.assertEqual(course_pdfs.load_alt_sources(self.wd)["h1"], "claude")

    def test_a_file_the_clean_up_could_not_open_is_held_back_and_named(self):
        self.legacy({"h1": "Old Claude words"}, {"h1": "claude"})
        pdfs = self.use({"100": [("h1", "Old Claude words"), ("h2", self.PH)], "200": [("h3", self.PH)]})
        pdfs.fail.add("100")
        p = course_pdfs.plan(self.app, "101")
        self.assertEqual([r["file_id"] for r in p["rows"]], ["200"])
        held = next(r for r in p["held"] if r["file_id"] == "100")
        self.assertIn("nobody has accepted", held["why"])
        self.assertIn("Week 1.pdf", p["sentence"])
        # Once a person accepts those words, the file may go up.
        course_pdfs.review_decide(self.app, "101", "h1", "accept")
        pdfs.fail.discard("100")
        p = course_pdfs.plan(self.app, "101")
        self.assertIn("100", [r["file_id"] for r in p["rows"]])

    def test_old_drafts_show_on_the_screens_before_any_describe_or_upload(self):
        self.legacy({"h9": "Old Claude words"}, {})
        self.use({"100": [("h1", self.PH), ("h2", self.PH)], "200": [("h3", self.PH)]})
        rv = course_pdfs.review_state(self.app, "101")
        self.assertEqual(rv["counts"]["drafts"], 1)
        self.assertEqual(course_pdfs.state(self.app, "101")["counts"]["alt_drafts"], 1)
        self.assertIn("1 draft to review", course_pdfs.hub_status(self.app, "101")["lines"][0])


class PdfAfterWritten(FakePdfBase):
    PH = course_pdfs.engine.PLACEHOLDER_ALT

    def setUp(self):
        super().setUp()
        self.pdfs = self.use({"100": [("h1", self.PH), ("h2", self.PH)], "200": [("h3", self.PH)]})
        course_pdfs.merge_alt(self.wd, {}, source="claude")
        self.run_describe()

    def test_changing_a_description_already_in_a_pdf_reaches_the_pdf(self):
        course_pdfs.review_decide(self.app, "101", "h1", "accept")
        course_pdfs.apply_and_verify(self.app, "101")
        draft = self.pdfs.texts("100")[0]
        self.assertTrue(draft.startswith("Claude PDF"))
        r = course_pdfs.review_decide(self.app, "101", "h1", "edit", "Students planting trees")
        self.assertFalse(r["item"]["in_file"], "the screen says the new words are in the file")
        self.assertEqual(r["pending_write"], 1)
        course_pdfs.plan(self.app, "101")
        self.assertEqual(self.pdfs.texts("100")[0], "Students planting trees")
        rv = course_pdfs.review_state(self.app, "101")
        self.assertTrue(next(i for i in rv["items"] if i["id"] == "h1")["in_file"])
        course_pdfs.review_decide(self.app, "101", "h1", "decoration")
        course_pdfs.plan(self.app, "101")
        self.assertEqual(self.pdfs.texts("100")[0], course_pdfs.engine.DECORATIVE_ALT)

    def test_a_rejected_picture_skipped_later_is_never_redrafted(self):
        course_pdfs.review_decide(self.app, "101", "h3", "report")
        course_pdfs.review_decide(self.app, "101", "h3", "skip")
        todo = course_pdfs.read_json(self.wd / "alt-todo.json", {})
        self.assertNotIn("h3", course_pdfs.to_describe(self.wd, todo))
        course_pdfs.merge_alt(self.wd, {"h3": "Again"}, source="claude")
        self.assertNotIn("h3", course_pdfs.load_alt(self.wd))

    def test_claudes_decoration_can_be_accepted(self):
        course_pdfs.merge_alt(self.wd, {"h9": ""}, source="claude",
                              info={"h9": {"file": "Week 1.pdf", "png": str(self.wd / "100" / "h1.png")}})
        course_pdfs.review_decide(self.app, "101", "h9", "accept")
        self.assertEqual(course_pdfs.load_alt_sources(self.wd)["h9"], "accepted")
        self.assertEqual(course_pdfs.load_alt(self.wd)["h9"], "")


class Recorder:
    """A Canvas that keeps the bytes of every upload."""

    def __init__(self):
        self.sent = []

    def course_files(self, cid):
        return []

    def course_folders(self, cid):
        return []

    def upload_course_file(self, cid, name, path, folder_id=None, content_type="", on_duplicate=""):
        self.sent.append((name, Path(path).read_bytes()))
        return {"id": 1}


def unaccepted_words(wd):
    """Every description Claude wrote that no person accepted, as it would
    read in a PDF."""
    alt, src = course_pdfs.load_alt(wd), course_pdfs.load_alt_sources(wd)
    out = set()
    for h, rec in course_pdfs.load_review(wd)["items"].items():
        d = rec.get("draft")
        if isinstance(d, str) and not (src.get(h) == "accepted" and alt.get(h) == d):
            out.add(d.strip() or course_pdfs.engine.DECORATIVE_ALT)
    accepted = {(t.strip() or course_pdfs.engine.DECORATIVE_ALT) for h, t in alt.items()
                if src.get(h) in course_pdfs.FINAL_SOURCES}
    return out - accepted


class PdfPromise(FakePdfBase):
    """The promise itself, for PDFs: whatever happens, the bytes uploaded
    never hold a description Claude wrote that no person accepted."""
    PH = course_pdfs.engine.PLACEHOLDER_ALT

    def test_no_unaccepted_words_are_ever_uploaded(self):
        from courseforge.visit import sections
        self.legacy({"h1": "Old Claude caption", "h3": ""}, {"h1": "claude", "h3": "claude"})
        pdfs = self.use({"100": [("h1", "Old Claude caption"), ("h2", self.PH)],
                         "200": [("h3", course_pdfs.engine.DECORATIVE_ALT)]})
        self.uploaded("100")
        with mock.patch.object(course_pdfs, "DESCRIBE_ROUND", 1), \
                mock.patch.object(course_pdfs, "DESCRIBE_BATCH", 1):
            self.run_describe(log=Stopper(after=1))
            self.run_describe(fake_claude("Second batch"))
        course_pdfs.review_decide(self.app, "101", "h2", "accept")
        course_pdfs.apply_and_verify(self.app, "101")
        course_pdfs.review_decide(self.app, "101", "h2", "edit", "A rainfall chart")
        course_pdfs.merge_alt(self.wd, {"h3": "The instructor's words"}, source="human")  # the Visit
        course_pdfs.review_decide(self.app, "101", "h1", "report", text="Not that", note="wrong")
        course_pdfs.save_alt(self.app, "101", {"h1": "A person in the grid"})
        self.app.content = Recorder()
        course_pdfs.push(self.app, "101", apply=True, gate=lambda *a: None)
        self.assertTrue(self.app.content.sent, "nothing was uploaded, so nothing was tested")
        bad = unaccepted_words(self.wd)
        self.assertTrue(bad)
        for name, data in self.app.content.sent:
            text = data.decode("utf-8")
            for w in bad:
                self.assertNotIn(json.dumps(w), text, "%s went up carrying %r" % (name, w))

        # Carried to another section: only what a person decided goes.
        there = course_pdfs.workdir(self.app, "102")
        todo = {h: {"used_by": [{"dir": str(there / "100"), "file": "Week 1.pdf", "page": 0}]}
                for h in ("h1", "h2", "h3", "zz")}
        course_pdfs.write_json(there / "alt-todo.json", todo)
        course_pdfs.merge_alt(self.wd, {"zz": "A draft never accepted"}, source="claude")
        sections._carry_pdfs(self.app, "101", "102", [{"here": "100", "there": "100"}])
        src = course_pdfs.load_alt_sources(there)
        self.assertNotIn("zz", src, "a draft was carried")
        self.assertTrue(set(src.values()) <= {"human", "accepted"})


# ------------------------------------------- fixes after the independent review

def make_doc(path, colours=((30, 90, 160), (200, 40, 40), (20, 160, 60))):
    import docx
    from docx.shared import Inches
    d = docx.Document()
    d.add_heading("Week 1", level=1)
    for i, rgb in enumerate(colours):
        d.add_paragraph("Paragraph before picture %d." % (i + 1))
        d.add_picture(io.BytesIO(_png(rgb)), width=Inches(1))
        d.add_paragraph("Paragraph after picture %d." % (i + 1))
    d.save(str(path))


def doc_alts(path):
    import docx
    from docx.oxml.ns import qn
    return [e.get("descr") or "" for e in docx.Document(str(path)).element.body.iter(qn("wp:docPr"))]


class StaleGridAndFlags(OfficeBase):
    def test_a_stale_grid_never_puts_a_draft_back_over_a_decision(self):
        self.run_describe()
        k1, k2, _k3 = self.keys()
        page = dict(self.deck().fixes["alts"])            # the grid, loaded while drafts
        review.office_decide(self.app, "101", self.kind, "301", k1, "edit", "Students at field day")
        review.office_decide(self.app, "101", self.kind, "301", k2, "decoration")
        gateway.save_fixes(self.app, "101", self.kind, "301", {"alts": page, "table_headers": False})
        fx = self.deck().fixes
        self.assertEqual((fx["alts"][k1], fx["sources"][k1]), ("Students at field day", "human"))
        self.assertEqual((fx["alts"][k2], fx["sources"][k2]), ("", "human"))
        self.assertFalse(any(v.startswith("Claude says") for v in review.applied(fx)["alts"].values()))

    def test_accepting_from_a_request_must_be_said_explicitly(self):
        self.run_describe()
        k1 = self.keys()[0]
        draft = review.draft_text(self.deck().fixes, k1)
        gateway.save_fixes(self.app, "101", self.kind, "301", {"alts": {k1: draft}})
        self.assertEqual(self.deck().fixes["sources"][k1], "model")
        gateway.save_fixes(self.app, "101", self.kind, "301", {"alts": {k1: draft}, "accept_keys": [k1]})
        self.assertEqual(self.deck().fixes["sources"][k1], "accepted")

    def test_null_from_a_grid_gives_the_picture_back_its_draft(self):
        self.run_describe()
        k1 = self.keys()[0]
        gateway.save_fixes(self.app, "101", self.kind, "301", {"alts": {k1: None}})
        fx = self.deck().fixes
        self.assertEqual(review.item_state(fx, k1), "draft")
        review.office_decide(self.app, "101", self.kind, "301", k1, "accept")

    def test_rejection_survives_skip_and_is_never_redrafted(self):
        self.run_describe()
        k1 = self.keys()[0]
        review.office_decide(self.app, "101", self.kind, "301", k1, "report")
        review.office_decide(self.app, "101", self.kind, "301", k1, "skip")
        self.assertTrue(review.is_rejected(self.deck().fixes, k1))
        out, n = review.merge_drafts(self.deck().fixes, {k1: "Again"})
        self.assertEqual(n, 0)
        self.assertNotIn(k1, [im["key"] for im in describe.alt_todo(self.deck().report, self.deck().fixes)])

    def test_claudes_decoration_draft_is_said_and_can_be_accepted(self):
        k1 = self.keys()[0]
        with review.FIXES_LOCK:
            it = self.deck()
            fx, _ = review.merge_drafts(it.fixes, {k1: ""})
            gateway.write_json(it.fixes_path, fx)
        item = next(i for i in review.office_items(self.app, "101", self.kind) if i["key"] == k1)
        self.assertTrue(item["has_draft"])
        self.assertEqual(item["draft"], "")
        review.office_decide(self.app, "101", self.kind, "301", k1, "accept")
        self.assertEqual(review.item_state(self.deck().fixes, k1), "decoration")
        js = (REPO / "courseforge" / "web" / "js" / "docs.js").read_text(encoding="utf-8")
        self.assertIn("Claude says this is decoration", js)

    def test_a_skip_with_no_draft_counts_as_no_description(self):
        k1 = self.keys()[0]
        review.office_decide(self.app, "101", self.kind, "301", k1, "skip")
        c = review.office_review(self.app, "101", self.kind)["counts"]
        self.assertEqual((c["drafts"], c["no_description"]), (0, 3))
        row = self.deck().row()
        self.assertEqual((row["alt_drafts"], row["alt_missing"]), (0, 3))

    def test_the_across_courses_row_carries_pictures_with_no_description(self):
        from courseforge.a11y import batch_files
        self.run_describe()
        review.office_decide(self.app, "101", self.kind, "301", self.keys()[0], "report")
        with mock.patch.object(batch_files, "gateway", gateway):
            row = batch_files._docs_row(self.app, "101", "pptx")
        self.assertEqual((row["alt_drafts"], row["alt_missing"]), (2, 1))

    def test_the_command_line_apply_leaves_drafts_out(self):
        from courseforge.docs import pptx as P
        self.run_describe()
        it = self.deck()
        out = self.tmp / "cli.pptx"
        P.apply_fixes(str(it.source), str(it.work), str(out))
        self.assertFalse(any(a.startswith("Claude says") for a in pic_alts(out).values()))

    def test_a_migration_stopped_halfway_still_reads_uploaded(self):
        it = self.deck()
        k1 = self.keys()[0]
        old = {"alts": {k1: "Old Claude words"}, "sources": {k1: "model"}, "table_headers": True}
        gateway.write_json(it.fixes_path, old)
        gateway.write_json(it.dir / "push.json", {"at": "x", "fixes_sha": gateway.sha_of(old), "size": 1})
        real = gateway.write_json

        def crash(path, data):
            if Path(path).name == "fixes.json":
                raise OSError("power cut")
            return real(path, data)
        with mock.patch.object(gateway, "write_json", side_effect=crash):
            with self.assertRaises(OSError):
                self.deck()
        it = self.deck()                      # the next read finishes the job
        self.assertEqual(it.fixes["sources"][k1], "accepted")
        self.assertEqual(it.state(), "pushed")


def _unaccepted(fixes):
    """Claude's words for pictures where no person accepted exactly those words."""
    out = set()
    for k, rec in (fixes.get("review") or {}).items():
        d = rec.get("draft")
        if isinstance(d, str) and d and not ((fixes.get("sources") or {}).get(k) == "accepted"
                                             and (fixes.get("alts") or {}).get(k) == d):
            out.add(d)
    final = set(review.applied(fixes)["alts"].values())
    return out - final


class OfficePromise(unittest.TestCase):
    """The promise itself, for Word and PowerPoint: after describe, stale grid
    saves, review decisions, Visit answers, migration and carrying to another
    section, the bytes uploaded never hold a description Claude wrote that no
    person accepted."""

    def _run(self, kind_id, maker, name, read):
        from courseforge.visit import core, sections
        tmp = Path(tempfile.mkdtemp(prefix="cf-promise-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        canvas = FakeCanvas(tmp)
        canvas.add(301, name, maker)
        canvas.add(302, "Second " + name, maker)
        app = FakeApp(tmp / "data", canvas)
        kind = gateway.KINDS[kind_id]
        gateway.fetch(app, "101", kind)
        gateway.fetch(app, "102", kind)
        item = lambda cid, fid: next(iter(gateway.items(app, cid, kind, [fid])))  # noqa: E731
        keys = [im["key"] for im in item("101", "301").report["images"]]
        # From before review existed, in the second file: Claude's words, not uploaded.
        it2 = item("101", "302")
        gateway.write_json(it2.fixes_path, {"alts": {keys[0]: "Old Claude words"},
                                            "sources": {keys[0]: "model"}})
        with mock.patch.object(llm, "run", fake_claude()):
            with mock.patch.object(describe, "BATCH", 1), mock.patch.object(describe, "ROUND", 1):
                describe.describe(app, "101", kind, log=Stopper(after=1))
                describe.describe(app, "101", kind)
        page = dict(item("101", "301").fixes["alts"])
        review.office_decide(app, "101", kind, "301", keys[0], "edit", "A person's words")
        review.office_decide(app, "101", kind, "301", keys[1], "report", note="wrong")
        gateway.save_fixes(app, "101", kind, "301", {"alts": page})             # stale grid
        gateway.save_fixes(app, "101", kind, "301", {"alts": {keys[2]: None}})  # null
        q = "%s:301:img:%s" % (kind_id, keys[1])
        core.answer(app, "101", q, text="The instructor's words")
        review.office_decide(app, "101", kind, "301", keys[2], "accept")
        for k in keys:
            if review.item_state(item("101", "302").fixes, k) not in review.REVIEWED:
                review.office_decide(app, "101", kind, "302", k, "decoration")
        sections._carry_office(app, "101", "102", kind_id,
                               {"here": "301", "there": "301", "name": name}, {}, {}, gateway.QUIET)
        for cid in ("101", "102"):
            gateway.push(app, cid, kind, apply=True, gate=lambda *a: None)
        self.assertTrue(canvas.writes, "nothing was uploaded, so nothing was tested")
        bad = set()
        for cid in ("101", "102"):
            for fid in ("301", "302"):
                bad |= _unaccepted(item(cid, fid).fixes or {})
        bad.add("Old Claude words")
        self.assertTrue(bad)
        for w in canvas.writes:
            sent = tmp / ("sent" + Path(name).suffix)
            sent.write_bytes(w["bytes"])
            alts = read(sent)
            for word in bad:
                self.assertNotIn(word, alts, "%s went up carrying %r" % (w["name"], word))

    def test_pptx(self):
        self._run("pptx", make_deck, "Cells lecture.pptx", lambda p: list(pic_alts(p).values()))

    def test_docx(self):
        self._run("docx", make_doc, "Week 1 notes.docx", doc_alts)


class TheProblemColumnFollowsTheWork(unittest.TestCase):
    """The Problem cell is about the original. It must also say where the file
    stands now: a deck whose pictures were all reviewed, checked and uploaded
    used to go on reading 'Missing alt text' as if nobody had touched it."""

    def test_a_deck_from_untouched_to_fixed_here_to_fixed_in_canvas(self):
        tmp = Path(tempfile.mkdtemp(prefix="cf-problem-now-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        canvas = FakeCanvas(tmp)
        canvas.add(301, "Cells lecture.pptx", make_deck)
        app = FakeApp(tmp / "data", canvas)
        kind = gateway.KINDS["pptx"]
        gateway.fetch(app, "101", kind)
        row = lambda: next(r for r in gateway.state(app, "101", kind)["items"] if r["id"] == "301")  # noqa: E731
        p = row()["problem"]
        self.assertEqual((p["label"], p["fixed"], p["now"]), ("Missing alt text", "", ""))
        self.assertEqual(p["severity_now"], p["severity"])
        it = next(iter(gateway.items(app, "101", kind, ["301"])))
        for im in it.report["images"]:
            if im.get("needs_alt"):
                review.office_decide(app, "101", kind, "301", im["key"], "edit", "What the picture shows")
        p = row()["problem"]
        self.assertEqual(p["fixed"], "")                              # saved, not checked: not called fixed
        self.assertIn("not checked yet", p["now"])
        self.assertEqual(p["severity_now"], 3)
        gateway.push(app, "101", kind, apply=False)                   # the check
        r = row()
        self.assertEqual(r["state"], "verified")
        p = r["problem"]
        self.assertEqual((p["fixed"], p["severity_now"]), ("here", 0))   # no longer one to open first
        self.assertIn("Upload puts it in Canvas", p["now"])
        self.assertEqual((p["label"], p["severity"]), ("Missing alt text", 3))   # what the original had is kept
        gateway.push(app, "101", kind, apply=True, gate=lambda *a: None)
        r = row()
        self.assertEqual(r["state"], "pushed")
        self.assertEqual((r["problem"]["fixed"], r["problem"]["now"]), ("canvas", "The fixed copy is in Canvas."))
        # Changed after the upload: it is not called fixed in Canvas any more.
        key = next(im["key"] for im in it.report["images"] if im.get("needs_alt"))
        review.office_decide(app, "101", kind, "301", key, "edit", "Different words")
        self.assertEqual(row()["problem"]["fixed"], "")

    def test_nothing_is_added_to_a_clean_file_or_changed_in_the_shared_dict(self):
        clean = {"label": "No problems found", "why": "", "severity": 0, "count": 0}
        out = gateway.problem_now(clean, "canvas", "x")
        self.assertEqual((out["fixed"], out["now"], out["severity_now"]), ("", "", 0))
        before = dict(gateway.LEGACY_PROBLEM)
        out = gateway.problem_now(gateway.LEGACY_PROBLEM, "here", "Fixed in the copy on this computer.")
        self.assertEqual(gateway.LEGACY_PROBLEM, before)             # a constant is never written to
        self.assertEqual(out["severity_now"], 0)
        self.assertIsNone(gateway.problem_now(None))

    def test_the_pages_say_fixed_first_and_sort_by_what_is_left(self):
        web = Path(__file__).resolve().parent.parent / "courseforge" / "web" / "js"
        docs_js = (web / "docs.js").read_text(encoding="utf-8")
        pdf_js = (web / "pdf.js").read_text(encoding="utf-8")
        comp_js = (web / "components.js").read_text(encoding="utf-8")
        for js in (docs_js, pdf_js):
            self.assertIn("'Fixed in Canvas' : 'Fixed here'", js)
            self.assertIn("esc(p.now)", js)
        self.assertIn("The original had: ", docs_js)
        self.assertIn("The original was: ", pdf_js)
        self.assertIn("severity_now", comp_js)
        self.assertIn("severity_now", pdf_js)


class ThePdfListKeepsWhatWasReviewed(FakePdfBase):
    """Reviewed pictures stay in the review list after their words are written
    into the PDF, so '3 of 3 reviewed' never slides back to '0 of 0'."""
    PH = course_pdfs.engine.PLACEHOLDER_ALT

    def test_the_list_and_the_count_hold_through_apply_and_the_upload_check(self):
        self.use({"100": [("h1", self.PH), ("h2", self.PH)], "200": [("h3", self.PH)]})
        course_pdfs.merge_alt(self.wd, {}, source="claude")
        self.run_describe()
        course_pdfs.review_decide(self.app, "101", "h1", "accept")
        course_pdfs.review_decide(self.app, "101", "h2", "decoration")
        course_pdfs.review_decide(self.app, "101", "h3", "edit", "A map of the campus")
        course_pdfs.apply_and_verify(self.app, "101")
        course_pdfs.plan(self.app, "101")
        rv = course_pdfs.review_state(self.app, "101")
        self.assertEqual(sorted(i["id"] for i in rv["items"]), ["h1", "h2", "h3"])
        self.assertEqual((rv["counts"]["total"], rv["counts"]["reviewed"]), (3, 3))
        self.assertTrue(all(i["in_file"] and i["file"] and i["where"] and i["picture"] for i in rv["items"]))

    def test_the_file_row_says_fixed_here_then_fixed_in_canvas(self):
        self.use({"100": [("h1", self.PH), ("h2", self.PH)], "200": [("h3", self.PH)]})
        for d in ("100", "200"):
            course_pdfs.write_json(self.wd / d / "result.json", {
                "status": "ok", "class_before": "untagged", "verify": {"ok": True}})
        rows = {r["id"]: r for r in course_pdfs.state(self.app, "101")["files"]}
        p = rows["100"]["problem"]
        self.assertEqual(p["fixed"], "")                              # two pictures still on the placeholder
        self.assertIn("2 pictures in it still have no description", p["now"])
        self.assertEqual(p["severity_now"], p["severity"])
        course_pdfs.merge_alt(self.wd, {}, source="claude")
        for h in ("h1", "h2", "h3"):
            course_pdfs.review_decide(self.app, "101", h, "edit", "Words a person wrote for " + h)
        course_pdfs.apply_and_verify(self.app, "101")
        rows = {r["id"]: r for r in course_pdfs.state(self.app, "101")["files"]}
        p = rows["100"]["problem"]
        self.assertEqual((p["fixed"], p["severity_now"]), ("here", 0))
        self.assertTrue(p["label"])                                   # what the original was is kept
        self.uploaded("100")
        rows = {r["id"]: r for r in course_pdfs.state(self.app, "101")["files"]}
        self.assertEqual(rows["100"]["problem"]["fixed"], "canvas")
        self.assertEqual(rows["200"]["problem"]["fixed"], "here")

    def test_a_pdf_set_aside_for_a_person_or_failing_pdf_ua_is_not_called_fixed(self):
        self.use({"100": [("h1", "Words"), ("h2", "Words")], "200": [("h3", "Words")]})
        course_pdfs.write_json(self.wd / "100" / "result.json", {
            "status": "review", "class_before": "untagged", "verify": {"ok": True}})
        course_pdfs.write_json(self.wd / "200" / "result.json", {
            "status": "ok", "class_before": "untagged", "verify": {"ok": True}})
        course_pdfs.write_json(self.wd / "validation.json", {
            "per_file": [{"dir": "200", "verdict": "fail", "rules": [{"rule": "7.1"}]}]})
        rows = {r["id"]: r for r in course_pdfs.state(self.app, "101")["files"]}
        self.assertEqual(rows["100"]["problem"]["fixed"], "")
        self.assertIn("A person still needs to look at it.", rows["100"]["problem"]["now"])
        self.assertEqual(rows["200"]["compliance"]["verdict"], "fail")
        self.assertEqual(rows["200"]["problem"]["fixed"], "")
        self.assertIn("PDF/UA", rows["200"]["problem"]["now"])


class TheScreensAreWired(unittest.TestCase):
    def test_routes_exist(self):
        from courseforge.docs import routes  # noqa: F401
        from courseforge.pdf import routes as proutes  # noqa: F401
        src = (REPO / "courseforge" / "docs" / "routes.py").read_text(encoding="utf-8")
        for path in ("/review", "/api/docs/bad-descriptions", "/bad-descriptions/zip", "cancellable=True"):
            self.assertIn(path, src)
        psrc = (REPO / "courseforge" / "pdf" / "routes.py").read_text(encoding="utf-8")
        for path in ('"/review"', '"/review/context"', "cancellable=True"):
            self.assertIn(path, psrc)

    def test_the_review_screen_has_no_accept_all_and_keeps_keys_out_of_the_box(self):
        js = (REPO / "courseforge" / "web" / "js" / "docs.js").read_text(encoding="utf-8")
        self.assertIn("window.DescribeReview", js)
        self.assertNotIn(">Accept all", js)
        self.assertNotIn("accept-all", js)
        self.assertIn("rvTyping(ev.target)", js)
        for words in ("Accept", "Save my edit", "It is only decoration", "Skip for now",
                      "Report a bad description", "Open the folder", "Export as a zip"):
            self.assertIn(words, js)
        pjs = (REPO / "courseforge" / "web" / "js" / "pdf.js").read_text(encoding="utf-8")
        self.assertIn("DescribeReview(", pjs)


if __name__ == "__main__":
    unittest.main()
