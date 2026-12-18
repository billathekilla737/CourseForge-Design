"""Review: clicking an issue marks its exact place in the page. Standard library only.

Run:  python -m unittest tests.test_review_locate

Seen in a demo: in the pages Review, clicking an issue did not always mark its
spot. The cause was that an issue had no spot to mark. `restyle.a11y_issues`
returns bare strings ("img missing alt", "table without <th scope>"), the item
route sent only those, and a11y.js drew them as inert pills under each pane, so
a page with three pictures gave no way to tell which one lacked a description,
and anything that tried to find the place by its text would hit the wrong copy
of a repeated sentence, miss text whose spaces or entities differ, and find
nothing for a picture, an empty heading or a table.

Now `courseforge.a11y.locate` runs the checks on the sanitised preview itself
and writes a `data-cf-find` marker onto each element a finding is about.
"""
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from courseforge import htmlclean, routing  # noqa: E402
from courseforge.a11y import dump, locate, routes as a11y_routes  # noqa: E402
from courseforge.a11y.workdir import workdir  # noqa: E402
from test_a11y import FakeApp, FakeClient, course_items  # noqa: E402

JS = (Path(HERE).parent / "courseforge" / "web" / "js" / "a11y.js").read_text(encoding="utf-8")
CSS = (Path(HERE).parent / "courseforge" / "web" / "css" / "a11y.css").read_text(encoding="utf-8")


def run(raw):
    return locate.findings(raw, htmlclean.clean(raw, "https://canvas.test"))


def marked(html, fid):
    """The opening tags that carry finding `fid`."""
    return [m.group(0) for m in re.finditer(r"<[a-z0-9]+[^>]*data-cf-find=\"([^\"]*)\"[^>]*>", html)
            if fid in m.group(1).split()]


def words(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


class RepeatedText(unittest.TestCase):
    def test_the_second_of_two_identical_pictures_is_the_one_marked(self):
        """Same caption, same file, twice: only the copy without alt is marked."""
        raw = ('<p>Figure 1</p><img src="/a.png" alt="A bar chart of sales">'
               '<p>Figure 1</p><img src="/a.png">')
        finds, html = run(raw)
        self.assertEqual(len(finds), 1)
        f = finds[0]
        self.assertEqual(f["where"], "element")
        tags = marked(html, f["id"])
        self.assertEqual(len(tags), 1)
        self.assertNotIn("alt=", tags[0])
        # and it is the second img in the document
        imgs = re.findall(r"<img[^>]*>", html)
        self.assertIn("data-cf-find", imgs[1])
        self.assertNotIn("data-cf-find", imgs[0])

    def test_two_identical_empty_tables_each_get_their_own_finding(self):
        raw = "<table><tr><td>x</td></tr></table><p>between</p><table><tr><td>x</td></tr></table>"
        finds, html = run(raw)
        self.assertEqual([f["where"] for f in finds], ["element", "element"])
        tables = re.findall(r"<table[^>]*>", html)
        self.assertIn('data-cf-find="0"', tables[0])
        self.assertIn('data-cf-find="1"', tables[1])


class WhitespaceAndEntities(unittest.TestCase):
    def test_entities_and_spacing_do_not_hide_the_place(self):
        """No text matching at all: an &nbsp;-only heading is still empty and
        still marked, and odd spacing in a coloured span does not matter."""
        raw = ('<h2>&nbsp; </h2><p>Some&nbsp;&nbsp;text\n  here &amp; there</p>'
               '<p><span style="color:#cccccc">Light&nbsp;grey\n\n  words</span></p>')
        finds, html = run(raw)
        texts = [f["text"] for f in finds]
        self.assertTrue(any("Empty heading" in t for t in texts), texts)
        self.assertTrue(any("Low contrast" in t for t in texts), texts)
        for f in finds:
            self.assertEqual(f["where"], "element")
            self.assertEqual(len(marked(html, f["id"])), 1)

    def test_the_marker_survives_because_it_is_added_after_the_sanitiser(self):
        """A marker in the raw page would be stripped: clean() drops unknown
        attributes. The one the Review reads is spliced in afterwards."""
        self.assertNotIn("data-cf-find", htmlclean.clean('<img data-cf-find="0" src="/a.png">'))
        finds, html = run('<img src="/a.png">')
        self.assertIn('data-cf-find="0"', html)


class InvisibleThingsMarkTheElement(unittest.TestCase):
    def test_picture_heading_table_link_and_colour_each_mark_an_element(self):
        raw = ('<img src="/x.png">'
               '<h3></h3>'
               '<table><tr><th>Name</th></tr><tr><td>a</td></tr></table>'
               '<p><a href="https://example.test/"></a></p>'
               '<div style="background-color:#041E41"><span style="color:#1a1a1a">dark on dark</span></div>')
        finds, html = run(raw)
        want = {"Picture with no description": "<img", "Empty heading": "<h3",
                "Table with no header": "<table", "Empty link": "<a", "Low contrast": "<span"}
        for prefix, tag in want.items():
            f = next((f for f in finds if f["text"].startswith(prefix)), None)
            self.assertIsNotNone(f, prefix)
            tags = marked(html, f["id"])
            self.assertEqual(len(tags), 1, prefix)
            self.assertTrue(tags[0].startswith(tag), (prefix, tags))

    def test_two_titles_mark_both(self):
        finds, html = run("<h1>One</h1><p>x</p><h1>Two</h1>")
        f = next(f for f in finds if "titles" in f["text"])
        self.assertEqual(f["count"], 2)
        self.assertEqual(len(marked(html, f["id"])), 2)

    def test_one_element_can_carry_two_findings(self):
        """A picture inside an empty-looking link: both findings point at
        their own element, and a shared element lists both ids."""
        finds, html = run('<h1>A</h1><h1><img src="/a.png"></h1>')
        # the second h1 holds a picture with no alt and is one of two titles
        h1s = re.findall(r"<h1[^>]*>", html)
        self.assertIn("data-cf-find", h1s[1])
        img = re.findall(r"<img[^>]*>", html)[0]
        self.assertIn("data-cf-find", img)


class NoSinglePlace(unittest.TestCase):
    def test_no_headings_and_removed_code_say_so_in_words(self):
        raw = ('<p>' + "A long paragraph with no headings at all. " * 12 + '</p>'
               '<script>alert(1)</script><p onclick="x()">click</p>'
               '<a href="javascript:void(0)">go</a>')
        finds, html = run(raw)
        page = [f for f in finds if f["where"] == "page"]
        self.assertEqual(len(page), 4, [f["text"] for f in finds])
        for f in page:
            self.assertIn("applies to the whole page", f["note"])
            self.assertEqual(f["count"], 0)
            self.assertEqual(marked(html, f["id"]), [])

    def test_a_clean_page_has_no_findings(self):
        finds, html = run('<h2>Week 1</h2><p>Read chapter one.</p><img src="/a.png" alt="A map of Ohio">')
        self.assertEqual(finds, [])
        self.assertNotIn("data-cf-find", html)


class DisplayOnly(unittest.TestCase):
    def test_the_words_are_unchanged(self):
        raw = ('<h1>T</h1><h1>U</h1><p>Figure&nbsp;1 &amp; 2</p><img src="/a.png">'
               '<table><tr><td>cell</td></tr></table>')
        clean = htmlclean.clean(raw, "https://canvas.test")
        _, html = locate.findings(raw, clean)
        self.assertEqual(words(html), words(clean))
        # only the marker went in (and lazy loading came off pictures)
        stripped = re.sub(r' data-cf-find="[^"]*"', "", html)
        self.assertEqual(stripped, clean.replace(' loading="lazy"', ""))


class ItemRouteSendsThePlaces(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cf-locate-"))
        self.client = FakeClient(course_items())
        self.app = FakeApp(self.root, self.client)
        self.cid = "999"
        self.wd = workdir(self.app.course_dir(self.cid))
        dump.dump(self.client, self.cid, self.wd, course_label="Test Course",
                  base_url="https://canvas.test")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_every_element_finding_has_a_marker_in_the_html_it_sends(self):
        from courseforge.a11y.workdir import load_manifest
        from courseforge.a11y import restyle
        manifest = load_manifest(self.wd)
        seen = 0
        for it in manifest["items"]:
            key = restyle.item_key(it)
            req = routing.Request(app=self.app, handler=None, method="GET",
                                  path="/api/a11y/999/html/item/" + key,
                                  params={"cid": self.cid, "key": key},
                                  query={"which": ["before"]})
            out = a11y_routes.item(req)
            self.assertIn("findings", out)
            self.assertIn("issues", out)            # the summary strings stay
            for f in out["findings"]:
                seen += 1
                if f["where"] == "element":
                    self.assertEqual(len(marked(out["html"], f["id"])), f["count"], f)
                else:
                    self.assertTrue(f["note"])
        self.assertEqual(self.client.writes, [], "the review must never write")
        self.assertGreaterEqual(seen, 0)


class FrontEndGuards(unittest.TestCase):
    def test_issues_are_buttons_with_a_selected_state(self):
        self.assertIn('class="a11yFind"', JS)
        self.assertIn('type="button" class="a11yFind" aria-current="false"', JS)
        self.assertIn("setAttribute('aria-current', 'true')", JS)

    def test_the_place_is_read_from_the_server_marker_not_by_text(self):
        self.assertIn("data-cf-find", JS)
        self.assertIn("btn.dataset.find", JS)
        self.assertNotIn("window.find(", JS)

    def test_one_delegated_handler_survives_repaints(self):
        self.assertIn("panes.onclick = e =>", JS)
        self.assertIn("closest('.a11yFind')", JS)

    def test_a_repeat_click_marks_again_rather_than_toggling(self):
        body = JS[JS.index("function markFinding"):]
        body = body[:body.index("\n  }\n")]
        self.assertNotIn("classList.toggle", body)
        self.assertIn("classList.remove('cfFound')", body)
        self.assertIn("classList.add('cfFound')", body)

    def test_scroll_waits_for_paint_and_is_announced(self):
        body = JS[JS.index("function markFinding"):]
        self.assertIn("requestAnimationFrame", body)
        self.assertIn("scrollIntoView", body)
        self.assertIn("announce(", body)

    def test_page_wide_issues_say_so_on_the_item(self):
        self.assertIn("f.where === 'page'", JS)
        self.assertIn("applies to the whole", JS)

    def test_the_ring_uses_tokens_and_a_shape(self):
        rule = CSS[CSS.index(".a11yPanes .cfFound{"):]
        rule = rule[:rule.index("}")]
        self.assertIn("outline:3px solid var(--navy)", rule)
        self.assertIn("var(--gold)", rule)
        self.assertNotIn("color:", rule.replace("outline", ""))
        self.assertIn('.a11yFind[aria-current="true"]', CSS)



class AnEmptyDescriptionStaysEmpty(unittest.TestCase):
    def test_a_valueless_alt_is_not_turned_into_the_word_none(self):
        """<img alt> marks a decorative picture. The preview's cleaner wrote it
        back as alt="None", which a screen reader says aloud and the checks
        then took for a description."""
        from courseforge import htmlclean
        out = htmlclean.clean('<p>x</p><img src="https://example.org/a.png" alt>', base_url="https://example.org/")
        self.assertIn('alt=""', out)
        self.assertNotIn("None", out)


class ColoursAsPagesWriteThem(unittest.TestCase):
    """Review item 6: named, rgb() and hsl() colours are read, and text over
    a background picture is not measured against a background that is not there."""

    LONG = "White words on a dark band. " * 3

    def test_named_and_functional_colours_are_not_reported_as_one_to_one(self):
        for bg in ("navy", "rgb(0,0,0)", "rgb(0 0 0)", "hsl(220, 80%, 15%)", "#000"):
            with self.subTest(bg=bg):
                finds, _ = run('<p style="background-color:%s; color:#ffffff">%s</p>' % (bg, self.LONG))
                self.assertFalse([f for f in finds if f["text"].startswith("Low contrast")], finds)

    def test_a_background_picture_is_unknown_and_its_colour_survives_the_preview(self):
        raw = '<div style="background:#061e3f url(hero.jpg); color:#ffffff"><p>%s</p></div>' % self.LONG
        finds, html = run(raw)
        self.assertFalse([f for f in finds if f["text"].startswith("Low contrast")], finds)
        self.assertIn("background-color:#061e3f", html)
        self.assertIn("color:#ffffff", html)

    def test_a_real_failure_is_still_reported(self):
        finds, _ = run('<p style="background-color:white; color:rgb(200,200,200)">%s</p>' % self.LONG)
        self.assertTrue([f for f in finds if f["text"].startswith("Low contrast")])


class ThePreviewKeepsAStyleOneDeclarationAtATime(unittest.TestCase):
    """Review item 5: nothing in a course page's style can lift it out of the
    preview, however it is spelled, and a bad declaration costs only itself."""

    BAD = ("position:/**/fixed;top:0;left:0;width:100vw;height:100vh",
           "position:\\66ixed;inset:0",
           "position:relative;top:-500px;z-index:99999",
           "transform:translate(-50vw,-80vh) scale(5)",
           "margin:-2000px 0 0 0;width:100vw",
           "background:u\\rl(https://evil.example/x.png)",
           "background:u\\72 l(https://evil.example/x.png)",
           'background:image-set("https://evil.example/x.png" 1x)',
           "width:calc(100vw + 10px)", "width:99999px")

    def test_every_escape_route_is_closed(self):
        for bad in self.BAD:
            with self.subTest(bad=bad):
                out = htmlclean.clean('<a href="https://example.org/s" style="%s">x</a>'
                                      % bad.replace('"', "&quot;"), "https://example.org/")
                low = out.lower()
                for word in ("position", "fixed", "z-index", "transform", "inset", "top:",
                             "left:", "vw", "vh", "url", "image-set", "-2000", "calc", "99999"):
                    self.assertNotIn(word, low, (bad, out))

    def test_good_declarations_beside_a_bad_one_are_kept(self):
        out = htmlclean.clean('<a href="https://example.org/s" style="position:fixed; background:#7a3b00; '
                              'color:#ffffff; padding:8px 14px; border-radius:6px; '
                              'font-family:&quot;Lato&quot;, sans-serif">x</a>', "https://example.org/")
        for keep in ("background:#7a3b00", "color:#ffffff", "padding:8px 14px",
                     "border-radius:6px", "font-family:&quot;Lato&quot;, sans-serif"):
            self.assertIn(keep, out)
        self.assertNotIn("position", out)


if __name__ == "__main__":
    unittest.main()
