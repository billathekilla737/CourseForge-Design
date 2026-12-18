"""The theme: Match this computer, Light, or Dark, and Presenter view light.

Seen live in a demo: the app followed the browser into dark mode and dark was
hard to read on the room TV. There is no JavaScript or CSS engine here, so
these read the sources, as the other asset tests do:

- style.css's dark values apply when dark is forced, and under the media query
  only when light is not forced; forced light wins on a computer set to dark;
  the two copies of each dark block are identical; every dark token has a
  light value; color-scheme follows each state; printing is light.
- theme.js reads the stored choice and sets data-theme on <html> only.
- presenter.js forces light while presenting, gives it back after, and adds a
  Theme control with a name, the three choices, and an announcement.
"""
import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "courseforge" / "web"
STYLE = WEB / "style.css"
THEME_JS = WEB / "js" / "theme.js"
PRESENTER_JS = WEB / "js" / "presenter.js"
PRESENTER_CSS = WEB / "css" / "presenter.css"

MEDIA_DARK = "@media screen and (prefers-color-scheme:dark)"
MATCH_SEL = ':root:not([data-theme="light"])'
FORCED_SEL = ':root[data-theme="dark"]'


def read(path):
    return path.read_text(encoding="utf-8")


def strip_comments(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def rules(css):
    """(at-rule stack, selector, declarations) for every style rule."""
    css = strip_comments(css)
    out, stack, start = [], [], 0
    for i, ch in enumerate(css):
        if ch == "{":
            stack.append(" ".join(css[start:i].split()))
            start = i + 1
        elif ch == "}":
            prelude = stack.pop() if stack else ""
            body = css[start:i]
            if prelude and not prelude.startswith("@") and "{" not in body:
                media = tuple(p for p in stack if p.startswith("@"))
                out.append((media, prelude, body.strip()))
            start = i + 1
        elif ch == ";" and not stack:
            start = i + 1
    return out


def decls(body):
    """{property: value} for one rule body, whitespace normalised."""
    out = {}
    for part in body.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = " ".join(v.split())
    return out


def custom(body):
    return {k: v for k, v in decls(body).items() if k.startswith("--")}


class TheTokens(unittest.TestCase):
    def setUp(self):
        self.css = read(STYLE)
        self.rules = rules(self.css)

    def blocks(self, media, selector):
        return [b for m, s, b in self.rules if m == media and s == selector]

    def test_the_computer_decides_only_when_light_is_not_forced(self):
        for prelude in ("@media (prefers-color-scheme:dark)", MEDIA_DARK):
            for m, s, _ in self.rules:
                if prelude in m:
                    with self.subTest(selector=s):
                        self.assertIn('[data-theme="light"]', s,
                                      "a dark rule under the media query must step aside for forced light")
        matched = self.blocks((MEDIA_DARK,), MATCH_SEL)
        self.assertEqual(len(matched), 2, "palette and code colours, under the media query")
        self.assertIn("--bg", custom(matched[0]))

    def test_forced_dark_applies_without_the_media_query(self):
        forced = self.blocks(("@media screen",), FORCED_SEL)
        self.assertEqual(len(forced), 2, "palette and code colours, when dark is chosen")
        self.assertEqual(custom(forced[0])["--bg"], "#131416")

    def test_the_two_copies_of_each_dark_block_are_identical(self):
        matched = self.blocks((MEDIA_DARK,), MATCH_SEL)
        forced = self.blocks(("@media screen",), FORCED_SEL)
        for a, b in zip(matched, forced):
            with self.subTest(first=sorted(custom(a))[0]):
                self.assertEqual(decls(a), decls(b))

    def test_the_dark_badges_and_buttons_follow_both_switches(self):
        """The schedule badges and the filled buttons have dark rules of their
        own; each one under the media query has a forced-dark twin."""
        media_rules = {}
        forced_rules = {}
        for m, s, b in self.rules:
            if any("prefers-color-scheme:dark" in p for p in m):
                for sel in s.split(","):
                    tail = sel.replace(":where(" + MATCH_SEL + ")", "").replace(MATCH_SEL, "").strip()
                    if tail:
                        media_rules[tail] = decls(b)
            elif not any("print" in p for p in m):
                for sel in s.split(","):
                    sel = sel.strip()
                    for head in (":where(" + FORCED_SEL + ")", FORCED_SEL):
                        if sel.startswith(head) and sel != head:
                            forced_rules[sel[len(head):].strip()] = decls(b)
                            break
        self.assertIn(".kind-exam", media_rules)
        self.assertIn(".btn.primary", media_rules)
        for tail, d in media_rules.items():
            with self.subTest(rule=tail):
                self.assertIn(tail, forced_rules, "no forced-dark twin")
                self.assertEqual(forced_rules[tail], d)

    def test_forced_light_wins_on_a_computer_set_to_dark(self):
        """Forced light has no values of its own: every dark rule excludes it,
        so the base :root palette shows."""
        for m, s, _ in self.rules:
            if any("prefers-color-scheme:dark" in p for p in m):
                with self.subTest(selector=s):
                    for sel in s.split(","):
                        self.assertIn(':not([data-theme="light"])', sel)
        light = [b for m, s, b in self.rules if s == ':root[data-theme="light"]']
        self.assertEqual(len(light), 1)
        self.assertEqual(decls(light[0]).get("color-scheme"), "light")

    def test_every_dark_token_has_a_light_value(self):
        base = {}
        for m, s, b in self.rules:
            if s == ":root" and not m:
                base.update(custom(b))
        dark = {}
        for b in self.blocks((MEDIA_DARK,), MATCH_SEL) + self.blocks(("@media screen",), FORCED_SEL):
            dark.update(custom(b))
        self.assertGreater(len(dark), 20)
        self.assertEqual(sorted(set(dark) - set(base)), [], "a token defined only in dark")
        # And the other way: a colour token the dark palette forgot keeps its
        # light value on a dark page. These are the ones that are not colours
        # or are the same in both themes on purpose.
        same_in_both = {"--navy", "--gold", "--azure", "--grey", "--radius",
                        "--mono", "--sans", "--serif"}
        self.assertEqual(sorted(set(base) - set(dark) - same_in_both), [],
                         "a light token with no dark value")

    def test_color_scheme_is_set_for_each_state(self):
        base = [b for m, s, b in self.rules if s == ":root" and not m and "color-scheme" in b]
        self.assertEqual(decls(base[0])["color-scheme"], "light")
        for media, sel in (((MEDIA_DARK,), MATCH_SEL), (("@media screen",), FORCED_SEL)):
            palette = [b for b in self.blocks(media, sel) if "--bg" in b]
            with self.subTest(state=sel):
                self.assertEqual(decls(palette[0])["color-scheme"], "dark")

    def test_printing_is_light(self):
        """The dark values are screen only, and the print block still sets the
        light palette."""
        for m, s, b in self.rules:
            if "#131416" in b:
                with self.subTest(selector=s):
                    self.assertTrue(any(p.startswith("@media screen") for p in m))
        printed = [b for m, s, b in self.rules if m == ("@media print",) and s == ":root"]
        self.assertTrue(printed)
        self.assertEqual(custom(printed[0])["--bg"], "#fff")

    def test_the_gold_rule_is_still_written_down(self):
        self.assertIn("Gold is a rule, never a fill and never text on a light surface.", self.css)

    def test_no_other_style_sheet_follows_the_computer_on_its_own(self):
        for path in (WEB / "css").glob("*.css"):
            with self.subTest(file=path.name):
                self.assertNotIn("prefers-color-scheme", read(path))


class TheEarlyScript(unittest.TestCase):
    def setUp(self):
        self.src = read(THEME_JS)
        self.code = re.sub(r"/\*.*?\*/", "", self.src, flags=re.S)

    def test_it_reads_the_stored_choice(self):
        self.assertIn("const KEY = 'cf.theme'", self.src)
        self.assertIn("localStorage.getItem(key)", self.src)
        self.assertIn("let choice = clean(read(KEY))", self.src)
        self.assertIn("value === 'light' || value === 'dark' ? value : 'match'", self.src)

    def test_it_sets_the_attribute_on_html_at_once(self):
        self.assertIn("const root = document.documentElement", self.src)
        self.assertIn("root.setAttribute(ATTR, t)", self.src)
        self.assertIn("root.removeAttribute(ATTR)", self.src)
        self.assertIn("const ATTR = 'data-theme'", self.src)
        self.assertRegex(self.code, r"\n  apply\(\);\n", "applied when the file runs, not on load")
        self.assertNotIn("DOMContentLoaded", self.code)
        self.assertNotIn("addEventListener('load'", self.code)

    def test_it_touches_nothing_but_html(self):
        for word in ("document.body", "querySelector", "getElementById",
                     "createElement", "innerHTML", "document.write"):
            with self.subTest(word=word):
                self.assertNotIn(word, self.code)

    def test_a_reload_in_presenter_view_is_light_from_the_first_frame(self):
        self.assertIn("const PRESENTER_KEY = 'cf.presenterView'", self.src)
        self.assertIn("let forcedLight = read(PRESENTER_KEY) === '1'", self.src)
        self.assertIn("return forcedLight ? 'light' : choice", self.src)
        presenter = read(PRESENTER_JS)
        self.assertIn("const KEY = 'cf.presenterView'", presenter,
                      "the two files must agree on where presenter view is kept")
        self.assertIn("localStorage.setItem(KEY, on ? '1' : '0')", presenter)

    def test_it_offers_the_api_the_control_uses(self):
        self.assertIn("window.Studio.theme = {", self.src)
        self.assertIn("CHOICES: ['match', 'light', 'dark']", self.src)
        self.assertIn("localStorage.removeItem(KEY)", self.src, "match is the default, stored as nothing")


class PresenterViewAndTheControl(unittest.TestCase):
    def setUp(self):
        self.src = read(PRESENTER_JS)

    def test_presenter_view_forces_light_and_gives_it_back(self):
        start = self.src.index("function paint(on)")
        body = self.src[start:self.src.index("function setPresenting", start)]
        self.assertIn("t.forceLight(on)", body, "on: light; off: the designer's choice")
        self.assertIn("paint(stored())", self.src, "applied again on load")

    def test_the_button_says_so(self):
        self.assertIn("Always the light theme while it is on, because it is for shared screens.", self.src)
        self.assertIn("and your own theme again.", self.src)
        self.assertIn("Your own theme is back.", self.src)

    def test_the_control_is_a_labelled_select_with_three_choices(self):
        self.assertIn("document.createElement('label')", self.src)
        self.assertIn("document.createElement('select')", self.src)
        self.assertIn("createTextNode('Theme ')", self.src, "its accessible name")
        self.assertIn("themePick.appendChild(themeSel)", self.src, "the select sits inside its label")
        self.assertIn("match: 'Match this computer', light: 'Light', dark: 'Dark'", self.src)
        self.assertIn("themeSel.value = t.choice", self.src, "the current choice is the selected one")

    def test_changing_it_applies_at_once_and_says_so(self):
        self.assertIn("themeSel.addEventListener('change', () => setTheme(themeSel.value))", self.src)
        self.assertIn("light: 'Light theme on'", self.src)
        self.assertIn("dark: 'Dark theme on'", self.src)
        self.assertIn("announce(THEME_SAID[now])", self.src)

    def test_no_pictogram(self):
        code = re.sub(r"/\*.*?\*/", "", self.src, flags=re.S).lower()
        for word in ("<svg", "\u2600", "\u263e", "\U0001f319", "sun", "moon"):
            with self.subTest(word=word):
                self.assertNotIn(word, code)

    def test_the_control_uses_tokens_only(self):
        """It wears existing header classes, whose colours are tokens that
        pass on navy in both themes, and presenter.css adds no colour."""
        self.assertIn("'modelPick themePick'", self.src)
        self.assertIn("themeSel.className = 'termSel'", self.src)
        style = read(STYLE)
        for cls in (".modelPick{", ".termSel{"):
            start = style.index(cls)
            rule = style[start:style.index("}", start)]
            with self.subTest(rule=cls):
                self.assertNotRegex(rule, r"#[0-9a-fA-F]{3,8}\b")

    def test_it_is_set_aside_while_presenting(self):
        self.assertIn("body.presenting #themePick,", read(PRESENTER_CSS))



class PaperIsAlwaysLight(unittest.TestCase):
    """A preview of a course page is white in either theme. What is drawn on it
    must read the light palette, or the dark theme's pale links and dark table
    backgrounds land on white paper and cannot be read."""

    CSS = (Path(__file__).resolve().parents[1] / "courseforge" / "web" / "style.css").read_text(encoding="utf-8")

    def test_paper_carries_the_light_palette_whatever_the_theme(self):
        import re
        base = self.CSS[self.CSS.index(":root{"):]
        base = base[:base.index("}")]
        paper = re.search(r"\.paperFrame\{color-scheme:light;([^}]*)\}", self.CSS)
        self.assertIsNotNone(paper)
        want = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{3,8})", base))
        got = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{3,8})", paper.group(1)))
        for token in ("--panel", "--ink", "--muted", "--line", "--rule", "--ai", "--edit", "--bg",
                      "--accent", "--warn", "--danger"):
            self.assertIn(token, got, token)
        for token, value in got.items():
            self.assertEqual(value.lower(), want[token].lower(), token)      # the same values as light


if __name__ == "__main__":
    unittest.main(verbosity=2)
