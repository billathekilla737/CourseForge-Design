"""Fixes only: the accessibility repairs, without the college look.

Several designers asked for this for faculty who already have their own page
design. What "fixes only" may change is still an open question at the
college, so this is deliberately conservative and every change is named:

Repairs it MAKES (each one either leaves the page looking the same to a
sighted reader or changes it as little as a fix can):

  * table header cells: an existing <th> gets scope="col"/"row"; a table whose
    first row is obviously a header (inside <thead>, or every cell wholly bold
    with no link or picture in the row) gets that row turned into <th
    scope="col">, with the left alignment and weight the cells had before
  * an empty link (href, no words, no picture, nothing that could draw an
    icon) is removed
  * an empty heading (no words, no id, nothing that draws a line) is removed
  * a heading level that skips (h2 then h4) is corrected, and the old size is
    carried inline so it looks the same
  * <font> becomes a <span> with the same colour, size and face inline;
    <center> becomes a <div style="text-align: center"> (not when it holds a
    table or a sized block, which text-align would not centre)
  * a text colour that fails 4.5:1 against its own background is moved to the
    nearest shade of the SAME hue that passes (never to a school colour)

Things it only REPORTS, because they change the look or need a person:
bold paragraphs standing in for headings (the "Bold used as structure"
report has per-item choices), pictures with no description (a separate
workflow; images are never altered), a page with no headings, two page
titles, and any of the repairs above that could not be made safely.

It never wraps the page in the template, adds a hero, footer, card or
callout, changes fonts, sizes, spacing or layout, or recolours anything that
already passes. `verify_fixes` checks that on every page, on top of the same
text / links / images gate the looks use.
"""
from __future__ import annotations

import colorsys
import functools
import html as _html
import re
from collections import Counter

from . import restyle

LOOK = "fixes"
LABEL = "Fixes only"
# The two lines the look card shows: what it does, and what it does not.
DOES = ("Repairs accessibility problems and keeps the page's own design: "
        "header rows, empty links and headings, skipped heading levels, old "
        "<font> and <center> tags, and text too faint to read.")
DOES_NOT = ("Adds no template, hero, cards or fonts and recolours nothing that "
            "already passes. Pictures, bold used as headings and missing "
            "headings are listed for you, not changed.")

# Quiz descriptions and quiz questions are the "quiz and test" kinds. A New
# Quizzes assignment is flagged `test` when it is listed or fetched.
TEST_KINDS = ("quiz", "question")
NEED = 4.5                     # the same bar locate.py and the Review use

# Browser default heading sizes, in em of the parent. A corrected heading
# carries its OLD level's size inline so its look does not change. Canvas's
# own stylesheet may scale headings differently; if it does, this table is the
# one place to adjust.
HEADING_EM = {1: "2em", 2: "1.5em", 3: "1.17em", 4: "1em", 5: "0.83em", 6: "0.67em"}
FONT_SIZES = {1: "x-small", 2: "small", 3: "medium", 4: "large", 5: "x-large",
              6: "xx-large", 7: "xxx-large"}

VOID = {"br", "hr", "img", "input", "meta", "link", "wbr", "area", "base", "col",
        "embed", "source", "track", "param"}
TOKEN = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9]*)\b([^>]*)>")
ATTR = re.compile(r"""([a-zA-Z_:][-a-zA-Z0-9_:.]*)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'>]+))?""")
STYLE = re.compile(r"""\bstyle\s*=\s*("([^"]*)"|'([^']*)')""", re.I)
HEX = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")
COLOR_DECL = re.compile(r"(?:^|;)\s*color\s*:\s*([^;]+)", re.I)
BG_DECL = re.compile(r"(?:^|;)\s*background(?:-color)?\s*:\s*([^;]+)", re.I)
# Inner markup that draws nothing: whitespace, non-breaking spaces, line
# breaks and attribute-less inline tags. Anything else might be an icon.
NOTHING = re.compile(r"^(?:\s|&nbsp;|&#160;|&#xa0;|<br\s*/?>|</?(?:span|strong|b|em|i|u|font)\s*>)*$",
                     re.I)


# ------------------------------------------------------------ small helpers

def attrs_of(open_tag: str) -> dict:
    """Attributes of an opening tag: lower-cased names, values unquoted and
    unescaped (so writing one back escapes it exactly once)."""
    m = re.match(r"<\s*[a-zA-Z][a-zA-Z0-9]*", open_tag)
    rest = open_tag[m.end():] if m else open_tag
    rest = rest.rstrip(">").rstrip("/")
    out = {}
    for name, val in ATTR.findall(rest):
        if val[:1] in ("'", '"'):
            val = val[1:-1]
        out[name.lower()] = _html.unescape(val)
    return out


def style_of(open_tag: str) -> str:
    """The style attribute's text, unescaped (&quot;Lato&quot; reads "Lato")."""
    m = STYLE.search(open_tag)
    if not m:
        return ""
    return _html.unescape(m.group(2) if m.group(2) is not None else m.group(3) or "")


def with_style(open_tag: str, style: str) -> str:
    """The opening tag with its style attribute set to `style`, escaped on the
    way out, so a quoted font name cannot end the attribute early."""
    style = _html.escape(style.strip().strip(";").strip(), quote=True)
    m = STYLE.search(open_tag)
    if m:
        return open_tag[:m.start()] + 'style="%s"' % style + open_tag[m.end():]
    if open_tag.endswith("/>"):
        return open_tag[:-2].rstrip() + ' style="%s" />' % style
    return open_tag[:-1] + ' style="%s">' % style


def add_decl(open_tag: str, prop: str, value: str) -> str:
    style = style_of(open_tag).strip().rstrip(";")
    return with_style(open_tag, (style + "; " if style else "") + "%s: %s" % (prop, value))


def has_prop(style: str, prop: str) -> bool:
    return bool(re.search(r"(?:^|;)\s*%s\s*:" % re.escape(prop), style or "", re.I))


def _expand(hexcolor: str) -> str:
    h = hexcolor.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return "#" + h.lower()


def _rgb(hexcolor: str):
    h = _expand(hexcolor)[1:]
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(c * 255)))) for c in rgb)


def ratio(fg: str, bg: str) -> float:
    from . import contrast
    return contrast.ratio(_expand(fg), _expand(bg))


@functools.lru_cache(maxsize=4096)
def nearest_passing(fg: str, bg: str, need: float = NEED):
    """The shade of `fg`'s own hue, lightened or darkened as little as
    possible, that reads at `need`:1 on `bg`. (None, 0) if no shade does.

    Luminance moves one way with lightness, so each direction is a bisection
    (cached per colour pair: a course repeats the same few greys)."""
    h, l, s = colorsys.rgb_to_hls(*_rgb(fg))
    best = None
    for direction, end in ((-1, 0.0), (1, 1.0)):
        if ratio(_hex(colorsys.hls_to_rgb(h, end, s)), bg) < need:
            continue                                   # not even the far end passes
        lo, hi = l, end                                # lo fails, hi passes
        for _ in range(24):
            mid = (lo + hi) / 2
            if ratio(_hex(colorsys.hls_to_rgb(h, mid, s)), bg) >= need:
                hi = mid
            else:
                lo = mid
        cand = _hex(colorsys.hls_to_rgb(h, hi, s))
        if ratio(cand, bg) < need:                     # rounding: one nudge further
            cand = _hex(colorsys.hls_to_rgb(h, min(1.0, max(0.0, hi + direction * 0.004)), s))
        if ratio(cand, bg) >= need and (best is None or abs(hi - l) < best[0]):
            best = (abs(hi - l), cand, direction)
    return (best[1], best[2]) if best else (None, 0)


def colour_name(hexcolor: str) -> str:
    """A plain word for a colour: 'faint grey', 'dark blue'."""
    h, l, s = colorsys.rgb_to_hls(*_rgb(hexcolor))
    if l >= 0.97:
        return "white"
    if l <= 0.04:
        return "black"
    if s < 0.15:
        base = "grey"
    else:
        deg = h * 360
        base = "red"
        for edge, word in ((15, "red"), (40, "orange"), (65, "yellow"), (170, "green"),
                           (200, "teal"), (255, "blue"), (290, "purple"), (335, "pink"),
                           (361, "red")):
            if deg < edge:
                base = word
                break
    if l > 0.75:
        return "faint " + base
    if l > 0.6:
        return "light " + base
    if l < 0.25:
        return "dark " + base
    return base


def _plural(n: int, one: str, many: str | None = None) -> str:
    return "%d %s" % (n, one if n == 1 else (many or one + "s"))


def is_test(item: dict) -> bool:
    """A quiz or test, for the "Leave quizzes and tests out" toggle. An
    assignment whose kind could not be checked counts as one (`test_unknown`):
    leaving one out by mistake is safer than letting a test through."""
    return (str(item.get("kind") or "").lower() in TEST_KINDS or bool(item.get("test"))
            or bool(item.get("test_unknown")))


# Reader-facing attributes: a change to any of these changes what a screen
# reader announces, so the gate allows none that Fixes only did not report.
READER_ATTR = re.compile(r"^(?:aria-[\w-]+|title|hidden|role|alt|lang|tabindex)$", re.I)


# ----------------------------------------------------------------- walking

class El:
    __slots__ = ("tag", "start", "open_end", "close_start", "end", "parent", "idx")

    def __init__(self, idx, tag, start, open_end, parent):
        self.idx, self.tag, self.start, self.open_end = idx, tag, start, open_end
        self.close_start = self.end = open_end
        self.parent = parent


def elements(h: str) -> list[El]:
    """Every element with its span, nesting-aware and forgiving of stray
    closers. Void elements end where they open."""
    els: list[El] = []
    stack: list[El] = []
    for m in TOKEN.finditer(h):
        closing, tag = m.group(1), m.group(2).lower()
        if closing:
            if any(e.tag == tag for e in stack):
                while stack:
                    e = stack.pop()
                    e.close_start, e.end = m.start(), m.end()
                    if e.tag == tag:
                        break
            continue
        el = El(len(els), tag, m.start(), m.end(), stack[-1].idx if stack else None)
        els.append(el)
        if tag not in VOID and not m.group(0).endswith("/>"):
            stack.append(el)
    for e in stack:                       # unclosed: run to the end
        e.close_start = e.end = len(h)
    return els


def _words(fragment: str) -> str:
    return restyle.visible_text(fragment)


# Comments, scripts, styles and preformatted code are never repaired: they are
# swapped for placeholders before any repair looks at the page and put back
# after, so "<!-- <h5>old</h5> -->" is not "Corrected 1 heading".
_MASK = re.compile(r"<!--.*?-->|<(script|style|pre|code|textarea)\b.*?</\1\s*>", re.I | re.S)
_TOKEN_RX = re.compile("\ue000(\\d+)\ue001")


def _mask(h: str):
    saved = []

    def keep(m):
        saved.append(m.group(0))
        return "\ue000%d\ue001" % (len(saved) - 1)
    return _MASK.sub(keep, h), saved


def _unmask(h: str, saved: list) -> str:
    return _TOKEN_RX.sub(lambda m: saved[int(m.group(1))], h)


_SPACE_BEFORE = re.compile(r"(?:>|\s|&nbsp;|&#160;|&#xa0;)$", re.I)
_SPACE_AFTER = re.compile(r"^(?:<|\s|&nbsp;|&#160;|&#xa0;|$)", re.I)


def _joins_words(h: str, start: int, end: int) -> bool:
    """Would cutting h[start:end] out run two words together? Looked at
    locally: only the characters either side matter."""
    if start == 0 or end >= len(h):
        return False
    return not (_SPACE_BEFORE.search(h[max(0, start - 8):start])
                or _SPACE_AFTER.match(h[end:end + 8]))


# ------------------------------------------------------------- the repairs

def _deprecated(h: str, made: Counter, kept: list) -> str:
    """<font> -> <span style>, <center> -> <div style="text-align: center">."""
    def font(m):
        a = attrs_of(m.group(0))
        decls = []
        col = (a.get("color") or "").strip()
        if re.match(r"^[0-9a-fA-F]{6}$|^[0-9a-fA-F]{3}$", col):
            col = "#" + col
        if col and re.match(r"^#[0-9a-fA-F]{3,6}$|^[a-zA-Z]{3,20}$", col):
            decls.append("color: " + col)
        size = (a.get("size") or "").strip()
        if re.match(r"^[+-]?\d$", size):
            n = 3 + int(size) if size[0] in "+-" else int(size)
            decls.append("font-size: " + FONT_SIZES[max(1, min(7, n))])
        face = (a.get("face") or "").strip()
        if face and re.match(r"^[\w\s,'\-]+$", face):
            decls.append("font-family: " + face)
        old = style_of(m.group(0)).strip().strip(";")
        if old:
            decls.append(old)            # an inline style outranked the font attributes
        others = "".join(' %s="%s"' % (k, _html.escape(v, quote=True))
                         for k, v in a.items() if k not in ("color", "size", "face", "style"))
        made["font"] += 1
        style = ' style="%s"' % _html.escape("; ".join(decls), quote=True) if decls else ""
        return "<span%s%s>" % (others, style)
    h = re.sub(r"<font\b[^>]*>", font, h, flags=re.I)
    h = re.sub(r"</font\s*>", "</span>", h, flags=re.I)

    # <center>, innermost first: each pass converts every innermost pair it
    # can, and stops when a pass changes nothing (no cap to run out).
    pat = re.compile(r"<center\b([^>]*)>((?:(?!<center\b).)*?)</center\s*>", re.I | re.S)
    sized = re.compile(r"<table\b|<(?:div|p|blockquote|ul|ol|section|figure)\b[^>]*\bwidth\b", re.I)
    while True:
        hits = [m for m in pat.finditer(h) if not sized.search(m.group(2))]
        if not hits:
            break
        for m in reversed(hits):
            open_tag = with_style("<div%s>" % m.group(1),
                                  ("text-align: center; " + style_of("<x%s>" % m.group(1))).strip())
            h = h[:m.start()] + open_tag + m.group(2) + "</div>" + h[m.end():]
            made["center"] += 1
    left = len(re.findall(r"<center\b", h, re.I))
    if left:
        kept.append({"text": "%s left as they are" % _plural(left, "<center> tag"),
                     "why": "Each holds a table or a box with a width (or another <center> "
                            "that does). Inline centring would not centre those, so changing "
                            "it would move them on the page."})
    return h


_LINK = re.compile(r"<a\b([^>]*)>(.*?)</a\s*>", re.I | re.S)
_LINK_OK_ATTR = re.compile(r"^(href|target|rel|data-[\w-]+)$", re.I)
_BOX = re.compile(r"background|border|padding|width|height|display|content", re.I)


def _empty_links(h: str, made: Counter, kept: list) -> str:
    keep_reasons = Counter()
    for m in reversed(list(_LINK.finditer(h))):
        a = attrs_of("<a%s>" % m.group(1))
        inner = m.group(2)
        if "href" not in a or not NOTHING.match(inner):
            continue
        if "title" in a:
            keep_reasons["it has a title, which is its name for a screen reader"] += 1
            continue
        if any(not _LINK_OK_ATTR.match(k) for k in a if k != "style") or \
                _BOX.search(a.get("style", "")):
            keep_reasons["it has a label, class or box that may show an icon"] += 1
            continue
        if _joins_words(h, m.start(), m.end()):
            keep_reasons["it sits between two words, and removing it would join them"] += 1
            continue
        h = h[:m.start()] + h[m.end():]
        made["empty_link"] += 1
    for why, n in keep_reasons.items():
        kept.append({"text": "%s kept" % _plural(n, "empty link"),
                     "why": "Not removed because %s. Fix it by hand in Canvas." % why})
    return h


_HEAD = re.compile(r"<h([1-6])\b([^>]*)>(.*?)</h\1\s*>", re.I | re.S)


def _empty_headings(h: str, made: Counter, kept: list) -> str:
    n_kept = 0
    for m in reversed(list(_HEAD.finditer(h))):
        if not NOTHING.match(m.group(3)):
            continue
        a = attrs_of("<h%s%s>" % (m.group(1), m.group(2)))
        if "id" in a or "name" in a or any(READER_ATTR.match(k) for k in a) or \
                re.search(r"background|border|height|padding", a.get("style", ""), re.I) or \
                _joins_words(h, m.start(), m.end()):
            n_kept += 1
            continue
        h = h[:m.start()] + h[m.end():]
        made["empty_heading"] += 1
    if n_kept:
        kept.append({"text": "%s kept" % _plural(n_kept, "empty heading"),
                     "why": "It carries an id or a label, or draws a line on the page, so "
                            "removing it would change the page. Fix it by hand."})
    return h


def _heading_levels(h: str, made: Counter) -> str:
    """Close every skip (h2 then h4 becomes h2 then h3), keeping the size."""
    tokens = list(re.finditer(r"<(/?)h([1-6])\b([^>]*)>", h, re.I))
    opens, stack_tags, new_level = [], [], {}
    pairs = {}
    for i, t in enumerate(tokens):
        if not t.group(1):
            opens.append(i)
            stack_tags.append(i)
        elif stack_tags:
            j = stack_tags.pop()
            pairs[i] = j
    stack: list[tuple[int, int]] = []          # (old level, new level)
    for i in opens:
        lvl = int(tokens[i].group(2))
        while stack and stack[-1][0] >= lvl:
            stack.pop()
        if stack:
            new = min(lvl, stack[-1][1] + 1)
        else:
            new = lvl if lvl <= 3 else 3        # a page's first heading may be h2 or h3
        new_level[i] = new
        stack.append((lvl, new))
    changed = {i for i in opens if new_level[i] != int(tokens[i].group(2))}
    if not changed:
        return h
    out, pos = [], 0
    for i, t in enumerate(tokens):
        out.append(h[pos:t.start()])
        pos = t.end()
        if not t.group(1) and i in changed:
            old = int(t.group(2))
            tag = "<h%d%s>" % (new_level[i], t.group(3))
            if not has_prop(style_of(tag), "font-size"):
                tag = add_decl(tag, "font-size", HEADING_EM[old])
            out.append(tag)
            made["heading_level"] += 1
        elif t.group(1) and pairs.get(i) in changed:
            out.append("</h%d>" % new_level[pairs[i]])
        else:
            out.append(t.group(0))
    out.append(h[pos:])
    return "".join(out)


_TABLE = re.compile(r"<table\b[^>]*>(?:(?!<table\b).)*?</table\s*>", re.I | re.S)
_ROW = re.compile(r"<tr\b([^>]*)>(.*?)</tr\s*>", re.I | re.S)
_CELL = re.compile(r"<(td|th)\b([^>]*)>(.*?)</\1\s*>", re.I | re.S)
_WHOLLY_BOLD = re.compile(r"^\s*(?:<p\b[^>]*>\s*)?<(strong|b)\b[^>]*>(.*)</\1\s*>\s*(?:</p\s*>\s*)?$",
                          re.I | re.S)
_NUMERIC = re.compile(r"^[\s$\u20ac\u00a3\u00a5%#.,:()+\-\u2013\d]+$")


def _cell_is_bold(open_attrs: str, inner: str) -> bool:
    st = style_of("<td%s>" % open_attrs)
    if re.search(r"font-weight\s*:\s*(bold|[6-9]00)", st, re.I):
        return True
    return bool(_WHOLLY_BOLD.match(inner))


def _alignment(open_attrs: str) -> str | None:
    """The text alignment an element sets: its style or its align attribute."""
    st = style_of("<x%s>" % open_attrs)
    m = re.search(r"(?:^|;)\s*text-align\s*:\s*([a-z-]+)", st, re.I)
    if m:
        return m.group(1).lower()
    a = attrs_of("<x%s>" % open_attrs).get("align")
    return a.lower() if a and a.lower() in ("left", "right", "center", "justify") else None


def _fix_table(t: str, made: Counter) -> tuple[str, int, int]:
    """(table, unresolved th count, 1 if it may have a header row a person should mark)."""
    rows = list(_ROW.finditer(t))
    if not rows:
        return t, 0, 0
    thead_end = None
    th_m = re.search(r"</thead\s*>", t, re.I)
    if th_m:
        thead_end = th_m.start()
    unresolved = 0
    if re.search(r"<th\b", t, re.I):
        out, pos = [], 0
        for ri, r in enumerate(rows):
            cells = list(_CELL.finditer(r.group(0)))
            all_th = bool(cells) and all(c.group(1).lower() == "th" for c in cells)
            in_head = (thead_end is not None and r.start() < thead_end) or (ri == 0 and all_th)
            for ci, c in enumerate(cells):
                if c.group(1).lower() != "th" or "scope" in attrs_of("<th%s>" % c.group(2)):
                    continue
                scope = "col" if in_head else ("row" if ci == 0 else None)
                if not scope:
                    unresolved += 1
                    continue
                at = r.start() + c.start()
                out.append(t[pos:at])
                out.append("<th%s scope=\"%s\">" % (c.group(2).rstrip().rstrip("/"), scope))
                pos = at + len("<th%s>" % c.group(2))
                made["scope"] += 1
        out.append(t[pos:])
        return "".join(out), unresolved, 0
    first = rows[0]
    cells = list(_CELL.finditer(first.group(0)))
    in_thead = thead_end is not None and first.start() < thead_end
    if not cells:
        return t, 0, 0
    worded = [c for c in cells if _words(c.group(3))]
    if not in_thead:
        if len(rows) < 2 or len(cells) < 2:
            return t, 0, 0
        if re.search(r"<a\b|<img\b", first.group(2), re.I):
            return t, 0, 0                         # a row of links is a layout, not a header
        if not worded or not all(_cell_is_bold(c.group(2), c.group(3)) for c in worded):
            return t, 0, 0
        # Bold alone is not enough. The rows below must not be bold too (a
        # bold "Total $50" row above "Tax $5" is data), and a header names
        # things: a row of numbers or prices is not one.
        below_bold = any(all(_cell_is_bold(c.group(2), c.group(3))
                             for c in _CELL.finditer(r.group(0)) if _words(c.group(3)))
                         and any(_words(c.group(3)) for c in _CELL.finditer(r.group(0)))
                         for r in rows[1:])
        numeric = any(_NUMERIC.match(_words(c.group(3))) for c in worded)
        if below_bold or numeric:
            return t, 0, 1
    table_open = re.match(r"<table\b([^>]*)>", t, re.I).group(1)
    inherited = _alignment(first.group(1)) or _alignment(table_open) or "left"
    row = first.group(0)
    new_row, pos = [], 0
    for c in cells:
        new_row.append(row[pos:c.start()])
        if not _words(c.group(3)) and not re.search(r"<img\b", c.group(3), re.I):
            new_row.append(c.group(0))             # an empty corner stays a data cell
            pos = c.end()
            continue
        open_tag = "<th%s>" % c.group(2)
        st = style_of(open_tag)
        if not has_prop(st, "text-align") and "align" not in attrs_of(open_tag):
            open_tag = add_decl(open_tag, "text-align", inherited)
        if not _cell_is_bold(c.group(2), c.group(3)) and not has_prop(st, "font-weight"):
            open_tag = add_decl(open_tag, "font-weight", "normal")
        open_tag = open_tag[:-1] + ' scope="col">'
        new_row.append(open_tag + c.group(3) + "</th>")
        pos = c.end()
    new_row.append(row[pos:])
    made["header_row"] += 1
    return t[:first.start()] + "".join(new_row) + t[first.end():], 0, 0


def _tables(h: str, made: Counter, kept: list) -> str:
    unresolved = maybe = 0
    out, pos = [], 0
    for m in _TABLE.finditer(h):
        new, u, q = _fix_table(m.group(0), made)
        unresolved += u
        maybe += q
        out.append(h[pos:m.start()])
        out.append(new)
        pos = m.end()
    out.append(h[pos:])
    if unresolved:
        kept.append({"text": "%s in the middle of a row" % _plural(unresolved, "header cell"),
                     "why": "Whether it heads its row or its column is the author's call."})
    if maybe:
        kept.append({"text": "%s whose bold first row may or may not be a header"
                     % _plural(maybe, "table"),
                     "why": "The rows below are bold too, or the first row holds numbers or "
                            "prices, so it could be data. Mark the header cells in Canvas if "
                            "it is a header."})
    return "".join(out)


class _C:
    __slots__ = ("tag", "start", "open_end", "fg", "bg", "own_fg", "sets", "own_text")


def _colour_walk(h: str) -> list:
    """Each element's colour pair and the text drawn in it (the same reading
    as locate.py: text inside a descendant that sets its own colour or
    background belongs to that descendant). The last declaration wins;
    named, rgb() and hsl() colours are read; a background picture, gradient
    or unreadable value makes the background unknown (bg None)."""
    from . import contrast
    out, stack, pos = [], [], 0

    def share(chunk):
        for el in reversed(stack):
            el.own_text.append(chunk)
            if el.sets:
                break
    for m in TOKEN.finditer(h):
        if m.start() > pos and stack:
            share(h[pos:m.start()])
        pos = m.end()
        closing, tag = m.group(1), m.group(2).lower()
        if closing:
            if any(e.tag == tag for e in stack):
                while stack:
                    if stack.pop().tag == tag:
                        break
            continue
        parent = stack[-1] if stack else None
        el = _C()
        el.tag, el.start, el.open_end, el.own_text = tag, m.start(), m.end(), []
        pfg, pbg = (parent.fg, parent.bg) if parent else (None, "#ffffff")
        el.fg, el.bg, el.own_fg, el.sets = contrast.resolve(style_of(m.group(0)), pfg, pbg)
        out.append(el)
        if tag not in VOID and not m.group(0).endswith("/>"):
            stack.append(el)
    if pos < len(h) and stack:
        share(h[pos:])
    return out


def _contrast(h: str, made: list, kept: list) -> str:
    """Move failing text colours to the nearest passing shade of their hue.

    Only an element that sets a colour or background of its own, and has text
    drawn in that pair, is looked at. Text over a background that cannot be
    read (a picture, a gradient) is never recoloured: it is listed instead.
    Every change is measured again against the real background, and one that
    would not raise the contrast is refused."""
    unfixable = unknown = 0
    for _round in range(8):
        edits = []
        for el in _colour_walk(h):
            if not el.sets or not restyle.visible_text("".join(el.own_text)):
                continue
            if el.bg is None:
                if _round == 0 and el.own_fg:
                    unknown += 1
                continue
            if not el.fg or ratio(el.fg, el.bg) >= NEED:
                continue
            new, direction = nearest_passing(el.fg, el.bg)
            if not new or ratio(new, el.bg) < NEED or ratio(new, el.bg) <= ratio(el.fg, el.bg):
                if _round == 0:
                    unfixable += 1
                continue
            edits.append((el, new, direction))
        if not edits:
            break
        for el, new, direction in sorted(edits, key=lambda e: -e[0].start):
            tag = h[el.start:el.open_end]
            st = style_of(tag)
            if el.own_fg:
                # every colour declaration goes; the passing one is written last
                st = re.sub(r"(?:^|;)\s*color\s*:[^;]*", "", st, flags=re.I).strip().strip(";")
            tag2 = with_style(tag, (st + "; " if st.strip() else "") + "color: " + new)
            h = h[:el.start] + tag2 + h[el.open_end:]
            made.append((el.fg, new, direction))
    if unfixable:
        kept.append({"text": "%s on a middle-tone background" % _plural(unfixable, "faint text colour"),
                     "why": "No shade of the same colour reads at 4.5:1 on that background, so "
                            "the colour needs a person to choose it."})
    if unknown:
        kept.append({"text": "%s over a picture or gradient" % _plural(unknown, "text colour"),
                     "why": "The background is a picture, a gradient or a colour this tool cannot "
                            "read, so it cannot measure the contrast. Check it by eye."})
    return h


# ---------------------------------------------------------------- the pass

def repair(h: str) -> tuple[str, list[str], list[dict]]:
    """(new html, the fixes made in plain words, the things kept and why).

    The new html equals the input when there was nothing to fix."""
    made: Counter = Counter()
    kept: list[dict] = []
    colours: list = []
    out, saved = _mask(h or "")
    out = _deprecated(out, made, kept)
    out = _empty_links(out, made, kept)
    out = _empty_headings(out, made, kept)
    out = _heading_levels(out, made)
    out = _tables(out, made, kept)
    out = _contrast(out, colours, kept)
    out = _unmask(out, saved)
    lines = describe(made, colours)
    return (out if lines else (h or "")), lines, kept


def describe(made: Counter, colours: list) -> list[str]:
    lines = []
    if made["header_row"]:
        lines.append("Made the first row of %s a header row" % _plural(made["header_row"], "table"))
    if made["scope"]:
        lines.append("Marked %s as heading %s row or column"
                     % (_plural(made["scope"], "header cell"), "its" if made["scope"] == 1 else "their"))
    if made["heading_level"]:
        lines.append("Corrected %s that skipped a level, keeping the same size on screen"
                     % _plural(made["heading_level"], "heading"))
    if made["empty_heading"]:
        lines.append("Removed %s with no words" % _plural(made["empty_heading"], "empty heading"))
    if made["empty_link"]:
        lines.append("Removed %s (no words and no picture, so a screen reader says only \"link\")"
                     % _plural(made["empty_link"], "empty link"))
    if made["font"]:
        lines.append("Replaced %s with the same colour, size and font written inline"
                     % _plural(made["font"], "old <font> tag"))
    if made["center"]:
        lines.append("Replaced %s with inline centring that looks the same"
                     % _plural(made["center"], "old <center> tag"))
    groups = Counter()
    for old, new, direction in colours:
        groups[(colour_name(old), "darker" if direction < 0 else "lighter",
                colour_name(new).split()[-1])] += 1
    for (old_name, way, new_name), n in sorted(groups.items()):
        lines.append("Changed %s to a %s %s so %s at 4.5:1 or better"
                     % (_plural(n, old_name + " text colour"), way, new_name,
                        "it reads" if n == 1 else "they read"))
    return lines


# --------------------------------------------------------- what is left

WHY = (
    ("Picture with no description",
     "Pictures are never changed here. Descriptions are written in the alt text "
     "workflow by someone who can see what the picture is for."),
    ("Picture described by its file name",
     "Pictures are never changed here. Write a real description in the alt text workflow."),
    ("Picture description too long",
     "Pictures are never changed here. Shorten it in the alt text workflow."),
    ("Empty heading",
     "It carries an id or draws a line, so removing it would change the page."),
    ("This page has",
     "Which one is the real title is the author's call, and changing one changes how it looks."),
    ("No headings",
     "Adding a heading adds words and changes the look. Add headings in Canvas, or use a look."),
    ("Skipped heading level",
     "It could not be corrected without changing what the page says."),
    ("Table with no header cells",
     "Its first row does not look like a header. If the table only lays things out "
     "(a grid of buttons, say) it needs none; otherwise mark the header cells in Canvas."),
    ("Empty link",
     "It may show an icon, carry a label for screen readers, or sit between two words. "
     "Fix it by hand in Canvas."),
    ("Low contrast text",
     "Its background is a picture or a middle tone where no shade of the same colour "
     "passes, so the colour needs a person to choose it."),
    ("Script element", "Canvas removes scripts when the page is saved."),
    ("Inline event handler", "Canvas removes these when the page is saved."),
    ("javascript: link", "Canvas removes these when the page is saved."),
)
BOLD_WHY = ("Turning them into headings changes how the page looks, so it is a choice: "
            "open \"Bold used as structure\" above for a per-item choice.")


def explain(findings: list[dict], raw: str) -> list[dict]:
    """The issues left on a page, each with why Fixes only left it.

    `findings` are locate.findings() on that page, so each keeps its id and
    where, and the Review can mark its place."""
    out = []
    for f in findings or []:
        why = next((w for prefix, w in WHY if f.get("text", "").startswith(prefix)),
                   "Left for a person to decide.")
        out.append(dict(f, why=why))
    from . import bold_structure
    short = [r for r in bold_structure.report_body(raw or "")
             if r["cls"] in ("label", "unclassified")]
    if short:
        out.append({"id": "bold", "text": "%s standing in for headings"
                    % _plural(len(short), "bold paragraph"),
                    "where": "page", "count": 0, "note": "see the Bold used as structure report",
                    "why": BOLD_WHY, "bold": True})
    return out


def left_on(raw: str, base_url: str = "") -> list[dict]:
    """explain() for a page, with its own locate pass."""
    from .. import htmlclean
    from . import locate
    finds, _ = locate.findings(raw or "", htmlclean.clean(raw or "", base_url))
    return explain(finds, raw)


# ---------------------------------------------------------------- the gate

FINGERPRINTS = (
    ("max-width: 980px wrapper", re.compile(r"max-width\s*:\s*980px", re.I)),
    ("template border", re.compile(r"border-top\s*:\s*[45]px\s+solid", re.I)),
    ("background fill", re.compile(r"background(?:-color)?\s*:", re.I)),
    ("border", re.compile(r"(?<![-\w])border(?:-[a-z]+)?\s*:", re.I)),
    ("padding", re.compile(r"(?<![-\w])padding(?:-[a-z]+)?\s*:", re.I)),
    ("margin", re.compile(r"(?<![-\w])margin(?:-[a-z]+)?\s*:", re.I)),
    ("box shadow or radius", re.compile(r"box-shadow\s*:|border-radius\s*:", re.I)),
    ("layout", re.compile(r"(?<![-\w])(?:display|float|position|flex|grid)(?:-[a-z]+)?\s*:", re.I)),
)
_ANY_HEAD = re.compile(r"<h([1-6])\b[^>]*>(.*?)</h\1\s*>", re.I | re.S)


def _head_words(h: str) -> list[str]:
    out = []
    for _lvl, inner in _ANY_HEAD.findall(h or ""):
        w = restyle.visible_text(inner)
        if w:
            out.append(w)
    return out


def _empty_link_hrefs(h: str) -> Counter:
    out = Counter()
    for m in _LINK.finditer(h or ""):
        inner = m.group(2)
        if restyle.visible_text(inner) or re.search(r"<img\b", inner, re.I):
            continue
        # the raw value, as restyle.attr_set reads it
        href = re.search(r'href\s*=\s*"([^"]*)"', m.group(1), re.I)
        if href:
            out[href.group(1)] += 1
    return out


# Declarations Fixes only may add or change: colour (contrast), alignment and
# weight (header cells, <center>), size (headings, <font>), font (<font face>).
_MAY_CHANGE = {"color", "text-align", "font-weight", "font-size", "font-family"}
_ZERO_SIZE = re.compile(r"^0*(?:\.0+)?(?:px|em|rem|pt|%)?$", re.I)
_PATH_NAME = {"font": "span", "center": "div", "th": "cell", "td": "cell",
              "h1": "h", "h2": "h", "h3": "h", "h4": "h", "h5": "h", "h6": "h"}


def _styles(h: str):
    from . import contrast
    fixed, fonts, zero = Counter(), Counter(), 0
    for m in TOKEN.finditer(h or ""):
        if m.group(1):
            continue
        for prop, val in contrast.declarations(style_of(m.group(0))):
            val = re.sub(r"\s+", " ", val.strip().lower())
            if prop == "font-family":
                fonts[val] += 1
            elif prop == "font-size" and _ZERO_SIZE.match(val):
                zero += 1
            elif prop not in _MAY_CHANGE:
                fixed[(prop, val)] += 1
    return fixed, fonts, zero


def _reader_attrs(h: str) -> Counter:
    out = Counter()
    for m in TOKEN.finditer(h or ""):
        if m.group(1):
            continue
        for k, v in attrs_of(m.group(0)).items():
            if READER_ATTR.match(k):
                out[(k, v)] += 1
    return out


def _image_places(h: str) -> list:
    """Each picture with the elements around it, renamed tags folded together."""
    els = elements(h or "")
    out = []
    for el in els:
        if el.tag != "img":
            continue
        path, p = [], el.parent
        while p is not None:
            path.append(_PATH_NAME.get(els[p].tag, els[p].tag))
            p = els[p].parent
        out.append(tuple(path))
    return out


def verify_fixes(orig: str, new: str) -> list[str]:
    """The Fixes-only checks for one page, beside the shared ones."""
    issues = []
    if restyle.visible_text(orig) != restyle.visible_text(new) or \
            restyle.reader_text(orig) != restyle.reader_text(new):
        issues.append("VISIBLE TEXT CHANGED")
    if _head_words(orig) != _head_words(new):
        issues.append("headings changed")
    o_href, n_href = Counter(restyle.attr_set(orig, "href")), Counter(restyle.attr_set(new, "href"))
    gone = o_href - n_href
    if n_href - o_href or gone - _empty_link_hrefs(orig):
        issues.append("href set changed")
    if restyle.IMG.findall(restyle.asciify(orig)) != restyle.IMG.findall(new):
        issues.append("src set changed" if restyle.attr_set(orig, "src") != restyle.attr_set(new, "src")
                      else "image tag changed")
    added = []
    for name, rx in FINGERPRINTS:
        if len(rx.findall(new)) > len(rx.findall(orig)):
            added.append(name)
    fonts_allowed = len(re.findall(r"<font\b[^>]*\bface\s*=", orig, re.I))
    if len(re.findall(r"font-family\s*:", new, re.I)) > \
            len(re.findall(r"font-family\s*:", orig, re.I)) + fonts_allowed:
        added.append("font")
    if len(re.findall(r"<div\b", new, re.I)) > \
            len(re.findall(r"<div\b", orig, re.I)) + len(re.findall(r"<center\b", orig, re.I)):
        added.append("wrapper")
    if len(_ANY_HEAD.findall(new)) > len(_ANY_HEAD.findall(orig)):
        added.append("heading")
    if added:
        issues.append("template structure added (%s)" % ", ".join(added))
    # Nothing hidden, renamed or restyled beyond the edits it reports: the
    # declarations it never touches are identical, every font is kept, no
    # text is shrunk to nothing, and what a screen reader announces is the same.
    o_fixed, o_fonts, o_zero = _styles(orig)
    n_fixed, n_fonts, n_zero = _styles(new)
    if o_fixed != n_fixed or o_fonts - n_fonts or n_zero > o_zero:
        issues.append("styling changed beyond the reported fixes")
    if _reader_attrs(orig) != _reader_attrs(new):
        issues.append("what a screen reader announces changed (aria, title, alt, role, hidden)")
    if _image_places(restyle.asciify(orig)) != _image_places(new):
        issues.append("a picture moved")
    from . import contrast
    if contrast.regressions(orig, new):
        issues.append("text made harder to read")
    return issues
