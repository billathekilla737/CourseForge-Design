r"""
restyle.py (courseforge.a11y) - step 2 of the existing-course remediation
pipeline (dump -> THIS -> push).

Deterministic restyler: it only ever touches style="" attributes, injects
wrapper/hero markup around unstructured bodies, and entity-encodes non-ASCII.
It PHYSICALLY CANNOT rewrite instructional prose - and `verify` proves it,
byte-comparing the visible text of every output against its original.

Three looks:
  clean (DEFAULT)  : NO background fills anywhere; navy lives in headings + borders.
                     0 use-of-color advisories (for max-score mandates).
  hybrid           : filled navy hero + footer only; cards/callouts stay border-only.
                     ~2 Ally "use of color" advisories per page.
  rich             : every component filled (hero, footer, cards, goal, alert, callout).

Transforms per item (recorded in the manifest as transform_note):
  styled        - templated body: fills/colors adjusted per look, text untouched
  wrapped       - unstructured body (plain prose / iframe embed): hero (real <h2>
                  title) + content card added AROUND the original markup, which is
                  preserved verbatim inside; fixes Ally "missing heading"
  skipped-empty - body has no visible text and no embed; left alone, flagged

Library surface (what the routes, the CLI and the batch runner call):
  configure(brand_path)          palette from brand.json (cfg.brand_path / CF_BRAND)
  transform(workdir, look)       -> summary dict; writes styled/<Kind>_<id>.html
  verify(workdir)                -> report dict {"items", "fails", "ok", "look"};
                                    writes verify-report.json (a list of records,
                                    each carrying the sha256 of the bytes verified)
  scan(workdir)                  -> [{key, kind, id, name, issues}]
  a11y_issues(html), visible_text(html), attr_set(html, attr), asciify(html)

The command line (`main`) is kept for the Assistant and for hand runs:
  python -m courseforge.a11y.restyle transform <workdir> [--look hybrid|rich|clean]
  python -m courseforge.a11y.restyle verify    <workdir>
  python -m courseforge.a11y.restyle scan      <workdir>

<workdir> holds manifest.json + bodies/. Paths in the manifest may be absolute
or relative to the workdir. Outputs: styled/<Kind>_<id>.html (pure-ASCII
entities - avoids the Canvas raw-emoji 500), updated manifest.json,
verify-report.json. verify exit code = number of failing items (0 = safe to push).
"""
import argparse
import hashlib
import html
import json
import os
import re
import sys
from datetime import datetime, timezone

LOOKS = ("clean", "hybrid", "rich", "fixes")
# "fixes" is Fixes only (fixes_only.py): the accessibility repairs without the
# college look. It is a choice beside the three looks everywhere a look is
# offered or accepted, though it styles nothing.
STYLE_LOOKS = ("clean", "hybrid", "rich")


def _default_brand_path():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "brand.json")


def load_brand(path=None):
    """Palette and fonts for the markup we WRITE, from brand.json (override
    with `path`, else CF_BRAND). Falls back to the MGCCC defaults so a missing
    or damaged config never stops a remediation run."""
    default = {
        "colors": {"navy": "#061E3F", "gold": "#E9A821", "blue": "#236192",
                   "red": "#C11F31", "body_text": "#2c3a4d",
                   "muted_text": "#4b5563", "on_navy_text": "#ffffff",
                   "on_navy_muted": "#cfdcec", "hairline": "#d7dce3",
                   "page_bg": "#f5f6f8", "card_fill": "#ffffff",
                   "goal_fill": "#eef4fa", "alert_fill": "#fbe9eb",
                   "callout_fill": "#F5F5F5"},
        "fonts": {"display": "Georgia, 'Times New Roman', serif",
                  "body": "Inter, 'Segoe UI', Roboto, Helvetica, Arial, "
                          "sans-serif",
                  "mono": "Consolas, 'Courier New', monospace"}}
    path = path or os.environ.get("CF_BRAND") or _default_brand_path()
    try:
        with open(path, encoding="utf-8-sig") as f:
            loaded = json.load(f)
        # brand values land inside style="" attributes: a quote or a URL in
        # one would break out of the attribute, so only plain colours and
        # font lists are accepted
        ok = {"colors": re.compile(r"^(#[0-9a-fA-F]{3,8}|[a-zA-Z]{3,20}|rgba?\([\d\s,.%]+\))$"),
              "fonts": re.compile(r"^[\w\s,'\-]+$")}
        for section in ("colors", "fonts"):
            for k, v in (loaded.get(section) or {}).items():
                if isinstance(v, str) and v.strip() and ok[section].match(v.strip()):
                    default[section][k] = v.strip()
                elif isinstance(v, str):
                    print("WARN: ignoring brand %s.%s=%r (not a plain value)" % (section, k, v[:40]))
    except FileNotFoundError:
        pass
    except Exception as e:
        print("WARN: could not read %s (%s) - using the built-in palette"
              % (path, e))
    default["path"] = path
    return default


# Module constants, (re)built from the brand by _apply_brand below so a
# different brand.json (cfg.brand_path) changes what is emitted.
BRAND = None
C = None
F = None
NAVY = GOLD = None
FILLS = None
WRAP_OPEN = HERO_FILLED = HERO_CLEAN = CARD_OPEN = None


def _apply_brand(brand):
    global BRAND, C, F, NAVY, GOLD, FILLS, WRAP_OPEN, HERO_FILLED, HERO_CLEAN, CARD_OPEN
    BRAND = brand
    C = brand["colors"]
    F = brand["fonts"]
    NAVY = C["navy"]
    GOLD = C["gold"]
    FILLS = {"CARD": C["card_fill"], "GOAL": C["goal_fill"],
             "ALERT": C["alert_fill"], "CALLOUT": C["callout_fill"]}
    WRAP_OPEN = ('<div style="max-width: 980px; margin: 0 auto; font-family: '
                 + F["body"] + '; line-height: 1.55; color: '
                 + C["body_text"] + ';">')
    HERO_FILLED = ('<div style="padding: 24px; border-radius: 8px; background: ' + NAVY +
                   "; border-top: 5px solid " + GOLD + ';">'
                   '<div style="font-size: 13px; letter-spacing: 0.06em; text-transform: uppercase; '
                   'color: ' + GOLD + '; font-weight: 700;">{eyebrow}</div>'
                   '<h2 style="margin: 6px 0 0; font-size: 30px; font-family: '
                   + F["display"] + '; color: ' + C["on_navy_text"]
                   + ';">{title}</h2></div>')
    HERO_CLEAN = ('<div style="padding: 22px 24px; border-radius: 8px; border-top: 5px solid ' + GOLD +
                  '; border-left: 8px solid ' + NAVY + ';">'
                  '<div style="font-size: 13px; letter-spacing: 0.06em; text-transform: uppercase; '
                  'font-weight: 700;">{eyebrow}</div>'
                  '<h2 style="margin: 6px 0 0; font-size: 26px; font-family: '
                  + F["display"] + '; color: ' + NAVY + ';">{title}</h2></div>')
    CARD_OPEN = ('<div style="margin-top: 18px; padding: 18px; border-radius: 8px; '
                 'background: ' + C["card_fill"] + '; border: 1px solid '
                 + C["hairline"] + '; border-top: 4px solid ' + GOLD
                 + '; font-size: 14px; color: ' + C["body_text"] + ';">')


def configure(brand_path=None):
    """Point the restyler at a brand file. Empty means courseforge/brand.json
    (or CF_BRAND). Returns the palette in use."""
    _apply_brand(load_brand(brand_path or None))
    return BRAND


_apply_brand(load_brand())

# DETECTOR_NOTE: the hex literals inside classify() and strip_fills() below are
# NOT style choices and are deliberately not read from brand.json. They match
# the border colours of the EXISTING MGCCC page template in order to recognise
# a hero / card / callout inside a body somebody already built - a fingerprint
# of the markup being read, not of the markup being written. Another
# institution restyling its own existing template needs new detector patterns
# here, not just new colours in brand.json.

TAG = re.compile(r"<(/?)(\w+)([^>]*?)>", re.I)


# ---------------- shared helpers ----------------

def visible_text(h):
    h = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", h or "", flags=re.I | re.S)
    h = re.sub(r"<[^>]+>", " ", h)
    return re.sub(r"\s+", " ", html.unescape(h)).strip()


# Tags that do not separate words on screen. `visible_text` turns every tag into
# a space, which is right for block tags and wrong for these: a browser renders
# `<span>Friday</span>.` as "Friday." while visible_text reads "Friday ." So a
# gate built on visible_text refuses any edit that unwraps an inline tag next to
# punctuation, which is exactly what removing a bordered box or an unwanted bold
# run does. `br` and `wbr` stay out of the set: they really do break the line.
INLINE_TAGS = ("a|abbr|acronym|b|bdi|bdo|big|cite|code|data|del|dfn|em|font|i|ins|kbd|"
               "mark|q|rp|rt|ruby|s|samp|small|span|strike|strong|sub|sup|time|tt|u|var")
_INLINE = re.compile(r"</?(?:%s)\b[^>]*>" % INLINE_TAGS, re.I)


def reader_text(h):
    """The words a reader sees, with inline tags closed up rather than spaced.

    Use this, not `visible_text`, when the gate has to hold across an edit that
    deletes inline markup. It still catches a changed, reordered, dropped or
    merged word; it only stops counting the space a `</span>` used to leave.
    """
    h = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", h or "", flags=re.I | re.S)
    h = _INLINE.sub("", h)
    h = re.sub(r"<[^>]+>", " ", h)
    return re.sub(r"\s+", " ", html.unescape(h)).strip()


def same_reader_text(a, b) -> bool:
    return reader_text(a) == reader_text(b)


def attr_set(h, attr):
    return sorted(re.findall(attr + r'\s*=\s*"([^"]*)"', h or "", re.I))


def heading_texts(h):
    return [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", m))).strip()
            for m in re.findall(r"<h[23]\b[^>]*>(.*?)</h[23]>", h or "", re.I | re.S)]


def asciify(h):
    return "".join(c if ord(c) < 128 else "&#%d;" % ord(c) for c in h)


def esc(t):
    return (t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------- a11y scan (the hard Ally rules) ----------------

IMG = re.compile(r"<img\b[^>]*>", re.I)
ALT = re.compile(r'alt\s*=\s*"(.*?)"', re.I | re.S)
FNAME = re.compile(r"\.(png|jpe?g|gif|svg|webp|bmp|tiff?)\s*$", re.I)
TABLE = re.compile(r"<table\b.*?</table>", re.I | re.S)
LINK = re.compile(r"<a\b[^>]*>(.*?)</a>", re.I | re.S)


def a11y_issues(h):
    issues = []
    for tag in IMG.findall(h or ""):
        m = ALT.search(tag)
        if not m and re.search(r"\salt(?=[\s/>])", tag, re.I):
            continue    # <img alt>: a valueless alt is an empty one, decorative
        if not m:
            m = re.search(r"\balt\s*=\s*'([^']*)'", tag, re.I)
        if not m:
            issues.append("img missing alt")
        else:
            alt = m.group(1).strip()
            if alt == "":
                pass  # decorative
            elif FNAME.search(alt) or (" " not in alt and "." in alt):
                issues.append("alt is a filename: %r" % alt[:40])
            elif len(alt) > 110:
                issues.append("alt too long (%d chars)" % len(alt))
    text = visible_text(h)
    has_h2 = bool(re.search(r"<h2\b", h or "", re.I))
    has_h3 = bool(re.search(r"<h3\b", h or "", re.I))
    if len(text) > 350 and not has_h2 and not has_h3:
        issues.append("no semantic heading (h2/h3)")
    if re.search(r"<h[45]\b", h or "", re.I) and not has_h3:
        issues.append("skipped heading level")
    for tbl in TABLE.findall(h or ""):
        if not re.search(r"<th\b[^>]*scope", tbl, re.I):
            issues.append("table without <th scope>")
    for inner in LINK.findall(h or ""):
        if re.sub(r"<[^>]+>", "", inner).strip() == "" and not re.search(r"<img", inner, re.I):
            issues.append("empty link (no text)")
    # active content in course HTML: Canvas strips it on save, but it should
    # never be carried through a remediation pass silently
    if re.search(r"<script\b", h or "", re.I):
        issues.append("script element in page HTML")
    if re.search(r"\son[a-z]+\s*=", h or "", re.I):
        issues.append("inline event handler attribute")
    if re.search(r"(href|src)\s*=\s*[\"']\s*javascript:", h or "", re.I):
        issues.append("javascript: link")
    return issues


# ---------------- component transform (templated bodies) ----------------

def find_div_spans(h):
    """(start, end, style) for every <div>, nesting-aware."""
    spans, stack = [], []
    for m in TAG.finditer(h):
        closing, tag, attrs = m.group(1), m.group(2).lower(), m.group(3)
        if tag != "div":
            continue
        if not closing:
            st = re.search(r'style\s*=\s*"([^"]*)"', attrs, re.I)
            stack.append((m.start(), st.group(1) if st else ""))
        elif stack:
            s0, style = stack.pop()
            spans.append((s0, m.end(), style))
    return spans


def add_prop(open_tag, prop):
    return re.sub(r'(style\s*=\s*"[^"]*?)"', r"\1;" + prop + '"', open_tag, count=1, flags=re.I)


def set_color(open_tag, color):
    def repl(m):
        style = re.sub(r"color\s*:\s*#[0-9a-fA-F]{3,6}\s*;?", "", m.group(1), flags=re.I)
        return 'style="' + style.rstrip().rstrip(";") + ";color:" + color + '"'
    return re.sub(r'style\s*=\s*"([^"]*)"', repl, open_tag, count=1, flags=re.I)


def recolor_first(rest, pattern, color):
    m = re.search(pattern, rest, re.I)
    if not m:
        return rest
    g = 1 if m.groups() else 0
    return rest[:m.start(g)] + set_color(m.group(g), color) + rest[m.end(g):]


def classify(style, has_h2):
    s = style.lower()
    if "background:" in s:
        return None  # already filled - idempotent skip
    gold5 = "border-top: 5px solid #e9a821" in s
    if gold5 and has_h2:
        return "HERO"
    if gold5 and not has_h2:
        return "FOOTER"
    if ("border-top: 4px solid #e9a821" in s) or ("border-width: 4px 1px 1px" in s):
        return "CARD"
    if "border-left: 4px solid #236192" in s:
        return "GOAL"
    if ("border-left: 5px solid #c11f31" in s) or ("#c11f31" in s and "border-color" in s):
        return "ALERT"
    if ("border-left: 4px solid #e9a821" in s) or ("border: 1px solid #e9a821" in s):
        return "CALLOUT"
    return None


COLOR_DECL = re.compile(r"(?<![-a-zA-Z])color\s*:\s*[^;\"']+;?", re.I)
OPEN_TAG = re.compile(r"<(\w+)\b([^>]*?)>", re.S)


def strip_fills(h):
    """CLEAN look, per the field-proven spec in ada-remediation.md:
      - NO background fills anywhere (Ally flags every fill, even white)
      - color lives ONLY in navy <h2>/<h3> headings and borders
      - ALL other text drops its color declaration -> default black
        (chromatic non-heading text is itself a 'use of color' flag, and
        orphaned gold-on-white is a hard CONTRAST failure)
      - links (<a>) keep their color (house style pairs it with underline)
    Borders are never touched (headings + borders are Ally-exempt)."""
    n = 0

    def per_tag(m):
        tag, attrs = m.group(1).lower(), m.group(2)
        if "style" not in attrs.lower():
            return m.group(0)

        def per_style(sm):
            nonlocal n
            s = sm.group(1)
            n += len(re.findall(r"background(?:-color)?\s*:", s, re.I))
            s = re.sub(r"background(?:-color)?\s*:\s*[^;\"']+;?", "", s, flags=re.I)
            if tag in ("h2", "h3"):
                s = COLOR_DECL.sub("", s).rstrip().rstrip(";") + ";color:" + NAVY
            elif tag != "a":
                s = COLOR_DECL.sub("", s)
            return 'style="%s"' % s.strip().strip(";")

        attrs2 = re.sub(r'style\s*=\s*"([^"]*)"', per_style, attrs, count=1, flags=re.I)
        return "<%s%s>" % (m.group(1), attrs2)

    return OPEN_TAG.sub(per_tag, h), n


# ---------------- buttons (home pages built from links styled as buttons) ----

# Canvas's own button classes (btn, btn-primary, Button, Button--primary) and
# anything an author called a button.
BTN_CLASS = re.compile(r"\b(?:btn|button)\b", re.I)
_BG_DECL = re.compile(r"(?<![-\w])background(?:-color)?\s*:\s*([^;\"']+);?", re.I)
_HEX_IN = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
VOID_TAGS = {"br", "hr", "img", "input", "meta", "link", "wbr", "area", "base", "col",
             "embed", "source", "track", "param"}


def _style(open_tag):
    m = re.search(r'style\s*=\s*"([^"]*)"', open_tag, re.I)
    return m.group(1) if m else ""


def _with_style(open_tag, style):
    style = style.strip().strip(";").strip()
    if re.search(r'style\s*=\s*"[^"]*"', open_tag, re.I):
        return re.sub(r'style\s*=\s*"[^"]*"', lambda _m: 'style="%s"' % style, open_tag,
                      count=1, flags=re.I)
    return open_tag[:-1].rstrip("/").rstrip() + ' style="%s">' % style


def _set_decl(open_tag, prop, value):
    """Set one declaration, in place when it is already there (idempotent)."""
    st = _style(open_tag)
    rx = re.compile(r"((?:^|;)\s*%s\s*:\s*)[^;]*" % re.escape(prop), re.I)
    if rx.search(st):
        st = rx.sub(lambda m: m.group(1) + value, st, count=1)
    else:
        st = (st.strip().rstrip(";") + "; " if st.strip() else "") + "%s: %s" % (prop, value)
    return _with_style(open_tag, st)


def _elements(h):
    """[(tag, start, open_end, close_start, end, parent_index)], nesting-aware."""
    els, stack = [], []
    for m in TAG.finditer(h):
        closing, tag = m.group(1), m.group(2).lower()
        if closing:
            if any(els[i][0] == tag for i in stack):
                while stack:
                    i = stack.pop()
                    els[i][3], els[i][4] = m.start(), m.end()
                    if els[i][0] == tag:
                        break
            continue
        els.append([tag, m.start(), m.end(), m.end(), m.end(), stack[-1] if stack else None])
        if tag not in VOID_TAGS and not m.group(0).endswith("/>"):
            stack.append(len(els) - 1)
    for i in stack:
        els[i][3] = els[i][4] = len(h)
    return els


def _boxy(style):
    s = style.lower()
    return bool(_BG_DECL.search(s)) or ("padding" in s and ("border" in s or "border-radius" in s)) \
        or ("inline-block" in s and "padding" in s)


def find_buttons(h):
    """Every link styled as a button, as dicts {"link": i, "box": i}.

    `link` is the <a>; `box` is the element that draws the button: the <a>
    itself (a btn class or a filled / padded-and-bordered style), a filled
    element inside it, or a filled block around it that holds nothing but
    that one link (a <td>, <div>, <p>, <li> or <span>). Indexes are into
    `_elements(h)`."""
    els = _elements(h)
    out = []
    for i, (tag, s0, oe, cs, e, parent) in enumerate(els):
        if tag != "a":
            continue
        open_tag = h[s0:oe]
        cls = re.search(r'class\s*=\s*"([^"]*)"', open_tag, re.I)
        if (cls and BTN_CLASS.search(cls.group(1))) or _boxy(_style(open_tag)):
            out.append({"link": i, "box": i})
            continue
        inner = next((j for j in range(i + 1, len(els)) if els[j][1] < e and els[j][5] is not None
                      and _BG_DECL.search(_style(h[els[j][1]:els[j][2]]))
                      and els[j][0] in ("span", "div", "strong", "b", "em")), None)
        if inner is not None:
            out.append({"link": i, "box": inner})
            continue
        if parent is not None:
            ptag, p0, poe, pcs, pe, _pp = els[parent]
            if ptag in ("td", "div", "p", "li", "span") and \
                    _BG_DECL.search(_style(h[p0:poe])) and \
                    not visible_text(h[poe:s0] + " " + h[e:pcs]) and \
                    not re.search(r"<a\b", h[poe:s0] + h[e:pcs], re.I):
                out.append({"link": i, "box": parent})
    return out, els


def _own_fill_buttons(h):
    """(start, end) of each button that sits on a light fill of its own."""
    buttons, els = find_buttons(h)
    out = []
    for b in buttons:
        box = els[b["box"]]
        fill = _BG_DECL.search(_style(h[box[1]:box[2]]))
        hx = _HEX_IN.search(fill.group(1)) if fill else None
        if hx and _passes("#061e3f", hx.group(0), 4.5):
            a = els[b["link"]]
            out.append((min(a[1], box[1]), max(a[4], box[4])))
    return out


def button_regions(h):
    """(start, end) of each button's outermost element."""
    buttons, els = find_buttons(h)
    regions = []
    for b in buttons:
        a, box = els[b["link"]], els[b["box"]]
        regions.append((min(a[1], box[1]), max(a[4], box[4])))
    return regions


def _passes(fg, bg, need):
    try:
        from . import contrast
        return contrast.ratio(fg, bg) >= need
    except Exception:  # noqa: BLE001
        return False


def outline_buttons(h):
    """CLEAN look: restyle each button AS a button, without a fill.

    The fill becomes a 2px border in the same colour (navy if that colour is
    too light to draw an edge on white), the link text takes that colour (navy
    if it would not read at 4.5:1), and coloured text inside the button is let
    go so it inherits the link's. Padding, radius, classes, the row or grid
    around the buttons: all untouched. Without this, clean stripped the fill
    and left white link text on a white page."""
    buttons, els = find_buttons(h)
    edits = {}                                   # element index -> new open tag
    strip_colour = []                            # (start, end) regions
    for b in buttons:
        box_i, link_i = b["box"], b["link"]
        box_tag = edits.get(box_i, h[els[box_i][1]:els[box_i][2]])
        st = _style(box_tag)
        fill = _BG_DECL.search(st)
        if not fill:
            continue                              # an outline or class-only button already
        hx = _HEX_IN.search(fill.group(1))
        edge = hx.group(0) if hx and _passes(hx.group(0), "#ffffff", 3.0) else NAVY
        text = hx.group(0) if hx and _passes(hx.group(0), "#ffffff", 4.5) else NAVY
        st = _BG_DECL.sub("", st)
        box_tag = _with_style(box_tag, st)
        # "border: none" or "0" is no border: it must not block the outline
        none = re.compile(r"(?<![-\w])border(?:-width|-style)?\s*:\s*(?:none|hidden|0[a-z%]*)\s*(?:!important)?\s*(?:;|$)",
                          re.I)
        if none.search(st):
            st = none.sub("", st)
            box_tag = _with_style(box_tag, st)
        if not re.search(r"(?<![-\w])border(?:-width|-style)?\s*:", st, re.I):
            box_tag = _set_decl(box_tag, "border", "2px solid " + edge)
        edits[box_i] = box_tag
        link_tag = edits.get(link_i, h[els[link_i][1]:els[link_i][2]])
        edits[link_i] = _set_decl(link_tag, "color", text)
        lo = min(els[box_i][1], els[link_i][1])
        hi = max(els[box_i][4], els[link_i][4])
        strip_colour.append((lo, hi, {link_i}))
    if not edits:
        return h
    # coloured non-link text inside a button: let it inherit the link colour
    for lo, hi, skip in strip_colour:
        for j, el in enumerate(els):
            if j in skip or el[0] in ("a", "h2", "h3") or not (lo <= el[1] < hi):
                continue
            tag = edits.get(j, h[el[1]:el[2]])
            st = _style(tag)
            if COLOR_DECL.search(st):
                edits[j] = _with_style(tag, COLOR_DECL.sub("", st))
    for j in sorted(edits, key=lambda k: -els[k][1]):
        h = h[:els[j][1]] + edits[j] + h[els[j][2]:]
    return h


def relift(orig, new, wrapped=False):
    """Text a look made hard to read is given a colour that reads.

    A look that strips a fill (clean) or adds one (hybrid, rich) can leave
    words in a colour chosen for the old background: white links on a page
    that is now white, dark text on a new navy hero. Each character is
    measured before and after; where it now falls below 4.5:1 and reads
    worse than it did, the element that sets its colour takes navy on a light
    background or white on a dark one. verify_item makes the same check."""
    from . import contrast, fixes_only
    for _ in range(4):
        owners = {}
        for _r, s0, e0, bg in contrast.regressions(orig, new, wrapped):
            if s0 is not None and bg:
                owners[(s0, e0)] = bg
        if not owners:
            break
        for (s0, e0), bg in sorted(owners.items(), key=lambda kv: -kv[0][0]):
            light = contrast.luminance(bg) > 0.18
            col = next((c for c in ([NAVY, "#000000"] if light else [C["on_navy_text"], "#ffffff"])
                        if contrast.ratio(c, bg) >= 4.5), None)
            if not col:
                continue
            tag = new[s0:e0]
            st = re.sub(r"(?:^|;)\s*color\s*:[^;]*", "", fixes_only.style_of(tag), flags=re.I)
            st = st.strip().strip(";")
            tag = fixes_only.with_style(tag, (st + "; " if st else "") + "color: " + col)
            new = new[:s0] + tag + new[e0:]
    return new


def transform_components(h, look):
    """Inject fills per look into a templated body. Only style attrs change."""
    if look == "clean":
        return strip_fills(outline_buttons(h))
    wanted = {"hybrid": {"HERO", "FOOTER"},
              "rich": {"HERO", "FOOTER", "CARD", "GOAL", "ALERT", "CALLOUT"}}[look]
    spans = find_div_spans(h)
    edits, taken, added = [], [], 0
    for (s0, e, style) in sorted(spans, key=lambda x: (x[0], -x[1])):
        slice_ = h[s0:e]
        c = classify(style, bool(re.search(r"<h2\b", slice_, re.I)))
        if not c or c not in wanted:
            continue
        if any(a <= s0 and e <= b for (a, b) in taken):
            continue
        taken.append((s0, e))
        open_end = h.index(">", s0) + 1
        open_tag, rest = h[s0:open_end], h[open_end:e]
        if c == "HERO":
            open_tag = add_prop(open_tag, "background:" + NAVY)
            rest = recolor_first(rest, r'(<div\b[^>]*style="[^"]*")', GOLD)
            rest = recolor_first(rest, r'(<h2\b[^>]*style="[^"]*")',
                                 C["on_navy_text"])
            rest = recolor_first(rest,
                                 r'</h2>\s*(<p\b[^>]*style="[^"]*")',
                                 C["on_navy_muted"])
        elif c == "FOOTER":
            open_tag = set_color(add_prop(open_tag, "background:" + NAVY),
                                 C["on_navy_text"])
            # DETECTOR_NOTE applies: this matches the template's own
            # dark text colours so they can be lifted off a navy fill.
            # A button keeps its own colours: it sits on its own fill, not
            # on the navy, and lifting its text would wash it out.
            regions = button_regions(rest)

            def lift(mm, regions=regions):
                if any(a <= mm.start() < b for a, b in regions):
                    return mm.group(0)
                return "color:" + C["on_navy_muted"]
            rest = re.sub(r"color:\s*#(061e3f|2c3a4d|4b5563|1565c0|236192)",
                          lift, rest, flags=re.I)
        else:
            open_tag = add_prop(open_tag, "background:" + FILLS[c])
        added += 1
        edits.append((s0, e, open_tag + rest))
    for (s0, e, new) in sorted(edits, key=lambda x: -x[0]):
        h = h[:s0] + new + h[e:]
    return h, added


# ---------------- wrap (unstructured bodies) ----------------

def wrap_body(h, title, eyebrow, look):
    """Hero + content card around an unstructured body.

    The CLEAN look must emit no background fill AND no colour on anything but
    h2/h3/a - that is exactly what verify enforces. The wrapper used to
    carry `color: <body_text>` on its outer div and card under every look, so
    clean-look output FAILED ITS OWN VERIFY and could never be pushed (only
    wrapped bodies were affected, which is why templated courses never hit
    it). Clean now drops both the fill and the colour and inherits Canvas's
    default text colour, which is what "no use of colour" means anyway."""
    if look == "clean":
        h = outline_buttons(h)          # buttons keep being buttons, without a fill
        hero = HERO_CLEAN.format(eyebrow=esc(eyebrow), title=esc(title))
        wrap_open = WRAP_OPEN.replace("; color: " + C["body_text"], "")
        card_open = (CARD_OPEN
                     .replace("background: " + C["card_fill"] + "; ", "")
                     .replace("; color: " + C["body_text"], ""))
    else:
        hero = HERO_FILLED.format(eyebrow=esc(eyebrow), title=esc(title))
        wrap_open, card_open = WRAP_OPEN, CARD_OPEN
    return wrap_open + hero + card_open + h + "</div></div>"


# ---------------- manifest plumbing ----------------

def resolve_path(workdir, p):
    """Manifest paths may be absolute (the old PowerShell dump) or relative to
    the workdir (CourseForge dump, so a data folder can move between machines)."""
    p = str(p)
    return p if os.path.isabs(p) else os.path.join(str(workdir), p)


def load_manifest(workdir):
    # utf-8-sig: tolerate a BOM from PowerShell 5.1's Set-Content -Encoding UTF8
    with open(os.path.join(str(workdir), "manifest.json"), encoding="utf-8-sig") as f:
        return json.load(f)


def save_manifest(workdir, m):
    with open(os.path.join(str(workdir), "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(m, f, indent=1)


def read_body(item, workdir=""):
    with open(resolve_path(workdir, item["file"]), encoding="utf-8") as f:
        return f.read()


def read_styled(item, workdir=""):
    with open(resolve_path(workdir, item["styled_file"]), encoding="utf-8") as f:
        return f.read()


def item_key(it):
    return it.get("key") or "%s_%s" % (str(it.get("kind", "")).lower(), it.get("id"))


def leave_out_tests(workdir):
    """The course's "Leave quizzes and tests out" setting, kept on this
    computer in <workdir>/fixes.json beside the per-item opt-outs."""
    try:
        with open(os.path.join(str(workdir), "fixes.json"), encoding="utf-8-sig") as f:
            return bool((json.load(f) or {}).get("leave_out_tests"))
    except (OSError, ValueError, AttributeError):
        return False


def is_test(it):
    from . import fixes_only
    return fixes_only.is_test(it)


# ---------------- commands ----------------

def scan(workdir, skip_tests=None):
    """Hard a11y issues per item, from the dumped bodies. No files change.
    Quizzes and tests are left out when the course says so."""
    m = load_manifest(workdir)
    if skip_tests is None:
        skip_tests = leave_out_tests(workdir)
    out = []
    for it in m["items"]:
        if skip_tests and is_test(it):
            continue
        out.append({"key": item_key(it), "kind": it["kind"], "id": it["id"],
                    "name": it.get("name"), "issues": a11y_issues(read_body(it, workdir))})
    return out


def cmd_scan(workdir):
    rows = scan(workdir)
    total = 0
    for r in rows:
        total += len(r["issues"])
        flag = "CLEAN" if not r["issues"] else "; ".join(r["issues"])
        print("  %-11s %-42s %s" % (r["kind"], (r["name"] or "")[:42], flag))
    print("\n%d hard a11y issue(s) across %d items" % (total, len(rows)))
    return 0


def _clear(it):
    for k in ("styled_file", "fills_added", "fixes_made", "fixes_left", "fixes_kept"):
        it.pop(k, None)


def transform(workdir, look="clean", log=None, skip_tests=None):
    """Write styled/<file> for every non-empty body. Returns a summary dict.
    Only style attributes change; visible text is untouched (verify proves it).

    look "fixes" (Fixes only) makes the accessibility repairs and keeps each
    page's own design; a page with nothing to fix gets no styled file
    ("unchanged") and so is never sent. `skip_tests` (default: the course's
    saved setting) leaves quizzes and tests out ("left-out")."""
    if look not in LOOKS:
        raise ValueError("unknown look %r (choose clean, hybrid, rich or fixes)" % (look,))
    if skip_tests is None:
        skip_tests = leave_out_tests(workdir)
    m = load_manifest(workdir)
    styled_dir = os.path.join(str(workdir), "styled")
    os.makedirs(styled_dir, exist_ok=True)
    label = m.get("course_label") or ("Course %s" % m.get("course_id"))
    n_styled = n_wrapped = n_skipped = fills_total = 0
    n_fixed = n_unchanged = n_left_out = 0
    for it in m["items"]:
        if skip_tests and is_test(it):
            it["transform_note"] = "left-out"
            _clear(it)
            n_left_out += 1
            continue
        body = read_body(it, workdir)
        if look == "fixes":
            from . import fixes_only
            new, made, kept = fixes_only.repair(body)
            _clear(it)
            if not made:
                it["transform_note"] = "unchanged"
                it["fixes_made"] = []
                it["fixes_left"] = [f["text"] for f in kept] + [
                    f["text"] for f in fixes_only.left_on(body, m.get("base_url") or "")]
                n_unchanged += 1
                if log:
                    log("unchanged: %s" % (it.get("name") or it.get("file")))
                continue
            it["transform_note"] = "fixed"
            it["fixes_made"] = made
            it["fixes_left"] = [f["text"] for f in kept] + [
                f["text"] for f in fixes_only.left_on(new, m.get("base_url") or "")]
            it["fixes_kept"] = kept
            it["fills_added"] = 0
            n_fixed += 1
            out_name = os.path.basename(str(it["file"]))
            out_abs = os.path.join(styled_dir, out_name)
            with open(out_abs, "w", encoding="utf-8", newline="") as f:
                f.write(asciify(new))
            it["styled_file"] = (out_abs if os.path.isabs(str(it["file"]))
                                 else os.path.join("styled", out_name))
            if log:
                log("fixed: %s (%s)" % (it.get("name") or out_name, "; ".join(made)))
            continue
        it.pop("fixes_made", None)
        it.pop("fixes_left", None)
        it.pop("fixes_kept", None)
        text = visible_text(body)
        templated = "max-width: 980px" in body.lower() or any(
            k in body.lower() for k in ("border-top: 5px solid #e9a821",
                                        "border-top: 4px solid #e9a821"))
        if not text and "<iframe" not in body.lower():
            it["transform_note"] = "skipped-empty"
            it.pop("styled_file", None)
            it.pop("fills_added", None)
            n_skipped += 1
            continue
        if templated:
            new, added = transform_components(body, look)
            it["transform_note"] = "styled"
            n_styled += 1
        else:
            new = wrap_body(body, it.get("name") or it.get("title") or "", label, look)
            added = 0 if look == "clean" else 1
            it["transform_note"] = "wrapped"
            n_wrapped += 1
        new = relift(body, new, wrapped=not templated)
        it["fills_added"] = added
        fills_total += added
        out_name = os.path.basename(str(it["file"]))
        out_abs = os.path.join(styled_dir, out_name)
        with open(out_abs, "w", encoding="utf-8", newline="") as f:
            f.write(asciify(new))
        it["styled_file"] = (out_abs if os.path.isabs(str(it["file"]))
                             else os.path.join("styled", out_name))
        if log:
            log("%s: %s" % (it["transform_note"], it.get("name") or out_name))
    m["look"] = look
    m["left_out_tests"] = bool(skip_tests)
    m["transformed_at"] = _now()
    m.pop("verified_at", None)
    m.pop("verify_fails", None)
    save_manifest(workdir, m)
    return {"look": look, "items": len(m["items"]), "styled": n_styled,
            "wrapped": n_wrapped, "skipped": n_skipped, "fills": fills_total,
            "fixed": n_fixed, "unchanged": n_unchanged, "left_out": n_left_out}


def cmd_transform(workdir, look, skip_tests=None):
    s = transform(workdir, look, skip_tests=skip_tests)
    if s["left_out"]:
        print("Left out %d quiz and test item(s), as this course asks." % s["left_out"])
    if look == "fixes":
        print("TRANSFORM (Fixes only): %d fixed, %d unchanged (nothing to fix; not sent); "
              "the pages keep their own design" % (s["fixed"], s["unchanged"]))
        for it in load_manifest(workdir)["items"]:
            if it.get("transform_note") == "fixed":
                print("  %s: %s" % (it.get("name") or it.get("id"), "; ".join(it["fixes_made"])))
            for left in it.get("fixes_left") or []:
                print("    left for you: %s" % left)
        return 0
    if look == "clean":
        # in clean mode `fills` is the count of fills REMOVED (strip_fills)
        print("TRANSFORM (--look clean): %d styled, %d wrapped, %d skipped-empty; %d fill(s) removed"
              % (s["styled"], s["wrapped"], s["skipped"], s["fills"]))
        print("Ally 'use of color' advisories expected: ~0 (no background fills remain)")
    else:
        print("TRANSFORM (--look %s): %d styled, %d wrapped, %d skipped-empty; %d fill(s) added"
              % (look, s["styled"], s["wrapped"], s["skipped"], s["fills"]))
        print("Ally 'use of color' advisories expected from fills: ~%d course-wide "
              "(reviewable/mark-resolved; use --look clean for ~0)" % s["fills"])
    return 0


def verify_item(orig, new, transform_note, look):
    """The checks for one item. Returns (issues, a11y_issues_after)."""
    if look == "fixes" or transform_note == "fixed":
        # Fixes only: text identical (both measures), headings' words kept,
        # links unchanged but for empty ones it removed, every picture tag
        # unchanged, ASCII, and no template structure introduced.
        from . import fixes_only
        issues = fixes_only.verify_fixes(orig, new)
        if any(ord(c) >= 128 for c in new):
            issues.append("non-ASCII survived (emoji-500 risk)")
        return issues, a11y_issues(new)
    issues = []
    vo, vn = visible_text(orig), visible_text(new)
    if transform_note == "styled":
        if vo != vn:
            issues.append("VISIBLE TEXT CHANGED")
        if heading_texts(orig) != heading_texts(new):
            issues.append("headings changed")
    else:  # wrapped: original text must survive verbatim inside the new body
        if vo and vo not in vn:
            issues.append("ORIGINAL TEXT NOT PRESERVED inside wrapper")
        if not re.search(r"<h2\b", new, re.I):
            issues.append("wrapper missing <h2>")
    if attr_set(orig, "href") != attr_set(new, "href"):
        issues.append("href set changed")
    if attr_set(orig, "src") != attr_set(new, "src"):
        issues.append("src set changed")
    if any(ord(c) >= 128 for c in new):
        issues.append("non-ASCII survived (emoji-500 risk)")
    if look == "clean":
        if re.search(r"background\s*:", new, re.I):
            issues.append("clean look still has a fill")
        # full clean spec: NO color declaration outside h2/h3/a. A stray
        # chromatic non-heading color is a use-of-color flag, and orphaned
        # light text (gold/white) on the now-white page is a contrast FAIL.
        for mm in OPEN_TAG.finditer(new):
            tg = mm.group(1).lower()
            if tg in ("h2", "h3", "a"):
                continue
            st = re.search(r'style\s*=\s*"([^"]*)"', mm.group(2), re.I)
            if st and COLOR_DECL.search(st.group(1)):
                issues.append("clean look: colored non-heading <%s> text survived" % tg)
                break
    # dark-on-navy: inside every navy-FILLED div (exact span, nesting-aware),
    # no dark text colors may remain. A button with a light fill of its own
    # is not on the navy: its dark words are right, so it is cut out first.
    for (s0, e, style) in find_div_spans(new):
        if not re.search(r"background:\s*#061e3f", style, re.I):
            continue
        inside = new[s0:e]
        for a, b in sorted(_own_fill_buttons(inside), reverse=True):
            inside = inside[:a] + inside[b:]
        if re.search(r'color:\s*#(061e3f|2c3a4d|4b5563)', inside, re.I):
            issues.append("dark-on-navy text")
            break
    from . import contrast
    if contrast.regressions(orig, new, wrapped=transform_note != "styled"):
        issues.append("text made harder to read")
    after = a11y_issues(new)
    heading_fixed = ("no semantic heading" not in " ".join(a11y_issues(orig))) or \
                    ("no semantic heading" not in " ".join(after))
    if not heading_fixed:
        issues.append("missing-heading not fixed")
    return issues, after


def verify(workdir, log=None):
    """Prove every styled file against its original. Writes verify-report.json
    (a list, one record per styled item, each with the sha256 of the exact
    bytes verified) and returns {"items", "fails", "ok", "look", "count"}."""
    m = load_manifest(workdir)
    look = m.get("look", "hybrid")
    report, fails = [], 0
    for it in m["items"]:
        if "styled_file" not in it:
            continue
        orig = read_body(it, workdir)
        new = read_styled(it, workdir)
        issues, after = verify_item(orig, new, it.get("transform_note"), look)
        ok = not issues
        if not ok:
            fails += 1
        # sha256 of the EXACT bytes verified. The push gates on this report,
        # but nothing used to tie the report to the files it looked at:
        # verify -> re-run transform -> push passed on a stale pass. The
        # digest makes a stale report detectable instead of trusted.
        report.append({"key": item_key(it), "kind": it["kind"], "id": it["id"],
                       "name": it.get("name"), "ok": ok, "issues": issues,
                       "a11y_after": after, "styled_file": it["styled_file"],
                       "styled_sha256": hashlib.sha256(new.encode("utf-8")).hexdigest()})
        if log:
            log("[%s] %s %s%s" % ("PASS" if ok else "FAIL", it["kind"], it.get("name") or "",
                                  "" if ok else ": " + "; ".join(issues)))
    with open(os.path.join(str(workdir), "verify-report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
    m["verified_at"] = _now()
    m["verify_fails"] = fails
    save_manifest(workdir, m)
    return {"items": report, "fails": fails, "ok": fails == 0, "look": look,
            "count": len(report)}


def cmd_verify(workdir):
    def out(line):
        print("  " + line)
    r = verify(workdir, log=out)
    print("\nVERIFY: %d item(s), %d failed -> %s" %
          (r["count"], r["fails"], "SAFE TO PUSH" if r["fails"] == 0 else "DO NOT PUSH FAILURES"))
    return r["fails"]


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["scan", "transform", "verify"])
    ap.add_argument("workdir")
    # clean is the DEFAULT: zero background fills => ~0 Ally "use of color"
    # advisories, the safe choice for a compliance-driven remediation. hybrid/rich
    # are opt-in for a looks overhaul when the instructor accepts ~2-7 reviewable
    # flags per page.
    ap.add_argument("--look", default="clean", choices=list(LOOKS))
    ap.add_argument("--brand", default=None, help="brand.json to read the palette from")
    a = ap.parse_args(argv)
    if a.brand:
        configure(a.brand)
    if a.cmd == "scan":
        return cmd_scan(a.workdir)
    if a.cmd == "transform":
        return cmd_transform(a.workdir, a.look)
    return cmd_verify(a.workdir)


if __name__ == "__main__":
    sys.exit(main())
