"""Presenter view and the Open in Canvas links.

There is no JavaScript runner here, so these read the sources: the toggle is
real (a button with aria-pressed, a shortcut, a remembered choice), the style
sheet only acts under its body class and only on screen, it never hides a
destructive button, the confirmation or an error, and every Open in Canvas
link opens a new tab safely and is built from the Canvas address the app is
connected to.
"""
import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "courseforge" / "web"
JS = WEB / "js"
CSS = WEB / "css" / "presenter.css"

LINK_FILES = ("a11y.js", "docs.js", "pdf.js", "components.js", "hub.js")


def read(path):
    return path.read_text(encoding="utf-8")


def strip_comments(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def rules(css):
    """(selector list, declarations) for every style rule, at any nesting.
    At-rule preludes (@media ...) are skipped; their blocks are walked."""
    css = strip_comments(css)
    out, stack, start = [], [], 0
    for i, ch in enumerate(css):
        if ch == "{":
            prelude = css[start:i].strip()
            stack.append(prelude)
            start = i + 1
        elif ch == "}":
            prelude = stack.pop() if stack else ""
            body = css[start:i]
            if prelude and not prelude.startswith("@") and "{" not in body:
                out.append((prelude, body.strip()))
            start = i + 1
        elif ch == ";" and not stack:
            start = i + 1
    return out


class TheToggle(unittest.TestCase):
    def setUp(self):
        self.src = read(JS / "presenter.js")

    def test_it_is_a_pressed_button_in_the_header(self):
        self.assertIn("document.createElement('button')", self.src)
        self.assertIn("setAttribute('aria-pressed'", self.src)
        self.assertIn("document.querySelector('body > header')", self.src)
        self.assertNotIn("#headerActions", self.src.replace("not in #headerActions", ""),
                         "areas rewrite #headerActions; the toggle must live beside it")
        self.assertIn("'Presenter view'", self.src)
        self.assertIn("'Leave presenter view'", self.src)

    def test_it_has_a_shortcut_that_it_announces(self):
        self.assertIn("ev.altKey", self.src)
        self.assertIn("'KeyP'", self.src)
        self.assertIn("aria-keyshortcuts', 'Alt+P'", self.src)
        self.assertIn("Shortcut: Alt+P.", self.src, "the title names the shortcut")

    def test_the_choice_is_remembered(self):
        self.assertIn("localStorage.getItem(KEY)", self.src)
        self.assertIn("localStorage.setItem(KEY", self.src)
        self.assertIn("paint(stored())", self.src, "the stored choice is applied on load")

    def test_it_sets_the_body_class_and_says_so(self):
        self.assertIn("const CLASS = 'presenting'", self.src)
        self.assertIn("document.body.classList.toggle(CLASS", self.src)
        self.assertIn("announce(said)", self.src)

    def test_it_is_the_last_script_before_boot(self):
        html = read(WEB / "index.html")
        self.assertIn('js/presenter.js', html)
        self.assertIn('css/presenter.css', html)
        self.assertLess(html.index('js/presenter.js'), html.index('js/boot.js'))


class TheStyleSheet(unittest.TestCase):
    def setUp(self):
        self.css = read(CSS)
        self.rules = rules(self.css)

    def test_it_has_rules(self):
        self.assertGreater(len(self.rules), 10)

    def test_every_selector_is_under_the_body_class(self):
        for prelude, _ in self.rules:
            for sel in prelude.split(","):
                with self.subTest(selector=sel.strip()):
                    self.assertTrue(sel.strip().startswith("body.presenting"),
                                    "presenter.css must not change anything when it is off")

    def test_it_is_screen_only_so_printing_is_untouched(self):
        body = strip_comments(self.css).strip()
        self.assertTrue(body.startswith("@media screen"), "everything sits inside @media screen")
        self.assertNotIn("@media print", body)
        # Exactly one top-level block: the screen one.
        depth, closes_at_top = 0, 0
        for ch in body:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    closes_at_top += 1
        self.assertEqual(closes_at_top, 1)

    def test_no_new_colours(self):
        for prelude, decls in self.rules:
            with self.subTest(rule=prelude[:60]):
                self.assertNotRegex(decls, r"#[0-9a-fA-F]{3,8}\b",
                                    "colours come from the tokens in style.css")
                self.assertNotRegex(decls, r"\b(rgb|rgba|hsl|hsla|color-mix)\(")

    def test_it_never_hides_what_the_designer_must_act_on(self):
        never = (".btn.danger", ".danger", "cfModal", "#cfNo", "data-cf", "#jobStop",
                 "#jobMsg", "#jobClose", ".callout", ".banner", ".status", "#status",
                 ".modalBack", "#modalHost", "#presenterToggle", ".presToggle")
        hide = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?![.\d])"
                          r"|aria-hidden|clip\s*:")
        for prelude, decls in self.rules:
            if not hide.search(decls):
                continue
            for sel in prelude.split(","):
                for word in never:
                    with self.subTest(selector=sel.strip(), word=word):
                        self.assertNotIn(word, sel)

    def test_hiding_is_display_none_only(self):
        """Gone for everyone, never visually hidden but still read out."""
        for _, decls in self.rules:
            self.assertNotRegex(decls, r"visibility\s*:\s*hidden|opacity\s*:\s*0(?![.\d])")

    def test_the_type_is_a_step_larger(self):
        m = re.search(r"zoom\s*:\s*([\d.]+)", self.css)
        self.assertIsNotNone(m)
        self.assertTrue(1.15 <= float(m.group(1)) <= 1.25)


class OpenInCanvas(unittest.TestCase):
    def setUp(self):
        self.src = {name: read(JS / name) for name in LINK_FILES}

    def test_the_helper_builds_from_the_connected_address_only(self):
        comp = self.src["components.js"]
        self.assertIn("S.health && S.health.base_url", comp)
        start = comp.index("function canvasUrl(")
        body = comp[start:comp.index("function canvasLink(")]
        self.assertIn("canvasBase()", body)
        self.assertIn("encodeURIComponent", body)
        self.assertIn("if (!root", body, "no known address, no link")

    def test_the_helper_opens_a_new_tab_safely_and_names_the_item(self):
        comp = self.src["components.js"]
        start = comp.index("function canvasLink(")
        body = comp[start:comp.index("Object.assign(window", start)]
        self.assertIn('target="_blank" rel="noopener"', body)
        self.assertIn("(opens in a new tab)", body)
        self.assertIn("'Open in Canvas'", body)
        self.assertIn("if (!href) return ''", body)

    def test_every_open_in_canvas_anchor_opens_a_new_tab(self):
        for name, src in self.src.items():
            for m in re.finditer(r"<a\b[^>]*>[^<]*Open in Canvas", src):
                with self.subTest(file=name, link=m.group(0)[:80]):
                    self.assertIn('target="_blank"', m.group(0))
                    self.assertIn('rel="noopener"', m.group(0))

    def test_new_links_go_through_the_helper(self):
        """Each place that now has a link calls canvasUrl, which reads
        S.health.base_url, and none of them reads the url text of an item."""
        expect = {
            "a11y.js": ["canvasUrl(cid, seg, it.id)", "canvasUrl(cid, 'assignments', 'syllabus')",
                        "itemCanvasLink(cid, it) }", "paneHead.innerHTML"],
            "docs.js": ["canvasUrl(courseId, 'files', docsCanvasId(it))",
                        "docsCanvasLink(docsMem(kind.id).courseId, it)", "docsFileHead"],
            "pdf.js": ["canvasUrl(S.pdf.courseId, 'files', r.id)", "+ pdfCanvasLink(r)"],
            "hub.js": ["canvasUrl(courseId)", "Open this course in Canvas"],
        }
        for name, needles in expect.items():
            for needle in needles:
                with self.subTest(file=name, needle=needle):
                    self.assertIn(needle, self.src[name])
            with self.subTest(file=name, check="no url from content"):
                self.assertNotRegex(self.src[name], r"canvasLink\([^)]*\b(it|r|row)\.(url|html_url)\b")

    def test_a_replaced_file_opens_the_new_one_when_known(self):
        docs = self.src["docs.js"]
        self.assertIn("it.state === 'replaced' && (it.new_id || it.new_file_id)", docs)

    def test_a_click_on_the_link_does_not_toggle_the_row(self):
        comp = self.src["components.js"]
        self.assertIn("if (e.target.closest('input, button, a, select, textarea, label')) return;", comp)


if __name__ == "__main__":
    unittest.main(verbosity=2)
