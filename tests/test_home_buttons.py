"""Home pages built from buttons survive a restyle. Standard library only.

Run:  python -m unittest tests.test_home_buttons

Many faculty build their home page from buttons: links styled as buttons, in
a row or a grid, sometimes pictures inside links, sometimes Canvas's own
classes (btn, btn-primary, Button). Each kind below is run through every look
and Fixes only, the real path (transform, then verify), and must come out:

  * through the gate: links, their words, their targets and their pictures
    unchanged (verify passes, so the page can be sent)
  * still buttons: the element that draws each button keeps its padding and a
    fill or a border, keeps its class, and its words stay readable on it
  * still in a row or grid: the container's layout declarations survive

Before this, the clean look stripped every fill and kept the link colour, so
a white-on-blue button became white text on a white page; and a home page
of buttons that was wrapped (not templated) failed clean's own verify and
could not be sent at all.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from courseforge.a11y import contrast, restyle  # noqa: E402

LOOKS = ("clean", "hybrid", "rich", "fixes")

ROW_INLINE = (
    "<h2>Welcome to BIO 101</h2>"
    '<div style="display: flex; flex-wrap: wrap; gap: 12px; justify-content: center;">'
    '<a href="https://canvas.test/courses/1/pages/start-here" style="display: inline-block; '
    'padding: 12px 20px; background: #1d4f91; color: #ffffff; border-radius: 6px; '
    'text-decoration: none; font-weight: 700;">Start Here</a>'
    '<a href="https://canvas.test/courses/1/assignments/syllabus" style="display: inline-block; '
    'padding: 12px 20px; background-color: #1d4f91; color: #ffffff; border-radius: 6px; '
    'text-decoration: none; font-weight: 700;">Syllabus</a>'
    '<a href="https://canvas.test/courses/1/modules" style="display: inline-block; '
    'padding: 12px 20px; background: #1d4f91; color: #ffffff; border-radius: 6px; '
    'text-decoration: none; font-weight: 700;">Modules</a>'
    "</div>")

CANVAS_CLASSES = (
    "<h2>Course Home</h2>"
    '<p style="text-align: center;">'
    '<a class="btn btn-primary" href="/courses/1/pages/start-here">Start Here</a> '
    '<a class="btn" href="/courses/1/announcements">Announcements</a> '
    '<a class="Button Button--primary" href="/courses/1/modules">Modules</a></p>')

IMAGE_GRID = (
    "<h2>Pick a unit</h2>"
    '<div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px;">'
    '<a href="/courses/1/modules/11"><img src="/courses/1/files/21/preview" alt="Unit 1: Cells" '
    'style="width: 100%; border-radius: 8px;"></a>'
    '<a href="/courses/1/modules/12"><img src="/courses/1/files/22/preview" alt="Unit 2: Genetics" '
    'style="width: 100%; border-radius: 8px;"></a>'
    '<a href="/courses/1/modules/13"><img src="/courses/1/files/23/preview" alt="Unit 3: Evolution" '
    'style="width: 100%; border-radius: 8px;"></a>'
    "</div>")

TABLE_GRID = (
    "<h2>Quick links</h2>"
    '<table style="width: 100%; border-collapse: separate; border-spacing: 10px;"><tbody><tr>'
    '<td style="background: #7a1f3d; padding: 14px; text-align: center; border-radius: 6px;">'
    '<a href="/courses/1/pages/office-hours" style="color: #ffffff; text-decoration: none;">Office Hours</a></td>'
    '<td style="background: #7a1f3d; padding: 14px; text-align: center; border-radius: 6px;">'
    '<a href="/courses/1/grades" style="color: #ffffff; text-decoration: none;">Grades</a></td>'
    "</tr><tr>"
    '<td style="background: #7a1f3d; padding: 14px; text-align: center; border-radius: 6px;">'
    '<a href="/courses/1/discussion_topics" style="color: #ffffff; text-decoration: none;">Discussions</a></td>'
    '<td style="background: #7a1f3d; padding: 14px; text-align: center; border-radius: 6px;">'
    '<a href="/courses/1/pages/help" style="color: #ffffff; text-decoration: none;">Get Help</a></td>'
    "</tr></tbody></table>")

INNER_SPAN = (
    "<h2>This week</h2>"
    '<p style="display: flex; gap: 8px;">'
    '<a href="/courses/1/pages/week-3" style="text-decoration: none;">'
    '<span style="display: inline-block; background: #0b6e4f; color: #ffffff; padding: 10px 16px; '
    'border-radius: 4px;">Week 3</span></a>'
    '<a href="/courses/1/quizzes/7" style="text-decoration: none;">'
    '<span style="display: inline-block; background: #0b6e4f; color: #ffffff; padding: 10px 16px; '
    'border-radius: 4px;"><img src="/courses/1/files/9/preview" alt="" style="width: 16px;"> Quiz</span></a>'
    "</p>")

OUTLINED = (
    "<h2>Resources</h2>"
    '<div style="display: inline-flex; gap: 10px;">'
    '<a href="/courses/1/pages/library" style="display: inline-block; padding: 8px 14px; '
    'border: 2px solid #1d4f91; border-radius: 20px; color: #1d4f91;">Library</a>'
    '<a href="/courses/1/pages/tutoring" style="display: inline-block; padding: 8px 14px; '
    'border: 2px solid #1d4f91; border-radius: 20px; color: #1d4f91;">Tutoring</a></div>')

# The college template's own home page, with a row of buttons inside its card:
# this one takes the templated path (transform_components), not the wrapper.
TEMPLATED = (
    '<div style="max-width: 980px; margin: 0 auto; font-family: Inter, sans-serif; line-height: 1.55;">'
    '<div style="padding: 24px; border-radius: 8px; border-top: 5px solid #E9A821;">'
    '<div style="font-size: 13px;">BIO 101</div>'
    '<h2 style="margin: 6px 0 4px; font-size: 30px; color: #061E3F;">Welcome</h2></div>'
    '<div style="margin-top: 18px; padding: 18px; border: 1px solid #d7dce3; border-top: 4px solid #E9A821;">'
    '<h3 style="color: #061E3F;">Get started</h3>'
    '<div style="display: flex; gap: 10px;">'
    '<a class="btn" href="/courses/1/pages/start" style="padding: 10px 16px; background: #236192; '
    'color: #ffffff; border-radius: 6px;">Start</a>'
    '<a href="/courses/1/modules" style="padding: 10px 16px; background: #236192; color: #ffffff; '
    'border-radius: 6px; display: inline-block;">Modules</a></div></div>'
    '<div style="margin-top: 18px; padding: 16px 18px; border-radius: 8px; border-top: 5px solid #E9A821;">'
    '<p style="margin: 0; color: #4b5563;">Questions go in the Q&amp;A discussion.</p>'
    '<p><a href="/courses/1/pages/contact" style="display: inline-block; padding: 8px 14px; '
    'background: #ffffff; color: #061E3F; border: 1px solid #061E3F; border-radius: 6px;">Contact</a></p>'
    "</div></div>")

PAGES = {"row of inline-styled links": ROW_INLINE, "Canvas button classes": CANVAS_CLASSES,
         "grid of picture links": IMAGE_GRID, "table grid of filled cells": TABLE_GRID,
         "filled span inside each link": INNER_SPAN, "outlined buttons": OUTLINED,
         "college template with buttons": TEMPLATED}

LAYOUT = re.compile(r"(?<![-\w])(display|flex-wrap|gap|justify-content|grid-template-columns|"
                    r"border-spacing|text-align)\s*:\s*([^;\"]+)", re.I)
HEX = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")


def run_look(body, look):
    """The real path for one page: transform then verify, in a temp workdir.
    Returns (html as it would be sent, verify issues)."""
    wd = tempfile.mkdtemp(prefix="cf-btn-")
    try:
        os.makedirs(os.path.join(wd, "bodies"))
        with open(os.path.join(wd, "bodies", "Page_home.html"), "w", encoding="utf-8") as f:
            f.write(body)
        with open(os.path.join(wd, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump({"course_id": "1", "course_label": "BIO 101", "items": [
                {"kind": "page", "id": "home", "key": "page_home", "name": "Home",
                 "file": "bodies/Page_home.html"}]}, f)
        restyle.transform(wd, look)
        report = restyle.verify(wd)
        it = restyle.load_manifest(wd)["items"][0]
        if "styled_file" not in it:                 # Fixes only, nothing to fix
            return body, []
        return restyle.read_styled(it, wd), (report["items"][0]["issues"] if report["items"] else [])
    finally:
        shutil.rmtree(wd, ignore_errors=True)


def links(h):
    """[(href, words, class, element index)] for every <a>."""
    els = restyle._elements(h)
    out = []
    for i, (tag, s0, oe, cs, e, _p) in enumerate(els):
        if tag != "a":
            continue
        open_tag = h[s0:oe]
        href = re.search(r'href\s*=\s*"([^"]*)"', open_tag)
        cls = re.search(r'class\s*=\s*"([^"]*)"', open_tag)
        out.append((href.group(1) if href else None, restyle.visible_text(h[oe:cs]),
                    cls.group(1) if cls else "", i))
    return out, els


def style(h, el):
    m = re.search(r'style\s*=\s*"([^"]*)"', h[el[1]:el[2]])
    return m.group(1) if m else ""


def box_of(h, els, i):
    """The element drawing link i's button: itself, a child, or its parent,
    whichever carries padding. None when nothing does (a picture link)."""
    a = els[i]
    kids = [j for j in range(i + 1, len(els)) if els[j][1] < a[4] and els[j][5] == i]
    parent = a[5]
    for j in [i] + kids + ([parent] if parent is not None else []):
        if "padding" in style(h, els[j]).lower():
            return j
    return None


def colour(st, prop):
    m = re.search(r"(?<![-\w])%s\s*:\s*([^;]+)" % prop, st, re.I)
    if not m:
        return None
    hx = HEX.search(m.group(1))
    return hx.group(0) if hx else None


class HomeButtonsSurvive(unittest.TestCase):
    def check(self, name, body, look):
        out, issues = run_look(body, look)
        self.assertEqual(issues, [], "%s / %s: verify refused it, so it would not be sent" % (name, look))
        before, bels = links(body)
        after, aels = links(out)
        # the gate's promise, restated per link: same targets, words, classes, in order
        self.assertEqual([(h, w, c) for h, w, c, _ in before], [(h, w, c) for h, w, c, _ in after],
                         "%s / %s: links changed" % (name, look))
        self.assertEqual(restyle.IMG.findall(restyle.asciify(body)), restyle.IMG.findall(out),
                         "%s / %s: pictures changed" % (name, look))
        # still buttons
        for (href, words, cls, bi), (_h, _w, _c, ai) in zip(before, after):
            b_box = box_of(body, bels, bi)
            if b_box is None:
                continue                                    # a picture link or class-only button
            a_box = box_of(out, aels, ai)
            self.assertIsNotNone(a_box, "%s / %s: %r lost its padding" % (name, look, words))
            st = style(out, aels[a_box]).lower()
            filled = colour(st, "background(?:-color)?")
            self.assertTrue(filled or re.search(r"(?<![-\w])border\s*:", st),
                            "%s / %s: %r is no longer drawn as a button: %s" % (name, look, words, st))
            self.assertIn("border-radius", st, "%s / %s: %r lost its shape" % (name, look, words))
            # its words stay readable on it
            fg = colour(style(out, aels[ai]), "color") or colour(st, "color")
            if fg:
                bg = filled or "#ffffff"
                self.assertGreaterEqual(contrast.ratio(fg, bg), 4.5,
                                        "%s / %s: %r reads %s on %s" % (name, look, words, fg, bg))
        # still in a row or grid
        want = Counter((p.lower(), v.strip().lower()) for p, v in LAYOUT.findall(body))
        got = Counter((p.lower(), v.strip().lower()) for p, v in LAYOUT.findall(out))
        self.assertEqual(want - got, Counter(), "%s / %s: layout flattened" % (name, look))
        self.assertEqual(body.lower().count("<td"), out.lower().count("<td"))

    def test_every_kind_of_home_page_button_through_every_choice(self):
        for name, body in PAGES.items():
            for look in LOOKS:
                with self.subTest(page=name, look=look):
                    self.check(name, body, look)

    def test_clean_restyles_filled_buttons_as_outlined_buttons(self):
        out, issues = run_look(ROW_INLINE, "clean")
        self.assertEqual(issues, [])
        self.assertNotIn("background", out.lower(), "clean leaves no fill to flag")
        self.assertEqual(out.count("border: 2px solid #1d4f91"), 3)
        self.assertEqual(out.count("color: #1d4f91"), 3, "the words take the button's colour")
        self.assertEqual(out.count("padding: 12px 20px"), 3)

    def test_clean_used_to_leave_white_words_on_white(self):
        """The bug, pinned: strip_fills alone removes the fill and keeps the
        link's white text. outline_buttons runs first now."""
        stripped, _n = restyle.strip_fills(ROW_INLINE)
        self.assertIn("color: #ffffff", stripped)
        self.assertNotIn("background", stripped.lower())
        fixed = restyle.transform_components(ROW_INLINE, "clean")[0]
        self.assertNotIn("color: #ffffff", fixed)

    def test_a_too_pale_fill_becomes_a_navy_outline(self):
        pale = ('<p><a href="/x" style="padding: 8px; border-radius: 4px; background: #ffe08a; '
                'color: #222222;">Pale</a></p>')
        out = restyle.outline_buttons(pale)
        self.assertIn("border: 2px solid %s" % restyle.NAVY, out)
        self.assertIn("color: %s" % restyle.NAVY, out)

    def test_hybrid_footer_leaves_a_buttons_own_colours_alone(self):
        out, _ = run_look(TEMPLATED, "hybrid")
        contact = re.search(r'<a href="/courses/1/pages/contact"[^>]*>', out).group(0)
        self.assertIn("color: #061E3F", contact, "a white button keeps its dark words")

    def test_the_button_detector_finds_each_kind(self):
        for name, body, n in (("inline", ROW_INLINE, 3), ("classes", CANVAS_CLASSES, 3),
                              ("table", TABLE_GRID, 4), ("span", INNER_SPAN, 2),
                              ("outlined", OUTLINED, 2), ("pictures", IMAGE_GRID, 0)):
            with self.subTest(name=name):
                self.assertEqual(len(restyle.find_buttons(body)[0]), n)



class ThePreviewShowsThemAsButtons(unittest.TestCase):
    def test_a_styled_link_keeps_its_button_look_in_the_preview(self):
        from courseforge import htmlclean
        out = htmlclean.clean('<p><a class="btn" href="https://example.org/s" '
                              'style="background:#7a3b00;color:#ffffff;padding:8px 14px;border-radius:6px">Syllabus</a></p>',
                              base_url="https://example.org/")
        self.assertIn("background:#7a3b00", out)
        self.assertIn("padding:8px 14px", out)
        self.assertNotIn("class=", out)                      # classes still do not come through

    def test_an_unsafe_style_on_a_link_is_still_dropped(self):
        from courseforge import htmlclean
        for bad in ("background:url(https://evil.example/x.png)", "position:fixed;top:0;left:0",
                    "width:expression(alert(1))"):
            out = htmlclean.clean(f'<a href="https://example.org/s" style="{bad}">x</a>',
                                  base_url="https://example.org/")
            self.assertNotIn("style=", out, bad)


class ReviewButtonRegressions(unittest.TestCase):
    def test_3_a_link_bar_on_a_stripped_fill_is_not_left_white_on_white(self):
        page = ('<div style="max-width: 980px"><div style="background:#236192;padding:10px">'
                '<a href="/m" style="color:#fff">Modules</a> | '
                '<a href="/g" style="color:#ffffff">Grades</a></div></div>')
        out, issues = run_look(page, "clean")
        self.assertEqual(issues, [])
        for href in ("/m", "/g"):
            tag = re.search(r'<a href="%s"[^>]*>' % href, out).group(0)
            fg = colour(re.search(r'style="([^"]*)"', tag).group(1), "color")
            self.assertGreaterEqual(contrast.ratio(fg, "#ffffff"), 4.5, tag)

    def test_3_verify_refuses_white_links_on_a_page_made_white(self):
        page = ('<div style="max-width: 980px"><div style="background:#236192;padding:10px">'
                '<a href="/m" style="color:#ffffff">Modules</a></div></div>')
        stripped, _n = restyle.strip_fills(page)
        issues, _ = restyle.verify_item(page, stripped, "styled", "clean")
        self.assertIn("text made harder to read", issues)

    def test_13_border_none_does_not_block_the_outline(self):
        page = ('<p><a href="/m" style="background:#236192; color:#ffffff; padding:8px; '
                'border-radius:4px; border:none">Modules</a></p>')
        out = restyle.outline_buttons(page)
        self.assertIn("border: 2px solid #236192", out)
        self.assertNotIn("border:none", out)
        self.assertNotIn("background", out)


if __name__ == "__main__":
    unittest.main()
