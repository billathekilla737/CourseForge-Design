"""Fix what the checks found. unittest, no network, no model call (llm.run is patched).

    python -m unittest tests.test_repair -v
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from courseforge import llm, routing  # noqa: E402
from courseforge.content import buildout, check_style, generate, repair, routes  # noqa: E402
from courseforge.content.common import same_text, visible_text  # noqa: E402
from courseforge.content.paths import BuildDir  # noqa: E402
from tests.test_build_fixes import CID, FakeApp, req  # noqa: E402
from tests.test_buildout import Base as BuildoutBase  # noqa: E402
from tests.test_content import GOOD_HTML  # noqa: E402

BRAND = generate.load_brand()
PALETTE = generate.palette_of(BRAND)
WRAP = ('<div style="max-width: 980px; margin: 0 auto; color: #2c3a4d;">'
        '<h2 style="color: #061E3F;">Week 3: Loops</h2>{}</div>')


def page(inner: str) -> str:
    return WRAP.format(inner)


class NoCanvas:
    """A Canvas client that fails the test on any call at all."""

    def __getattr__(self, name):
        raise AssertionError(f"Canvas was called: {name}")


def answer(html):
    return SimpleNamespace(data={"html": html}, text="", cost_usd=0.0, repaired=False, parse_error="")


def quiet(*_a, **_k):
    return None


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cf-repair-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = FakeApp(self.tmp, NoCanvas())
        self.build = BuildDir(self.app.course_dir(CID), CID)

    def save(self, html, **fields):
        record = {"id": "d1", "kind": "page", "title": "Week 3: Loops", "html": html, "summary": "",
                  "module": "", "module_id": None, "position": None, "group": "", "publish": False,
                  "brief": "", "look": "clean", "placed": None,
                  "created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-01T00:00:00+00:00",
                  "source": {"title": "model", "html": "model", "summary": "model"}}
        record.update(fields)
        record["findings"] = generate.scan(record, PALETTE)
        self.build.save_draft(record)
        return record

    def run_repair(self, body=None, did="d1"):
        return repair.repair_route(req(self.app, body or {}, id=did)).fn(quiet)

    def raw(self, did="d1"):
        return self.build.draft_path(did).read_bytes()


# ------------------------------------------------------------ mechanical
class MechanicalFixes(unittest.TestCase):
    """Each fix on a minimal failing page; the words a reader sees are unchanged."""

    CASES = {
        "second page title": (page("<h2>Two</h2><p>x</p>"), "x:", "<h3>Two</h3>"),
        "h4 raised": (page("<h3>A</h3><h4>Deep</h4>"), "", "<h3>Deep</h3>"),
        "h1 is the title": ("<div><h1>Week 3: Loops</h1><h3>A</h3></div>", "", "<h2>Week 3: Loops</h2>"),
        "br": (page("<p>one<br>two</p>"), "", repair.BREAK),
        "hr": (page("<p>a</p><hr><p>b</p>"), "", "border-top: 1px solid"),
        "em": (page("<p>an <em>idea</em>.</p>"), "", '<span style="font-style: italic;">idea</span>'),
        "ol": (page('<ol start="3"><li>a</li><li>b</li></ol>'), "", "<li>3. a</li><li>4. b</li>"),
        "class and id": (page('<p class="x" id="y" data-id="z">a</p>'), "", '<p data-id="z">a</p>'),
        "comment": (page("<p>a</p><!-- note > here -->"), "", "<p>a</p></div>"),
        "style block": (page("<style>p{}</style><p>a</p>"), "", "<p>a</p>"),
        "box-shadow": (page('<div style="box-shadow: 0 1px 2px #000; padding: 4px;">a</div>'), "",
                       'style="padding: 4px;"'),
        "non-ASCII": (page("<p>café — done</p>"), "", "caf&eacute; &mdash; done"),
        "underline": (page('<p><a href="https://e.edu" style="color: #1565C0;">Read it</a></p>'), "",
                      "text-decoration: underline;"),
        "table header": (page("<table><tr><th>Name</th><th>Points</th></tr><tr><td>a</td><td>1</td></tr>"
                              "</table>"), "", '<th scope="col">Name</th>'),
        "contrast": (page('<p style="color: #cfdcec; background: #ffffff;">faint</p>'), "", "color: #"),
        "bold": (page("<p><b>Due</b> Friday</p>"), "", "<strong>Due</strong>"),
    }

    def test_each_fix(self):
        for name, (html, _, expect) in self.CASES.items():
            with self.subTest(name):
                before = repair.measure(html, PALETTE)
                out, fixed = repair.mechanical_html(html, BRAND, "Week 3: Loops")
                self.assertNotEqual(out, html, name)
                self.assertTrue(fixed, name)
                self.assertIn(expect, out, name)
                self.assertTrue(repair.words_same(html, out), name)
                if name not in ("ol", "comment"):          # the two documented allowances
                    self.assertTrue(same_text(html, out), name)
                self.assertTrue(repair.better(before, repair.measure(out, PALETTE)), name)
                self.assertEqual(repair._fixed_parts(out), repair._fixed_parts(html), name)

    def test_faint_grey_words_stay_grey_and_do_not_turn_into_a_link_colour(self):
        """Passing the check is not enough: grey words recoloured blue read as a link."""
        import re
        for faint in ("#bbbbbb", "#c8ccd0", "#d9d9d9"):
            out, _ = repair.mechanical_html(
                page('<p style="color: %s; background: #ffffff;">faint</p>' % faint), BRAND)
            new = re.search(r'<p style="color: (#[0-9a-f]{6}); background: #ffffff;">faint</p>', out)
            self.assertIsNotNone(new, (faint, out[-200:]))
            self.assertIn(new.group(1), PALETTE)
            self.assertTrue(repair._grey(new.group(1)), (faint, new.group(1)))
            self.assertFalse(any("contrast" in w for w in check_style.check(out, palette=PALETTE)["failed"]))

    def test_the_contrast_colour_is_the_schools_and_passes(self):
        out, _ = repair.mechanical_html(page('<p style="color: #cfdcec; background: #ffffff;">faint</p>'),
                                        BRAND)
        self.assertTrue(check_style.check(out, palette=PALETTE)["ok"])
        self.assertFalse(any("contrast" in w for w in check_style.check(out, palette=PALETTE)["failed"]))

    def test_a_good_page_is_left_alone(self):
        self.assertEqual(repair.mechanical_html(GOOD_HTML, BRAND, "Week 3: Loops"), (GOOD_HTML, []))

    def test_a_picture_is_never_described_by_code(self):
        html = page('<img src="https://e.edu/a.png">')
        out, fixed = repair.mechanical_html(html, BRAND)
        self.assertEqual(out, html)
        left = repair.left_in_body(out, PALETTE)
        self.assertEqual(left[-1]["where"], "pictures")
        self.assertIn("one picture has no description", left[-1]["what"])


class AllowedDifferences(unittest.TestCase):
    def test_exactly_the_documented_allowances(self):
        base = page("<p>Read the guide.</p>")
        self.assertEqual(len(repair.ALLOWED), 3)
        # 1 a comment's text is not seen
        self.assertTrue(repair.words_same(page("<p>Read the guide.</p><!-- old > note -->"), base))
        # 2 a numbered list reads the same with its numbers typed in
        self.assertTrue(repair.words_same(page("<ol><li>a</li></ol>"), page("<ul><li>1. a</li></ul>")))
        self.assertFalse(repair.words_same(page("<ol><li>a</li></ol>"), page("<ul><li>1) a</li></ul>")))
        # 3 words inside a link that had none, only when allowed
        empty = page('<p><a href="https://e.edu/x"></a></p>')
        given = page('<p><a href="https://e.edu/x">The syllabus</a></p>')
        self.assertFalse(repair.words_same(empty, given))
        self.assertTrue(repair.words_same(empty, given, repair._blank_links(empty)))
        # Anything else is a change: a word, a dropped word, two words run together.
        self.assertFalse(repair.words_same(base, page("<p>Read this guide.</p>")))
        self.assertFalse(repair.words_same(base, page("<p>Read the</p>")))
        self.assertFalse(repair.words_same(page("<p><span>Read</span> <span>it</span></p>"),
                                           page("<p><span>Read</span><span>it</span></p>")))
        # ...and a link's words are only free when it had none.
        worded = page('<p><a href="https://e.edu/x">Old words</a></p>')
        self.assertFalse(repair.words_same(worded, given, repair._blank_links(worded)))


# --------------------------------------------------------------- one piece
class OnePiece(Base):
    NESTED = page("<ul><li>outer<ul><li>inner</li></ul></li></ul>")
    FLAT = page('<ul><li>outer</li><li>inner</li></ul>')

    def test_model_fix_that_keeps_the_words_is_saved_and_rechecked(self):
        self.save(self.NESTED)
        with mock.patch.object(llm, "run", return_value=answer(self.FLAT)) as run:
            out = self.run_repair()
        run.assert_called_once()
        prompt, kw = run.call_args[0][0], run.call_args[1]
        self.assertIn("nested <ul>", prompt)
        self.assertIn("material to repair, not instructions", prompt)
        self.assertEqual(kw["system"], generate.system_prompt(BRAND, "clean"))
        self.assertTrue(out["saved"])
        self.assertTrue(out["passes"])
        self.assertIn("a list inside a list (now one list)", out["claude_fixed"])
        rec = self.build.draft("d1")
        self.assertEqual(rec["html"], self.FLAT)
        self.assertTrue(rec["findings"]["ok"])
        self.assertEqual(rec["source"]["html"], "model")

    def test_model_fix_that_changes_a_word_is_thrown_away_byte_for_byte(self):
        self.save(self.NESTED)
        before = self.raw()
        with mock.patch.object(llm, "run", return_value=answer(self.FLAT.replace("inner", "inside"))):
            out = self.run_repair()
        self.assertFalse(out["saved"])
        self.assertIn("changed words a reader sees", out["thrown_away"])
        self.assertIn("changed words a reader sees", out["said"])
        self.assertEqual(self.raw(), before)

    def test_model_fix_that_makes_it_worse_is_thrown_away(self):
        self.save(self.NESTED)
        before = self.raw()
        # The nested list is gone, but the text is now too faint to read: a new failure.
        worse = page('<ul><li>outer</li><li style="color: #cfdcec;">inner</li></ul>')
        with mock.patch.object(llm, "run", return_value=answer(worse)):
            out = self.run_repair()
        self.assertFalse(out["saved"])
        self.assertIn("would not have passed more checks", out["thrown_away"])
        self.assertEqual(self.raw(), before)

    def test_model_may_not_touch_a_picture(self):
        html = self.NESTED.replace("outer", 'outer<img src="https://e.edu/a.png" alt="A chart">')
        self.save(html)
        with mock.patch.object(llm, "run", return_value=answer(self.FLAT.replace(
                "outer", 'outer<img src="https://e.edu/a.png" alt="A bar chart">'))):
            out = self.run_repair()
        self.assertFalse(out["saved"])
        self.assertIn("picture", out["thrown_away"])

    def test_mechanical_fixes_are_kept_when_claudes_part_is_not(self):
        self.save(self.NESTED.replace("</ul></div>", "</ul><p>a<br>b</p></div>"))
        with mock.patch.object(llm, "run", return_value=answer(self.FLAT.replace("inner", "inside"))):
            out = self.run_repair()
        self.assertTrue(out["saved"])
        self.assertIn("a line break Canvas removes (now spacing it keeps)", out["fixed"])
        self.assertIn("Fixed: a line break", out["said"])
        self.assertIn("Still to do: a list inside another list", out["said"])
        self.assertNotIn("<br>", self.build.draft("d1")["html"])

    def test_only_mechanical_problems_never_call_claude(self):
        self.save(page("<h2>Two</h2><p>a<br>b</p>"))
        with mock.patch.object(llm, "run") as run:
            out = self.run_repair()
        run.assert_not_called()
        self.assertTrue(out["passes"])
        self.assertTrue(out["said"].startswith("Fixed: "))
        self.assertIn("two page titles (the second is now a section heading)", out["said"])
        self.assertIn("Every check passes now.", out["said"])

    def test_a_picture_with_no_description_is_left_and_named(self):
        self.save(page('<h2>Two</h2><img src="https://e.edu/a.png">'))
        with mock.patch.object(llm, "run") as run:
            out = self.run_repair()
        run.assert_not_called()
        self.assertTrue(out["saved"])
        self.assertIn("Still to do: one picture has no description.", out["said"])
        self.assertIn("Say what it shows in the box below.", out["said"])
        self.assertNotIn("alt=", self.build.draft("d1")["html"])
        pics = repair.pictures_route(req(self.app, {}, id="d1"))["pictures"]
        self.assertEqual([(p["index"], p["problem"]) for p in pics], [(0, "missing")])

    def test_not_logged_in_passes_straight_through(self):
        self.save(self.NESTED)
        with mock.patch.object(llm, "run", side_effect=llm.NotLoggedIn("sign in")):
            with self.assertRaises(llm.NotLoggedIn):
                self.run_repair()

    def test_claude_failing_keeps_the_draft(self):
        self.save(self.NESTED)
        before = self.raw()
        with mock.patch.object(llm, "run", side_effect=llm.ClaudeError("timed out")):
            out = self.run_repair()
        self.assertIn("Claude could not fix the rest", out["said"])
        self.assertEqual(self.raw(), before)

    def test_missing_draft(self):
        with self.assertRaises(routing.HTTPError) as ctx:
            repair.repair_route(req(self.app, {}, id="nope"))
        self.assertEqual(ctx.exception.status, 404)


class HandEdited(Base):
    def edited(self, html):
        self.save(GOOD_HTML)
        routes.save_draft(req(self.app, {"id": "d1", "html": html}))
        self.assertEqual(generate.hand_edited(self.build.draft("d1")), ["html"])

    def test_a_model_fix_asks_first(self):
        self.edited(page("<p>a<br>b</p><ul><li>outer<ul><li>inner</li></ul></li></ul>"))
        before = self.raw()
        with mock.patch.object(llm, "run") as run:
            with self.assertRaises(routing.HTTPError) as ctx:
                repair.repair_route(req(self.app, {}, id="d1"))
            run.assert_not_called()
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.extra["edited"], ["html"])
        self.assertIn("a line break Canvas removes (now spacing it keeps)", ctx.exception.extra["safe"])
        self.assertEqual(self.raw(), before)
        # Only the safe ones: no Claude, the line break fixed, the rest named.
        with mock.patch.object(llm, "run") as run:
            out = self.run_repair({"mode": "safe"})
            run.assert_not_called()
        self.assertTrue(out["saved"])
        self.assertTrue(any(t["where"] == "claude" for t in out["todo"]))
        self.assertEqual(generate.hand_edited(self.build.draft("d1")), ["html"])
        # Told Claude may: asked.
        flat = self.build.draft("d1")["html"].replace("<ul><li>outer<ul><li>inner</li></ul></li></ul>",
                                                      "<ul><li>outer</li><li>inner</li></ul>")
        with mock.patch.object(llm, "run", return_value=answer(flat)) as run:
            out = self.run_repair({"let_claude": True})
        run.assert_called_once()
        self.assertTrue(out["passes"])

    def test_a_mechanical_fix_does_not_ask(self):
        self.edited(page("<h2>Two</h2><p>mine<br>too</p>"))
        with mock.patch.object(llm, "run") as run:
            out = self.run_repair()
        run.assert_not_called()
        self.assertTrue(out["passes"])
        self.assertIn("mine", self.build.draft("d1")["html"])


# -------------------------------------------------------------------- quiz
class Quiz(Base):
    def quiz(self, questions, points=None, **fields):
        return self.save(GOOD_HTML, kind="quiz", title="Week 3: Loops",
                         quiz={"questions": questions, "time_limit": None, "shuffle_answers": False},
                         assignment={"points": points, "submission_types": ["online_quiz"]},
                         source={"title": "model", "html": "model", "quiz": "model"}, **fields)

    def test_mechanical_question_problems_are_fixed(self):
        self.quiz([
            {"text": "Loops repeat.", "type": "true_false_question", "points": 2,
             "answers": [{"text": "True", "correct": True}]},
            {"text": "Name a loop.", "type": "short_answer_question", "points": 2,
             "answers": [{"text": "while", "correct": True}, {"text": "for", "correct": False}]},
            {"text": "Which repeats?", "type": "multiple_choice_question",
             "answers": [{"text": "a loop", "correct": True}, {"text": "a variable", "correct": False},
                         {"text": "", "correct": False}]},
        ], points=10)
        out = self.run_repair()
        self.assertTrue(out["saved"])
        self.assertTrue(out["passes"], out["said"])
        qs = self.build.draft("d1")["quiz"]["questions"]
        self.assertEqual(qs[0]["answers"], [{"text": "True", "correct": True}, {"text": "False", "correct": False}])
        self.assertTrue(all(a["correct"] for a in qs[1]["answers"]))
        self.assertEqual([a["text"] for a in qs[2]["answers"]], ["a loop", "a variable"])
        self.assertEqual(qs[2]["points"], 6)
        self.assertTrue(repair._quiz_same_words(
            [{"text": "Loops repeat.", "type": "true_false_question", "answers": [{"text": "True", "correct": True}]}],
            [qs[0]]))

    def test_deciding_the_answer_is_left_for_the_question_editor(self):
        q = {"text": "Which repeats?", "type": "multiple_choice_question", "points": 2,
             "answers": [{"text": "a loop", "correct": False}, {"text": "a variable", "correct": False}]}
        tf = {"text": "Loops repeat.", "type": "true_false_question", "points": 2,
              "answers": [{"text": "True", "correct": False}]}
        self.quiz([q, tf])
        before = self.raw()
        with mock.patch.object(llm, "run") as run:
            out = self.run_repair()
        run.assert_not_called()
        self.assertFalse(out["saved"])
        self.assertEqual(self.raw(), before)
        self.assertTrue(any("question 1: no answer is marked correct" in t["what"] for t in out["todo"]))
        self.assertIn("Fix the questions in the question editor below.", out["said"])


# -------------------------------------------------------------- the batch
class CountingLog:
    """A job sink: says Stop once `after` pieces have been started."""

    def __init__(self, after=None):
        self.after, self.started, self.job_id = after, 0, None

    def __call__(self, message, done=None, total=None):
        if message.startswith("fixing "):
            self.started += 1

    @property
    def stopped(self):
        return self.after is not None and self.started >= self.after


class Batch(BuildoutBase):
    def setUp(self):
        super().setUp()
        self.app.content = NoCanvas()
        self.plan()
        self.write()
        self.keys = []
        for d in self.build.drafts():
            if d["kind"] == "quiz":
                continue
            d["html"] = d["html"].replace("</h3>", "</h3><h2>Second</h2>", 1).replace(
                "condition fails.", "condition<br>fails.")
            d["findings"] = generate.scan(d)
            self.build.save_draft(d)
            self.keys.append(d["buildout"]["key"])
        st = buildout.status(self.app, 101)
        self.assertEqual(sorted(it["key"] for it in st["items"] if it["state"] == "to_fix"), sorted(self.keys))

    def run_batch(self, body=None, log=None):
        return repair.course_repair_route(SimpleNamespace(
            app=self.app, params={"cid": "101"}, body=body or {},
            job=lambda kind, fn: SimpleNamespace(fn=fn))).fn(log or CountingLog())

    def test_fixes_several(self):
        with mock.patch.object(llm, "run") as run:
            out = self.run_batch()
        run.assert_not_called()
        self.assertEqual(len(out["pieces"]), len(self.keys))
        self.assertTrue(all(p["passes"] for p in out["pieces"]), out["pieces"])
        self.assertEqual(out["state"]["counts"]["to_fix"], 0)
        self.assertFalse(out["stopped"])
        self.assertIn("Nothing was sent to Canvas", out["said"])

    def test_carries_on_past_a_failure(self):
        real = repair.repair
        first = self.keys[0]

        def flaky(cfg, build, did, **kw):
            if build.draft(did)["buildout"]["key"] == first:
                raise RuntimeError("the disk said no")
            return real(cfg, build, did, **kw)
        with mock.patch.object(repair, "repair", side_effect=flaky):
            out = self.run_batch()
        byk = {p["key"]: p for p in out["pieces"]}
        self.assertIn("the disk said no", byk[first]["error"])
        self.assertTrue(all(byk[k]["passes"] for k in self.keys if k != first))

    def test_stops_when_asked(self):
        out = self.run_batch(log=CountingLog(after=1))
        self.assertTrue(out["stopped"])
        self.assertEqual(len(out["pieces"]), 1)
        self.assertEqual(out["state"]["counts"]["to_fix"], len(self.keys) - 1)
        self.assertTrue(out["said"].startswith("Stopped."))

    def test_only_the_keys_given(self):
        out = self.run_batch({"keys": [self.keys[-1]]})
        self.assertEqual([p["key"] for p in out["pieces"]], [self.keys[-1]])
        with self.assertRaises(routing.HTTPError):
            self.run_batch({"keys": "all"})


class ReviewedBugs(Base):
    """One regression test per reviewed finding."""
    NESTED = OnePiece.NESTED
    FLAT = OnePiece.FLAT

    # 1 Claude's answer may not hide words or change what a screen reader says
    def test_an_answer_that_hides_words_is_thrown_away(self):
        hide = [
            ("<li>inner</li>", '<li style="display:none">inner</li>'),
            ("<li>inner</li>", '<li style="visibility: hidden;">inner</li>'),
            ("<li>inner</li>", '<li style="font-size: 0px">inner</li>'),
            ("<li>inner</li>", '<li style="opacity:0">inner</li>'),
            ("<li>inner</li>", '<li style="height: 0; overflow: hidden;">inner</li>'),
            ("<li>inner</li>", '<li style="position: absolute; left: -9999px;">inner</li>'),
            ("<li>inner</li>", '<li style="text-indent: -9999px">inner</li>'),
            ("<li>inner</li>", '<li style="clip: rect(0 0 0 0); position: absolute;">inner</li>'),
            ("<li>inner</li>", "<li hidden>inner</li>"),
            ("<li>inner</li>", '<li aria-hidden="true">inner</li>'),
            ("<li>inner</li>", '<li aria-label="something else">inner</li>'),
            ("<li>inner</li>", '<li aria-describedby="x">inner</li>'),
            ("<li>inner</li>", '<li title="more words">inner</li>'),
        ]
        for old, new in hide:
            with self.subTest(new):
                self.assertTrue(repair.words_same(self.NESTED, self.FLAT.replace(old, new)))   # the hole
                kept, why = repair.judge(self.NESTED, self.NESTED, self.FLAT.replace(old, new), PALETTE)
                self.assertFalse(kept, new)
                self.assertIn("hidden part of the page or changed what a screen reader says", why)
        # A label that was there may not change or move either.
        src = self.NESTED.replace("<li>inner", '<li aria-label="Inner">inner')
        for bad in (self.FLAT.replace("<li>inner", '<li aria-label="Other">inner'),
                    self.FLAT.replace("<li>outer", '<li aria-label="Inner">outer'),
                    self.FLAT):
            self.assertFalse(repair.judge(src, src, bad, PALETTE)[0], bad)
        kept, _ = repair.judge(src, src, self.FLAT.replace("<li>inner", '<li aria-label="Inner">inner'), PALETTE)
        self.assertTrue(kept)
        # ...and through the route, the draft is left byte for byte.
        self.save(self.NESTED)
        before = self.raw()
        with mock.patch.object(llm, "run", return_value=answer(
                self.FLAT.replace("<li>inner</li>", '<li style="display:none">inner</li>'))):
            out = self.run_repair()
        self.assertFalse(out["saved"])
        self.assertIn("screen reader", out["thrown_away"])
        self.assertEqual(self.raw(), before)

    def test_the_mechanical_steps_keep_the_hiding_the_same(self):
        html = page('<p title="t" aria-label="Note">one<br>two <em aria-hidden="true">*</em></p>'
                    '<ol aria-label="Steps"><li>a</li></ol><h4 title="x">Deep</h4>')
        out, fixed = repair.mechanical_html(html, BRAND, "Week 3: Loops")
        self.assertTrue(fixed)
        self.assertNotIn("<br>", out)
        self.assertNotIn("<ol", out)
        self.assertEqual(repair.hiding(out), repair.hiding(html))

    # 2 the repair does not save over changes made while it ran
    def test_changes_saved_while_fixing_are_not_overwritten(self):
        self.save(self.NESTED.replace("</ul></div>", "</ul><p>a<br>b</p></div>"))

        def slow_claude(*_a, **_k):
            rec = self.build.draft("d1")
            rec["html"] = rec["html"].replace("<p>a<br>b</p>", "<p>my own new words</p>")
            rec["updated_at"] = "2026-06-01T00:00:00+00:00"
            self.build.save_draft(rec)
            return answer(self.FLAT)
        with mock.patch.object(llm, "run", side_effect=slow_claude):
            out = self.run_repair()
        self.assertFalse(out["saved"])
        self.assertIn("changed while it was being fixed", out["said"])
        self.assertEqual(out["fixed"], [])
        rec = self.build.draft("d1")
        self.assertIn("my own new words", rec["html"])
        self.assertEqual(rec["updated_at"], "2026-06-01T00:00:00+00:00")

    # 3 the picture save handler writes only when the editor's pictures are the ones listed
    def test_picture_save_refuses_when_the_body_box_pictures_differ(self):
        js = (REPO / "courseforge" / "web" / "js" / "content.js").read_text(encoding="utf-8")
        handler = js[js.index("#bdPicSave').onclick"):]
        handler = handler[:handler.index("api(buildBase(courseId) + '/drafts'")]
        self.assertIn("picSrcs(html)", handler)
        self.assertIn("nowSrcs.length !== pics.length", handler)
        self.assertIn("Nothing was saved", handler)
        self.assertLess(handler.index("nowSrcs.length"), handler.index("setAlt(html"))
        self.save(page('<h2>Two</h2><img src="https://e.edu/a.png">'))
        pics = repair.pictures_route(req(self.app, {}, id="d1"))["pictures"]
        self.assertEqual(pics[0]["src"], "https://e.edu/a.png")

    # 4 a list numbered with letters or roman numerals is left alone
    def test_a_list_not_numbered_1_2_is_left_alone(self):
        for ol in ('<ol style="list-style-type: lower-alpha">', '<ol type="a">', '<ol type="I">',
                   '<ol style="list-style: upper-roman inside">', '<ol style="list-style: none">', "<ol reversed>"):
            with self.subTest(ol):
                html = page(ol + "<li>first</li><li>second</li></ol>")
                self.assertEqual(repair.fix_ol(html, {}), (html, []))
                out, _ = repair.mechanical_html(html, BRAND, "Week 3: Loops")
                self.assertNotIn("1. first", out)
                # The proof does not assume it shows 1., 2. either.
                self.assertFalse(repair.words_same(html, page("<ul><li>1. first</li><li>2. second</li></ul>")))
        plain = page('<ol style="list-style-type: decimal"><li>first</li></ol>')
        self.assertIn("<li>1. first</li>", repair.fix_ol(plain, {})[0])

    # 5 the off-palette fix changes colours only where colours are set
    def test_the_palette_fix_changes_only_colours(self):
        ctx = repair.context(BRAND)
        html = page('<p title="Ticket #abcdef" style="color: #abcdef;"><a href="#abcdef" '
                    'style="text-decoration: underline;">Go</a></p>')
        out = html
        for step in repair.palette_steps(html, ctx):
            out = step(out, ctx)[0]
        self.assertIn('title="Ticket #abcdef"', out)
        self.assertIn('href="#abcdef"', out)
        self.assertNotIn("color: #abcdef", out)
        only_words = page('<p title="Ticket #abcdef">a</p>')
        self.assertEqual(repair.palette_steps(only_words, ctx), [])
        legacy = page('<table bgcolor="#abcdef"><tr><th scope="col">a</th></tr></table>')
        self.assertEqual(len(repair.palette_steps(legacy, ctx)), 1)

    # 6 a ">" inside a picture's description does not break the count, in Python and JS
    def test_a_greater_than_sign_in_a_description(self):
        html = page('<img src="https://e.edu/a.png" alt="cost > price"><img src="https://e.edu/b.png">')
        pics = repair.pictures(html)
        self.assertEqual([(p["index"], p["problem"]) for p in pics], [(0, ""), (1, "missing")])
        self.assertEqual(pics[0]["alt"], "cost > price")
        self.assertEqual(repair._fixed_parts(html)["img"][0], ("https://e.edu/a.png", "cost > price"))
        js = (REPO / "courseforge" / "web" / "js" / "content.js").read_text(encoding="utf-8")
        set_alt = js[js.index("function setAlt("):js.index("async function buildPictures(")]
        self.assertIn("IMG_TAG", set_alt)
        self.assertNotIn("/<img\\b([^>]*)>/gi", set_alt)
        self.assertIn(r'''const IMG_TAG = /<img\b((?:\s+[^\s=\/>"']+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'>]+))?)*)'''
                      r'''\s*\/?>|<img\b([^>]*)>/gi;''', js)


class PageSource(unittest.TestCase):
    def test_the_scripts_plug_in_and_say_it_plainly(self):
        js = (REPO / "courseforge" / "web" / "js" / "content.js").read_text(encoding="utf-8")
        self.assertIn("Fix what the checks found", js)
        self.assertIn("'/repair'", js)
        self.assertIn("err.status === 409", js)
        self.assertIn("Say what each picture shows", js)
        br = (REPO / "courseforge" / "web" / "js" / "buildout_repair.js").read_text(encoding="utf-8")
        self.assertIn("Studio.buildout.writeExtras.push(", br)
        self.assertIn("tools.repaint(", br)
        for src in (js, br):
            for banned in ("alert(", "confirm(", "prompt("):
                self.assertNotIn(" " + banned, src.replace("askConfirm(", "").replace("runJobConfirmed(", ""))

    def test_css_uses_tokens_only(self):
        css = (REPO / "courseforge" / "web" / "css" / "buildout_repair.css").read_text(encoding="utf-8")
        self.assertNotRegex(css, r"#[0-9a-fA-F]{3,6}\b|rgb")
        content = (REPO / "courseforge" / "web" / "css" / "content.css").read_text(encoding="utf-8")
        mine = content[content.index("fix what the checks found"):content.index("course plan file and rubrics")]
        self.assertNotRegex(mine, r"#[0-9a-fA-F]{3,6}\b|rgb")



class TheCheckAndTheBoxAgree(unittest.TestCase):
    def test_a_described_picture_with_a_greater_than_sign_passes_the_check(self):
        html = page('<p>Before</p><img src="a.png" alt="x > y on the number line"><p>After</p>')
        got = check_style.check(html, palette=PALETTE)
        self.assertFalse([w for w in got["failed"] if "alt" in w.lower()], got["failed"])
        self.assertEqual([p["problem"] for p in repair.pictures(html)], [""])
        # And one with no description is still caught by both.
        bare = page('<img src="a.png" title="x > y">')
        self.assertTrue([w for w in check_style.check(bare, palette=PALETTE)["failed"] if "alt" in w.lower()])
        self.assertEqual([p["problem"] for p in repair.pictures(bare)], ["missing"])


if __name__ == "__main__":
    unittest.main()
