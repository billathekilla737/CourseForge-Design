"""Where each accessibility issue sits in the Review preview.

The Review shows a page beside the issues found on it. The issues used to be
bare strings ("img missing alt", "table without <th scope>") with no place
attached, so nothing in the preview could be pointed at: a page with three
pictures and one missing description gave no way to tell which, and any
front-end attempt to find the spot by searching for text would land on the
wrong copy of a repeated sentence, miss text whose spaces or entities differ,
and find nothing at all for a picture, an empty heading or a table, which have
no words to search for.

So the place comes from the server, as a stable marker on the element itself:

* The checks run on the *sanitised* HTML, the very markup the preview shows,
  after `htmlclean.clean` has dropped classes, ids and anything that runs code.
  A marker added before cleaning would be stripped; one computed on the raw
  page could point at an element the preview no longer has.
* Each element-level finding gets an id, and every element it is about gets
  `data-cf-find="<id> ..."` spliced into its opening tag. Several findings can
  share an element (a space-separated list, matched with `~=`), and one finding
  can mark several elements ("this page has two titles" marks both).
* A finding with no single place (no headings at all; a script, an event
  handler or a javascript: link that the preview has already removed) comes
  back with `where: "page"` and a sentence saying so, never with a marker that
  points at nothing.

Display only: the words of the page are never changed. The only edits are the
inserted `data-cf-find` attribute and dropping `loading="lazy"` from pictures,
so the preview's height is settled before a click scrolls to a spot (a lazy
picture above the spot loading after the scroll pushed it out of view).
"""
from __future__ import annotations

import re
from html import unescape

from . import restyle

# The cleaner writes regular markup: lower-case tags, every attribute value
# double-quoted and escaped (so no raw `>` inside a tag), comments dropped.
TOKEN = re.compile(r"<(/?)([a-z][a-z0-9]*)([^>]*)>")
ATTR = re.compile(r'([a-z][a-z0-9-]*)="([^"]*)"')
VOID = {"br", "hr", "img"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
HEX = r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b"
FG = re.compile(r"(?:^|;)\s*color\s*:\s*(" + HEX + ")", re.I)
BG = re.compile(r"(?:^|;)\s*background(?:-color)?\s*:\s*(" + HEX + ")", re.I)
SETS = re.compile(r"(?:^|;)\s*(?:color|background(?:-color)?)\s*:", re.I)
PAPER = "#ffffff"          # the Review preview is white paper in both themes

PAGE_WIDE = "applies to the whole page"


class _El:
    __slots__ = ("idx", "tag", "start", "end", "attrs", "text", "has_img",
                 "has_th_scope", "bg", "fg", "own_text", "sets_colour")

    def __init__(self, idx, tag, start, end, attrs, bg):
        self.idx, self.tag, self.start, self.end = idx, tag, start, end
        self.attrs = attrs
        self.text: list[str] = []
        self.has_img = False
        self.has_th_scope = False
        self.bg = bg
        self.fg = None
        # The text drawn in THIS element's own colour pair: not inside a
        # descendant that sets a colour or a background of its own. A banner
        # whose heading and line each carry their own colour has none, so it
        # is not reported for a pair no reader ever sees.
        self.own_text: list[str] = []
        self.sets_colour = False

    def words(self) -> str:
        return re.sub(r"\s+", " ", unescape("".join(self.text))).strip()

    def own_words(self) -> str:
        return re.sub(r"\s+", " ", unescape("".join(self.own_text))).strip()


def _share(stack: list[_El], chunk: str) -> None:
    for el in stack:
        el.text.append(chunk)
    for el in reversed(stack):
        el.own_text.append(chunk)
        if el.sets_colour:
            break


def _walk(html: str) -> list[_El]:
    """Every element of the sanitised markup, in document order, with its text."""
    els: list[_El] = []
    stack: list[_El] = []
    pos = 0
    for m in TOKEN.finditer(html):
        if m.start() > pos and stack:
            _share(stack, html[pos:m.start()])
        pos = m.end()
        closing, tag, raw = m.group(1), m.group(2), m.group(3)
        if closing:
            if any(el.tag == tag for el in stack):
                while stack:
                    if stack.pop().tag == tag:
                        break
            continue
        attrs = dict(ATTR.findall(raw))
        style = unescape(attrs.get("style", ""))
        # The last declaration wins, as in CSS; named, rgb() and hsl() colours
        # are read; a background picture, gradient or anything unreadable is
        # unknown (None), and nothing over an unknown background is reported.
        # data-cf-bg marks a background picture the sanitiser had to drop.
        from . import contrast
        parent_bg = stack[-1].bg if stack else PAPER
        parent_fg = stack[-1].fg if stack else None
        fg, bg, _sf, sets = contrast.resolve(style, parent_fg, parent_bg)
        if "data-cf-bg" in attrs:
            bg, sets = None, True
        el = _El(len(els), tag, m.start(), m.end(), attrs, bg)
        el.fg = fg
        el.sets_colour = bool(sets or SETS.search(style))
        els.append(el)
        if tag == "img":
            for anc in stack:
                anc.has_img = True
        if tag == "th" and "scope" in attrs:
            for anc in stack:
                anc.has_th_scope = True
        if tag not in VOID:
            stack.append(el)
    if pos < len(html) and stack:
        _share(stack, html[pos:])
    return els


def _ratio(fg: str, bg: str) -> float | None:
    from . import contrast
    try:
        return contrast.ratio(fg, bg)
    except ValueError:
        return None


def findings(raw: str, clean_html: str) -> tuple[list[dict], str]:
    """(findings, marked preview HTML).

    Each finding: {"id", "text", "where": "element" | "page", "count", "note"}.
    `where == "element"` means the marked HTML carries `data-cf-find` with that
    id on `count` elements; `where == "page"` means it has no single place and
    `note` says so in words.
    """
    els = _walk(clean_html or "")
    out: list[dict] = []
    marks: dict[int, list[str]] = {}

    def add(text, targets=(), note=""):
        fid = str(len(out))
        targets = [t for t in targets]
        if targets:
            for el in targets:
                marks.setdefault(el.idx, []).append(fid)
            out.append({"id": fid, "text": text, "where": "element",
                        "count": len(targets), "note": note})
        else:
            out.append({"id": fid, "text": text, "where": "page", "count": 0,
                        "note": note or PAGE_WIDE})

    # pictures
    for el in els:
        if el.tag != "img":
            continue
        alt = el.attrs.get("alt")
        if alt is None:
            add("Picture with no description (no alt text)", [el])
            continue
        alt = unescape(alt).strip()
        if alt == "":
            continue                                    # marked decorative
        if restyle.FNAME.search(alt) or (" " not in alt and "." in alt):
            add("Picture described by its file name: %r" % alt[:40], [el])
        elif len(alt) > 110:
            add("Picture description too long (%d characters)" % len(alt), [el])

    # headings
    heads = [el for el in els if el.tag in HEADINGS]
    for el in heads:
        if not el.words() and not el.has_img:
            add("Empty heading (%s with no words)" % el.tag, [el])
    h1s = [el for el in heads if el.tag == "h1"]
    if len(h1s) > 1:
        add("This page has %d titles (h1); a page should have one" % len(h1s), h1s)
    has_h2 = any(el.tag == "h2" for el in heads)
    has_h3 = any(el.tag == "h3" for el in heads)
    if len(restyle.visible_text(raw or "")) > 350 and not has_h2 and not has_h3:
        add("No headings (h2/h3) on a long page", (),
            PAGE_WIDE + ": there is no heading to point at")
    deep = [el for el in heads if el.tag in ("h4", "h5")]
    if deep and not has_h3:
        add("Skipped heading level (h4/h5 with no h3 above)", deep)

    # tables
    for el in els:
        if el.tag == "table" and not el.has_th_scope:
            add("Table with no header cells (no <th scope>)", [el])

    # links
    for el in els:
        if el.tag == "a" and not el.words() and not el.has_img:
            add("Empty link (no words to read out)", [el])

    # colour pairs written into the page
    for el in els:
        if el.tag in VOID or not el.fg or not el.own_words():
            continue
        if not el.sets_colour or not el.bg:
            continue                    # the parent is reported, or the background is unknown
        r = _ratio(el.fg, el.bg)
        if r is not None and r < 4.5:
            add("Low contrast text (%.1f:1, needs 4.5:1)" % r, [el])

    # things the preview has already removed, so there is nothing to show
    gone = PAGE_WIDE + ": the preview removes it, so there is nothing to point at"
    if re.search(r"<script\b", raw or "", re.I):
        add("Script element in the page", (), gone)
    if re.search(r"\son[a-z]+\s*=", raw or "", re.I):
        add("Inline event handler attribute", (), gone)
    if re.search(r"(href|src)\s*=\s*[\"']\s*javascript:", raw or "", re.I):
        add("javascript: link", (), gone)

    return out, mark(clean_html or "", els, marks)


def mark(html: str, els: list[_El], marks: dict[int, list[str]]) -> str:
    """Splice data-cf-find into the opening tags, from the end so offsets hold."""
    for el in sorted((e for e in els if e.idx in marks), key=lambda e: -e.start):
        tag_text = html[el.start:el.end]
        ids = " ".join(marks[el.idx])
        if tag_text.endswith("/>"):
            new = tag_text[:-2].rstrip() + ' data-cf-find="%s" />' % ids
        else:
            new = tag_text[:-1] + ' data-cf-find="%s">' % ids
        html = html[:el.start] + new + html[el.end:]
    # Settle the preview's height before anything scrolls inside it.
    return re.sub(r'(<img\b[^>]*?)\s+loading="lazy"', r"\1", html)
