"""Fixes only: the accessibility repairs without the college look, and the
"Leave quizzes and tests out" toggle. Standard library only.

Run:  python -m unittest tests.test_fixes_only

What is pinned here:
  - each repair Fixes only makes, and that it keeps the page's look
  - what it refuses to change (pictures, bold in running text, a colour that
    passes, a layout table, a typed list) and what it only reports
  - the gate: text, links and pictures unchanged, and no template structure;
    a page that fails it is not sent
  - a page with nothing to fix is reported unchanged and is not sent
  - Fixes only is a fourth choice wherever a look is accepted
  - quizzes and tests can be left out of the list, the restyle and Apply,
    remembered per course, with the count shown
"""
import colorsys
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from courseforge import routing  # noqa: E402
from courseforge.a11y import (batch, contrast, dump, fixes_only, preview,  # noqa: E402
                              push, restyle, routes)
from courseforge.a11y.workdir import load_fixes, load_manifest, workdir  # noqa: E402
from test_a11y import FakeApp, FakeClient  # noqa: E402

fix = fixes_only.repair


def hls(hexcolor):
    h = hexcolor.lstrip("#")
    return colorsys.rgb_to_hls(*(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)))


class RepairTests(unittest.TestCase):
    """One repair at a time, each checked against the gate as well."""

    def assertGatePasses(self, before, after):
        self.assertEqual(fixes_only.verify_fixes(before, restyle.asciify(after)), [])

    def test_bold_first_row_becomes_a_header_row_that_looks_the_same(self):
        page = ('<table><tr><td><strong>Week</strong></td><td><strong>Reading</strong></td></tr>'
                '<tr><td>1</td><td>Chapter 1</td></tr></table>')
        out, made, _ = fix(page)
        self.assertIn('<th style="text-align: left" scope="col"><strong>Week</strong></th>', out)
        self.assertEqual(out.count("<th"), 2)
        self.assertIn("<td>1</td>", out, "the body rows stay data cells")
        self.assertEqual(made, ["Made the first row of 1 table a header row"])
        self.assertEqual(restyle.a11y_issues(out), [])
        self.assertGatePasses(page, out)

    def test_thead_cells_become_headers_without_turning_bold(self):
        page = ('<table><thead><tr><td>Day</td><td>Topic</td></tr></thead>'
                '<tbody><tr><td>Mon</td><td>Cells</td></tr></tbody></table>')
        out, made, _ = fix(page)
        self.assertIn("font-weight: normal", out, "a header that was not bold must not turn bold")
        self.assertEqual(out.count('scope="col"'), 2)
        self.assertGatePasses(page, out)

    def test_existing_header_cells_get_scope(self):
        page = ('<table><tr><th>Name</th><th>Score</th></tr>'
                '<tr><th>Ann</th><td>3</td></tr></table>')
        out, made, _ = fix(page)
        self.assertEqual(out.count('scope="col"'), 2)
        self.assertEqual(out.count('scope="row"'), 1)
        self.assertIn("Marked 3 header cells as heading their row or column", made)

    def test_a_layout_table_of_links_is_not_given_a_header(self):
        page = ('<table><tr><td><strong><a href="/a">Syllabus</a></strong></td>'
                '<td><strong><a href="/b">Modules</a></strong></td></tr>'
                '<tr><td><a href="/c">Grades</a></td><td><a href="/d">Help</a></td></tr></table>')
        out, made, _ = fix(page)
        self.assertEqual(out, page)
        self.assertEqual(made, [])

    def test_a_plain_first_row_is_left_and_reported(self):
        page = ("<table><tr><td>Week</td><td>Reading</td></tr>"
                "<tr><td>1</td><td>Chapter 1</td></tr></table>")
        out, made, _ = fix(page)
        self.assertEqual(out, page, "not an obvious header row, so not guessed at")
        left = fixes_only.left_on(out)
        self.assertTrue(any(f["text"].startswith("Table with no header cells") for f in left))
        self.assertTrue(all(f["why"] for f in left))

    def test_empty_link_removed(self):
        page = '<p>Read the notes.</p><p><a href="https://example.edu/x">&nbsp;</a></p>'
        out, made, _ = fix(page)
        self.assertNotIn("<a ", out)
        self.assertEqual(len(made), 1)
        self.assertIn("empty link", made[0])
        self.assertGatePasses(page, out)

    def test_empty_link_that_may_show_an_icon_is_kept(self):
        for page in ('<p>Next <a href="/n" class="icon-arrow-right"></a></p>',
                     '<p>Next <a href="/n"><i class="icon-arrow-right"></i></a></p>',
                     '<p>Next <a href="/n" aria-label="Next page"></a></p>'):
            with self.subTest(page=page):
                out, made, kept = fix(page)
                self.assertEqual(out, page)
                self.assertTrue(kept or fixes_only.left_on(out))

    def test_empty_link_between_two_words_is_kept_rather_than_join_them(self):
        page = '<p>foo<a href="/x"></a>bar and more</p>'
        out, made, kept = fix(page)
        self.assertEqual(out, page)
        self.assertTrue(any("join" in k["why"] for k in kept))

    def test_empty_heading_removed_but_one_with_an_id_kept(self):
        page = '<h2>Week 1</h2><h3>&nbsp;</h3><p>Text here.</p><h3 id="top"></h3>'
        out, made, kept = fix(page)
        self.assertNotIn("<h3>&nbsp;</h3>", out)
        self.assertIn('<h3 id="top"></h3>', out)
        self.assertIn("Removed 1 empty heading with no words", made)
        self.assertTrue(kept)
        self.assertGatePasses(page, out)

    def test_skipped_heading_level_corrected_with_its_size_kept(self):
        page = "<h2>Unit</h2><h4>Reading</h4><h5>Part A</h5><h4>Writing</h4>"
        out, made, _ = fix(page)
        self.assertEqual(out, '<h2>Unit</h2><h3 style="font-size: 1em">Reading</h3>'
                              '<h4 style="font-size: 0.83em">Part A</h4>'
                              '<h3 style="font-size: 1em">Writing</h3>')
        self.assertIn("Corrected 3 headings that skipped a level, keeping the same size on screen", made)
        self.assertEqual(restyle.a11y_issues(out), [])
        self.assertGatePasses(page, out)

    def test_a_page_that_starts_at_h4_is_lifted_to_h3_and_keeps_an_inline_size(self):
        page = '<h4 style="font-size: 20px; color: #333333">Intro</h4><p>Words.</p>'
        out, made, _ = fix(page)
        self.assertTrue(out.startswith('<h3 style="font-size: 20px; color: #333333">Intro</h3>'))

    def test_font_tag_becomes_a_span_with_the_same_styling(self):
        page = '<p><font color="#1a5e20" size="4" face="Verdana, sans-serif">Due Friday</font></p>'
        out, made, _ = fix(page)
        self.assertEqual(out, '<p><span style="color: #1a5e20; font-size: large; '
                              'font-family: Verdana, sans-serif">Due Friday</span></p>')
        self.assertGatePasses(page, out)

    def test_center_becomes_inline_centring_unless_it_holds_a_table(self):
        out, made, _ = fix("<center><img src=\"/a.png\" alt=\"Map\"> Campus map</center>")
        self.assertEqual(out, '<div style="text-align: center"><img src="/a.png" alt="Map"> Campus map</div>')
        page = "<center><table><tr><td>x</td></tr></table></center>"
        out, made, kept = fix(page)
        self.assertIn("<center>", out)
        self.assertTrue(any("<center>" in k["text"] for k in kept))

    def test_faint_text_moves_to_the_nearest_shade_of_its_own_hue(self):
        page = '<p style="color: #8fb3e0">Submit by Friday.</p>'      # a pale blue
        out, made, _ = fix(page)
        new = out.split("color: ")[1].split('"')[0]
        self.assertGreaterEqual(contrast.ratio(new, "#ffffff"), 4.5)
        self.assertLess(contrast.ratio(new, "#ffffff"), 4.8, "the nearest passing shade, not black")
        self.assertAlmostEqual(hls(new)[0], hls("#8fb3e0")[0], delta=0.02, msg="same hue")
        self.assertNotIn(new.lower(), {"#061e3f", "#236192"}, "never a school colour")
        self.assertTrue(made[0].startswith("Changed 1 light blue text colour to a darker blue"))
        self.assertGatePasses(page, out)

    def test_faint_greys_are_described_in_plain_words(self):
        page = ('<p><span style="color:#cccccc">one</span> and '
                '<span style="color:#c0c0c0">two</span></p>')
        out, made, _ = fix(page)
        self.assertEqual(made, ["Changed 2 faint grey text colours to a darker grey so they "
                                "read at 4.5:1 or better"])

    def test_light_text_on_a_dark_fill_is_lightened(self):
        page = '<div style="background: #222222"><p style="color: #555555">Note</p></div>'
        out, made, _ = fix(page)
        new = out.split("color: ")[1].split('"')[0]
        self.assertGreaterEqual(contrast.ratio(new, "#222222"), 4.5)
        self.assertIn("background: #222222", out, "the fill is the author's; it stays")

    def test_nothing_that_passes_is_recoloured_and_a_banner_is_not_touched(self):
        page = ('<div style="background: #5b2a86; padding: 12px"><h2 style="color: #ffffff">Hi</h2>'
                '<p style="color: #f1e8fa">Spring</p></div><p style="color: #333333">Body</p>')
        out, made, _ = fix(page)
        self.assertEqual(out, page)
        self.assertEqual(made, [])

    def test_what_is_never_changed(self):
        page = ('<h2>Notes</h2><p>Use <b>bold</b> and <i>italic</i> in running text.</p>'
                '<p>- first item<br>- second item</p><p>1. one 2. two</p>'
                '<p><img src="https://example.edu/a.png"></p>'
                '<p><strong>Instructions:</strong></p>')
        out, made, _ = fix(page)
        self.assertEqual(out, page, "bold, typed lists, pictures and bold labels are left alone")
        left = fixes_only.left_on(out)
        texts = " | ".join(f["text"] for f in left)
        self.assertIn("Picture with no description", texts)
        self.assertIn("bold paragraph", texts)
        bold = next(f for f in left if f.get("bold"))
        self.assertIn("Bold used as structure", bold["why"])

    def test_two_titles_and_no_headings_are_reported_not_fixed(self):
        long = "<p>" + "A sentence that keeps going on. " * 20 + "</p>"
        out, made, _ = fix(long)
        self.assertEqual(out, long)
        self.assertTrue(any(f["text"].startswith("No headings") for f in fixes_only.left_on(out)))
        two = "<h1>One</h1><p>x</p><h1>Two</h1>"
        out, made, _ = fix(two)
        self.assertEqual(out, two)
        self.assertTrue(any(f["text"].startswith("This page has 2 titles")
                            for f in fixes_only.left_on(out)))

    def test_a_second_pass_changes_nothing(self):
        page = ('<h2>A</h2><h4>B</h4><p><font color="#bbbbbb">faint</font></p>'
                '<table><tr><td><b>X</b></td><td><b>Y</b></td></tr><tr><td>1</td><td>2</td></tr></table>'
                '<p><a href="/e"></a></p>')
        once, made, _ = fix(page)
        self.assertTrue(made)
        twice, made2, _ = fix(once)
        self.assertEqual(once, twice)
        self.assertEqual(made2, [])


class GateTests(unittest.TestCase):
    """The same gate as the looks, plus no template structure."""

    PAGE = ("<h2>Week 1</h2><h4>Reading</h4><p>Read <a href='x'>this</a> and "
            '<a href="https://example.edu/r">that</a>.</p>'
            '<p><img src="https://example.edu/a.png" alt="A chart"></p>')

    def setUp(self):
        self.out = restyle.asciify(fix(self.PAGE)[0])

    def test_the_repaired_page_passes(self):
        self.assertEqual(fixes_only.verify_fixes(self.PAGE, self.out), [])
        issues, _after = restyle.verify_item(self.PAGE, self.out, "fixed", "fixes")
        self.assertEqual(issues, [])

    def test_a_wrapper_hero_or_fill_fails(self):
        for bad in (restyle.WRAP_OPEN + self.out + "</div>",
                    self.out.replace("<h2>", '<div style="border-top: 5px solid #E9A821"><h2>', 1)
                    .replace("</h2>", "</h2></div>", 1),
                    self.out.replace("<p>", '<p style="background: #eef4fa">', 1),
                    self.out.replace("<p>", '<p style="padding: 18px; margin: 12px">', 1)):
            with self.subTest(bad=bad[:60]):
                issues = fixes_only.verify_fixes(self.PAGE, bad)
                self.assertTrue(any(i.startswith("template structure added") for i in issues), issues)

    def test_changed_words_links_or_pictures_fail(self):
        cases = {"VISIBLE TEXT CHANGED": self.out.replace("Reading", "Readings"),
                 "href set changed": self.out.replace("https://example.edu/r", "https://example.edu/q"),
                 "src set changed": self.out.replace("a.png", "b.png"),
                 "image tag changed": self.out.replace('alt="A chart"', 'alt="A graph"')}
        for want, bad in cases.items():
            with self.subTest(want=want):
                self.assertIn(want, fixes_only.verify_fixes(self.PAGE, bad))

    def test_removing_a_link_with_words_fails(self):
        bad = self.out.replace('<a href="https://example.edu/r">that</a>', "that")
        self.assertIn("href set changed", fixes_only.verify_fixes(self.PAGE, bad))


class Base(unittest.TestCase):
    PAGES = [
        {"kind": "page", "id": "own-design", "title": "Home",
         "body": ('<div style="font-family: Georgia, serif">'
                  '<h2>Welcome</h2><h4>This week</h4>'
                  '<p><span style="color: #aaaaaa">Read chapter 2 first.</span></p>'
                  '<table><tr><td><b>Day</b></td><td><b>Topic</b></td></tr>'
                  '<tr><td>Tue</td><td>Cells</td></tr></table></div>')},
        {"kind": "page", "id": "fine", "title": "Already fine",
         "body": "<h2>Office hours</h2><p>Tuesdays at noon in room 101, or by appointment.</p>"},
        {"kind": "quiz", "id": 9, "title": "Quiz 1", "body": "<h2>Quiz</h2><h4>Rules</h4><p>Two attempts.</p>"},
        {"kind": "assignment", "id": 51, "title": "Midterm (New Quizzes)",
         "body": "<h2>Midterm</h2><h4>Rules</h4><p>One attempt.</p>"},
        {"kind": "assignment", "id": 52, "title": "Essay", "body": "<h2>Essay</h2><h4>Rules</h4><p>Write.</p>"},
    ]

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cf-fixes-"))
        self.client = FakeClient(self.PAGES)
        real = self.client.assignments_content

        def assignments(cid):
            rows = real(cid)
            for r in rows:
                if str(r["id"]) == "51":
                    r["is_quiz_lti_assignment"] = True
            return rows
        self.client.assignments_content = assignments
        self.app = FakeApp(self.root, self.client)
        self.cid = "999"
        self.wd = workdir(self.app.course_dir(self.cid))
        dump.dump(self.client, self.cid, self.wd, course_label="Test Course",
                  base_url="https://canvas.test")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def req(self, method, path, params=None, body=None, query=None):
        return routing.Request(app=self.app, handler=None, method=method, path=path,
                               params=dict({"cid": self.cid}, **(params or {})),
                               query=query or {}, body=body or {})


class FixesOnlyFlowTests(Base):
    def test_fixed_pages_pass_and_unchanged_pages_are_not_sent(self):
        s = restyle.transform(self.wd, "fixes")
        self.assertEqual(s["look"], "fixes")
        self.assertEqual(s["unchanged"], 1)
        report = restyle.verify(self.wd)
        self.assertTrue(report["ok"], report["items"])
        m = load_manifest(self.wd)
        by = {restyle.item_key(it): it for it in m["items"]}
        self.assertEqual(by["page_fine"]["transform_note"], "unchanged")
        self.assertNotIn("styled_file", by["page_fine"])
        home = by["page_own-design"]
        self.assertEqual(home["transform_note"], "fixed")
        self.assertEqual(home["fixes_made"], [
            "Made the first row of 1 table a header row",
            "Corrected 1 heading that skipped a level, keeping the same size on screen",
            "Changed 1 light grey text colour to a darker grey so it reads at 4.5:1 or better"])
        styled = (self.wd / home["styled_file"]).read_text(encoding="utf-8")
        self.assertIn("font-family: Georgia, serif", styled, "the page keeps its own font")
        self.assertNotIn("max-width: 980px", styled)
        p = push.plan(self.wd)
        planned = {r["key"] for r in p["rows"]}
        self.assertNotIn("page_fine", planned)
        reason = next(r["reason"] for r in p["skipped"] if r["key"] == "page_fine")
        self.assertIn("nothing to fix", reason)
        self.assertIn("accessibility fixes only", push.confirm_sentence(p, "Test Course"))
        result = push.push(self.client, self.cid, self.wd)
        self.assertEqual(result["live_fails"], 0)
        self.assertNotIn("fine", [w[1] for w in self.client.writes])

    def test_a_page_that_fails_the_gate_is_not_sent(self):
        restyle.transform(self.wd, "fixes")
        m = load_manifest(self.wd)
        home = next(it for it in m["items"] if it["key"] == "page_own-design")
        path = self.wd / home["styled_file"]
        path.write_text(restyle.WRAP_OPEN + path.read_text(encoding="utf-8") + "</div>",
                        encoding="utf-8")
        report = restyle.verify(self.wd)
        self.assertFalse(report["ok"])
        with self.assertRaises(push.PushRefused):
            push.plan(self.wd)

    def test_state_and_review_say_what_was_fixed_and_what_is_left(self):
        routes.transform(self.req("POST", "/t", body={"look": "fixes"})).fn(lambda *a, **k: None)
        st = routes.build_state(self.app, self.cid)
        rows = {r["key"]: r for r in st["items"]}
        self.assertEqual(rows["page_fine"]["state"], "unchanged")
        self.assertEqual(st["counts"]["unchanged"], 1)
        self.assertIn("Fixes only", st["summary"])
        self.assertTrue(rows["page_own-design"]["verify"]["checks"]["design"])
        after = routes.item(self.req("GET", "/i", params={"key": "page_own-design"},
                                     query={"which": ["after"]}))
        self.assertEqual(after["fixes"]["made"][0], "Made the first row of 1 table a header row")
        for f in after["fixes"]["left"]:
            self.assertTrue(f["why"])
            if f["where"] == "element":
                self.assertIn('data-cf-find="%s' % f["id"], after["html"])
        unchanged = routes.item(self.req("GET", "/i", params={"key": "page_fine"},
                                         query={"which": ["before"]}))
        self.assertTrue(unchanged["fixes"]["unchanged"])

    def test_fixes_is_a_fourth_choice_everywhere_a_look_is_accepted(self):
        self.assertIn("fixes", restyle.LOOKS)
        self.assertIn("fixes", routes.build_state(self.app, self.cid)["looks"])
        looks = {l["id"]: l for l in routes.looks_preview(self.req("GET", "/l"))["looks"]}
        self.assertEqual(looks["fixes"]["label"], "Fixes only")
        self.assertEqual(len(looks["fixes"]["lines"]), 2)
        self.assertEqual(preview.render("fixes"), looks["fixes"]["html"])
        with self.assertRaises(routing.HTTPError):
            routes.transform(self.req("POST", "/t", body={"look": "neon"}))
        summary = batch.run(self.app, [self.cid], look="fixes", apply=False)
        row = summary["rows"][0]
        self.assertEqual(row["verify"], "PASS", row)
        self.assertEqual(row["unchanged"], 1)
        from courseforge.a11y import cli
        import argparse
        ap = argparse.ArgumentParser()
        cli.register(ap.add_subparsers(dest="area"))
        args = ap.parse_args(["a11y", "restyle", "--course", "1", "--look", "fixes"])
        self.assertEqual(args.look, "fixes")

    def test_saved_default_fixes_is_honoured(self):
        self.app.cfg.a11y_look = "fixes"
        st = routes.build_state(self.app, self.cid)
        self.assertEqual(st["default_look"], "fixes")
        routes.transform(self.req("POST", "/t", body={})).fn(lambda *a, **k: None)
        self.assertEqual(load_manifest(self.wd)["look"], "fixes")


class LeaveOutTestsTests(Base):
    def toggle(self, on):
        return routes.fixes(self.req("POST", "/f", body={"leave_out_tests": on}))

    def test_quizzes_and_tests_leave_the_list_scan_restyle_and_apply(self):
        st = self.toggle(True)
        self.assertTrue(load_fixes(self.wd)["leave_out_tests"], "remembered for this course")
        keys = {r["key"] for r in st["items"]}
        self.assertNotIn("quiz_9", keys)
        self.assertNotIn("assignment_51", keys, "a New Quizzes assignment is a test")
        self.assertIn("assignment_52", keys)
        self.assertEqual(st["tests"]["left_out"], 2, "the count is shown")
        self.assertIn("2 quizzes and tests left out", st["summary"])
        self.assertNotIn("quiz_9", {r["key"] for r in restyle.scan(self.wd)})
        # (clean is not used here: it refuses this fixture's coloured span on a
        # wrapped page, which is the clean look's own rule, not this toggle's)
        for look in ("hybrid", "fixes"):
            with self.subTest(look=look):
                s = restyle.transform(self.wd, look)
                self.assertEqual(s["left_out"], 2)
                self.assertTrue(restyle.verify(self.wd)["ok"])
                p = push.plan(self.wd)
                planned = {r["key"] for r in p["rows"]}
                self.assertFalse(planned & {"quiz_9", "assignment_51"})
                self.assertIn("assignment_52", planned)

    def test_turning_it_on_after_a_restyle_still_keeps_them_out_of_apply(self):
        restyle.transform(self.wd, "fixes")
        restyle.verify(self.wd)
        self.assertIn("quiz_9", {r["key"] for r in push.plan(self.wd)["rows"]})
        self.toggle(True)
        out = routes.push_(self.req("POST", "/p", body={"apply": False}))
        planned = {r["key"] for r in out["planned"]}
        self.assertFalse(planned & {"quiz_9", "assignment_51"})
        reasons = {r["key"]: r["reason"] for r in out["skipped"]}
        self.assertIn("left out", reasons["quiz_9"])

    def test_off_by_default_and_counted_when_off(self):
        st = routes.build_state(self.app, self.cid)
        self.assertFalse(st["leave_out_tests"])
        self.assertEqual(st["tests"]["count"], 2)
        self.assertEqual(st["tests"]["left_out"], 0)
        self.assertIn("quiz_9", {r["key"] for r in st["items"]})

    def test_batch_can_leave_them_out_of_every_course(self):
        summary = batch.run(self.app, [self.cid], look="fixes", apply=False, leave_out_tests=True)
        row = summary["rows"][0]
        self.assertEqual(row["left_out"], 2)
        self.assertEqual(row["kinds"], ["page", "assignment", "discussion", "syllabus"])


class ReviewRegressions(unittest.TestCase):
    """The fourteen problems an independent review found, each with its input."""

    def gate(self, before, after):
        return fixes_only.verify_fixes(before, restyle.asciify(after))

    # 1. the last background wins; a picture or gradient is unknown
    def test_1_readable_text_on_a_dark_later_background_is_left_alone(self):
        for page in ('<p style="background:#ffffff; background-color:#333333; color:#ffffff">Readable</p>',
                     '<p style="background-image:url(x.jpg); background-color:#ffffff; color:#ffffff">Over a photo</p>',
                     '<p style="background-image:linear-gradient(#000,#333); color:#eeeeee">On a gradient</p>'):
            with self.subTest(page=page):
                out, made, kept = fix(page)
                self.assertEqual(out, page)
                self.assertEqual(made, [])
        out, made, kept = fix('<p style="background-image:url(x.jpg); color:#777777">Over a photo</p>')
        self.assertTrue(any("picture or gradient" in k["text"] for k in kept))

    def test_1_the_gate_refuses_a_colour_change_that_lowers_contrast(self):
        page = '<p style="background:#ffffff; background-color:#333333; color:#ffffff">Readable</p>'
        bad = page.replace("color:#ffffff", "color:#757575")
        self.assertIn("text made harder to read", self.gate(page, bad))

    # 2. styles are escaped on the way out, in every path
    def test_2_entities_in_a_style_survive_every_rewrite(self):
        cases = ['<p style="color:#aaaaaa; font-family:&quot;Lato&quot;, sans-serif">Read</p>',
                 '<h2>A</h2><h4 style="font-family:&quot;Lato&quot;, sans-serif">B</h4>',
                 '<p><font color="#1a5e20" style="font-family:&quot;Lato&quot;, sans-serif">x</font></p>',
                 "<p style='color:#aaaaaa; font-family:\"Lato\", sans-serif'>Read</p>",
                 '<table style="font-family:&quot;Lato&quot;"><tr><td><b>A</b></td><td><b>B</b></td></tr>'
                 '<tr><td>a</td><td>b</td></tr></table>']
        for page in cases:
            with self.subTest(page=page):
                out, made, _ = fix(page)
                self.assertTrue(made)
                self.assertNotIn('"Lato"', out, "a raw quote would end the attribute")
                fams = [fixes_only.style_of(m.group(0)) for m in fixes_only.TOKEN.finditer(out)
                        if "Lato" in m.group(0)]
                self.assertTrue(fams and all('"Lato"' in f for f in fams), fams)
                self.assertEqual(self.gate(page, out), [])

    def test_2_the_gate_catches_a_broken_style_attribute(self):
        page = '<p style="color:#aaaaaa; font-family:&quot;Lato&quot;, sans-serif">Read</p>'
        bad = '<p style="color:#767676; font-family:"Lato", sans-serif">Read</p>'
        self.assertIn("styling changed beyond the reported fixes", self.gate(page, bad))

    # 4. the gate sees changes that hide or rename things
    def test_4_hiding_or_renaming_is_caught(self):
        page = ('<p>Read <a href="/a" title="Reading">the notes</a>.</p>'
                '<p>Map: <img src="/m.png" alt="Campus map"> here.</p>')
        cases = {
            "aria-hidden": page.replace('<a href="/a"', '<a aria-hidden="true" href="/a"'),
            "white text": page.replace("<p>Read", '<p style="color:#ffffff">Read'),
            "font-size 0": page.replace("<p>Read", '<p style="font-size:0">Read'),
            "hidden": page.replace("<p>Read", "<p hidden>Read"),
            "title": page.replace('title="Reading"', 'title="Nothing"'),
            "picture moved": page.replace('<p>Map: <img src="/m.png" alt="Campus map"> here.</p>',
                                          '<p>Map: here.</p><img src="/m.png" alt="Campus map">'),
        }
        for name, bad in cases.items():
            with self.subTest(name=name):
                self.assertTrue(self.gate(page, bad), name)

    # 7. a link with a title has a name
    def test_7_an_empty_link_with_a_title_is_kept(self):
        page = '<p>Get it <a href="/files/1" title="Download syllabus"></a></p>'
        out, made, kept = fix(page)
        self.assertEqual(out, page)
        self.assertTrue(any("title" in k["why"] for k in kept))

    # 8. empty corners stay data cells; bold data rows are not headers
    def test_8_an_empty_corner_stays_a_data_cell(self):
        page = ('<table><tr><td></td><td><b>Mon</b></td><td><b>Tue</b></td></tr>'
                '<tr><td>Room</td><td>A</td><td>B</td></tr></table>')
        out, made, _ = fix(page)
        self.assertIn("<td></td>", out)
        self.assertEqual(out.count("<th"), 2)
        self.assertNotIn("<th scope", out.split("Mon")[0].replace('<th style', ''))

    def test_8_a_bold_total_row_or_bold_rows_below_are_left_for_a_person(self):
        for page in ('<table><tr><td><b>Total</b></td><td><b>$50</b></td></tr>'
                     '<tr><td>Tax</td><td>$5</td></tr></table>',
                     '<table><tr><td><b>A</b></td><td><b>B</b></td></tr>'
                     '<tr><td><b>C</b></td><td><b>D</b></td></tr></table>'):
            with self.subTest(page=page):
                out, made, kept = fix(page)
                self.assertEqual(out, page)
                self.assertTrue(any("may or may not be a header" in k["text"] for k in kept))

    # 9. attributes are escaped exactly once
    def test_9_a_font_title_is_not_double_escaped(self):
        out, made, _ = fix('<p><font title="Tom &amp; Jerry" color="#1a5e20">x</font></p>')
        self.assertIn('title="Tom &amp; Jerry"', out)
        self.assertNotIn("&amp;amp;", out)

    # 10. a header keeps the row's alignment
    def test_10_the_rows_own_alignment_is_kept(self):
        out, made, _ = fix('<table><tr align="center"><td><b>A</b></td><td><b>B</b></td></tr>'
                           '<tr><td>1</td><td>2</td></tr></table>')
        self.assertIn("text-align: center", out)
        self.assertNotIn("text-align: left", out)

    # 11. comments and code are never repaired
    def test_11_a_commented_out_heading_is_not_a_fix(self):
        for page in ("<h2>A</h2><!-- <h5>old</h5> --><p>x</p>",
                     "<h2>A</h2><pre><h5>sample</h5></pre>",
                     '<h2>A</h2><code><font color="#ccc">x</font></code>'):
            with self.subTest(page=page):
                out, made, _ = fix(page)
                self.assertEqual(out, page)
                self.assertEqual(made, [])

    # 12. no silent cap
    def test_12_sixty_centres_are_all_converted(self):
        page = "".join("<center>Line %d</center>" % i for i in range(60))
        out, made, kept = fix(page)
        self.assertNotIn("<center", out)
        self.assertIn("Replaced 60 old <center> tags with inline centring that looks the same", made)
        self.assertEqual(kept, [])

    # 14. speed, and the valueless alt
    def test_14_many_faint_paragraphs_and_empty_links_are_quick(self):
        import time
        page = "<p style='color:#aaaaaa'>Faint words here.</p>" * 2000
        t0 = time.time()
        out, made, _ = fix(page)
        self.assertLess(time.time() - t0, 4.0)
        self.assertEqual(made, ["Changed 2000 light grey text colours to a darker grey so "
                                "they read at 4.5:1 or better"])
        page = '<p>Word <a href="/x"></a> word.</p>' * 1500
        t0 = time.time()
        out, made, _ = fix(page)
        self.assertLess(time.time() - t0, 4.0)
        self.assertNotIn("<a ", out)

    def test_14_a_valueless_alt_is_decorative_in_both_counts(self):
        from courseforge import htmlclean
        from courseforge.a11y import locate
        page = '<p>Logo <img src="https://example.edu/a.png" alt></p>'
        self.assertEqual(restyle.a11y_issues(page), [])
        finds, _ = locate.findings(page, htmlclean.clean(page))
        self.assertEqual(finds, [])


class TestListingFailure(Base):
    def test_14_a_failed_listing_treats_every_assignment_as_a_possible_test(self):
        def boom(cid):
            raise RuntimeError("Canvas 500")
        self.client.assignments_content = boom
        logs = []
        dump.dump(self.client, self.cid, self.wd, log=lambda m, *a: logs.append(m))
        m = load_manifest(self.wd)
        self.assertTrue(m["tests_unknown"])
        self.assertTrue(any("could not ask Canvas" in line for line in logs))
        routes.fixes(self.req("POST", "/f", body={"leave_out_tests": True}))
        st = routes.build_state(self.app, self.cid)
        self.assertTrue(st["tests"]["unknown"])
        keys = {r["key"] for r in st["items"]}
        self.assertFalse(keys & {"assignment_51", "assignment_52", "quiz_9"})


if __name__ == "__main__":
    unittest.main()
